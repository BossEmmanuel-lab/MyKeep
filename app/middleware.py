import time
import uuid

from django.conf import settings
from django.contrib.auth.models import User
from django.shortcuts import redirect

from .logging_utils import get_client_ip, log_http_access, log_security_event
from .ratelimit import (
    attach_rate_limit_headers,
    classify_request_policy,
    evaluate_rate_limit,
    rate_limit_exceeded_response,
)


class SecurityHeadersAndRateLimitMiddleware:
    """Attaches request IDs, enforces rate limits, handles first-run signup redirect, and sets security headers."""

    CSP_POLICY = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; "
        "img-src 'self' data: blob: https: http:; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self';"
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        started = time.monotonic()
        request_id = uuid.uuid4().hex[:12]
        request.request_id = request_id

        ip = get_client_ip(request)
        scope = classify_request_policy(request)
        allowed, remaining, reset_after, limit = evaluate_rate_limit(scope, ip)

        if not allowed:
            log_security_event(
                f'rate_limit_exceeded_{scope}',
                request=request,
                details=f'method={request.method} path={request.path}',
                level='warning',
            )
            as_json = request.path.startswith('/api/') or 'application/json' in request.headers.get('Accept', '')
            response = rate_limit_exceeded_response(
                message='Too many requests. Please slow down and try again shortly.',
                retry_after=reset_after,
                limit=limit,
                as_json=as_json,
            )
            self._apply_security_headers(response, request_id)
            log_http_access(request, response, (time.monotonic() - started) * 1000.0, request_id=request_id)
            return response

        # Redirect to signup on first launch when no accounts exist yet
        if request.path in ('/', '/login/') and not request.user.is_authenticated:
            try:
                if not User.objects.exists():
                    response = redirect('register')
                    attach_rate_limit_headers(response, limit=limit, remaining=remaining, reset_after=reset_after)
                    self._apply_security_headers(response, request_id)
                    log_http_access(request, response, (time.monotonic() - started) * 1000.0, request_id=request_id)
                    return response
            except Exception:
                pass

        response = self.get_response(request)

        attach_rate_limit_headers(response, limit=limit, remaining=remaining, reset_after=reset_after)
        self._apply_security_headers(response, request_id)
        log_http_access(request, response, (time.monotonic() - started) * 1000.0, request_id=request_id)
        return response

    def _apply_security_headers(self, response, request_id):
        response.setdefault('X-Request-ID', request_id)
        response.setdefault('X-Content-Type-Options', 'nosniff')
        response.setdefault('X-Frame-Options', 'DENY')
        response.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        response.setdefault('Cross-Origin-Opener-Policy', 'same-origin')
        response.setdefault('Cross-Origin-Resource-Policy', 'same-origin')
        response.setdefault(
            'Permissions-Policy',
            'accelerometer=(), camera=(), geolocation=(), gyroscope=(), microphone=(), payment=(), usb=()',
        )
        response.setdefault('Content-Security-Policy', self.CSP_POLICY)
        if not settings.DEBUG:
            response.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
