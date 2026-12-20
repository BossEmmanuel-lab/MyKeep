import os
import time

from django.core.cache import cache
from django.http import HttpResponse, JsonResponse


def _env_int(name, default):
    raw = os.environ.get(name, '')
    try:
        val = int(raw)
        return val if val > 0 else default
    except (TypeError, ValueError):
        return default


def is_rate_limiting_enabled():
    return os.environ.get('RATELIMIT_ENABLED', 'true').lower() in ('1', 'true', 'yes')


def get_policy(scope):
    """Return (limit, window_seconds) for a rate-limit scope."""
    policies = {
        'health': (_env_int('RATELIMIT_HEALTH_LIMIT', 120), 60),
        'static': (_env_int('RATELIMIT_STATIC_LIMIT', 300), 60),
        'read': (_env_int('RATELIMIT_READ_LIMIT', 120), 60),
        'write': (_env_int('RATELIMIT_WRITE_LIMIT', 60), 60),
        'api': (_env_int('RATELIMIT_API_LIMIT', 30), 60),
        'import_export': (_env_int('RATELIMIT_EXPORT_LIMIT', 15), 60),
        'auth_login_ip': (_env_int('RATELIMIT_LOGIN_IP_LIMIT', 10), 300),
        'auth_login_user': (_env_int('RATELIMIT_LOGIN_USER_LIMIT', 6), 300),
        'auth_register': (_env_int('RATELIMIT_REGISTER_LIMIT', 5), 600),
        'auth_2fa': (_env_int('RATELIMIT_2FA_LIMIT', 6), 300),
    }
    return policies.get(scope, (60, 60))


def classify_request_policy(request):
    """Map every incoming HTTP request to its rate-limit scope."""
    path = request.path or '/'
    method = request.method.upper()

    if path.startswith('/static/') or path.startswith('/media/'):
        return 'static'
    if path == '/health/' or path == '/health':
        return 'health'
    if path.startswith('/api/'):
        return 'api'
    if path in ('/settings/export/', '/settings/import/', '/calendar/ical/'):
        return 'import_export'
    if method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        return 'write'
    return 'read'


def evaluate_rate_limit(scope, identifier, limit=None, window_seconds=None):
    """
    Fixed-window counter rate limiter backed by Django cache.
    Returns (allowed: bool, remaining: int, reset_after: int, effective_limit: int).
    """
    default_limit, default_window = get_policy(scope)
    eff_limit = limit if limit is not None else default_limit
    eff_window = window_seconds if window_seconds is not None else default_window

    if not is_rate_limiting_enabled():
        return True, eff_limit, eff_window, eff_limit

    now = int(time.time())
    bucket = now // eff_window
    reset_after = max(1, (bucket + 1) * eff_window - now)
    key = f"rl:{scope}:{identifier}:{bucket}"

    current = cache.get(key)
    if current is None:
        cache.set(key, 1, timeout=eff_window + 2)
        return True, max(eff_limit - 1, 0), reset_after, eff_limit

    if current >= eff_limit:
        return False, 0, reset_after, eff_limit

    try:
        new_val = cache.incr(key)
    except ValueError:
        new_val = current + 1
        cache.set(key, new_val, timeout=eff_window + 2)

    return True, max(eff_limit - new_val, 0), reset_after, eff_limit


def check_rate_limit(scope, identifier, limit=5, window_seconds=300):
    """Backwards-compatible wrapper returning (allowed, remaining)."""
    allowed, remaining, _, _ = evaluate_rate_limit(
        scope, identifier, limit=limit, window_seconds=window_seconds
    )
    return allowed, remaining


def reset_rate_limit(scope, identifier, window_seconds=None):
    """Reset active and previous window counters for an identifier."""
    _, default_window = get_policy(scope)
    eff_window = window_seconds or default_window
    now = int(time.time())
    for win in {eff_window, 60, 300, 600}:
        bucket = now // win
        cache.delete(f"rl:{scope}:{identifier}:{bucket}")
    cache.delete(f"rl:{scope}:{identifier}")


def attach_rate_limit_headers(response, limit, remaining, reset_after):
    response['X-RateLimit-Limit'] = str(limit)
    response['X-RateLimit-Remaining'] = str(remaining)
    response['X-RateLimit-Reset'] = str(reset_after)
    return response


def rate_limit_exceeded_response(
    message='Too many requests. Please wait and try again.',
    retry_after=60,
    limit=None,
    as_json=False,
):
    if as_json:
        resp = JsonResponse({'error': message, 'retry_after': retry_after}, status=429)
    else:
        resp = HttpResponse(message, status=429, content_type='text/plain; charset=utf-8')
    resp['Retry-After'] = str(retry_after)
    if limit is not None:
        attach_rate_limit_headers(resp, limit=limit, remaining=0, reset_after=retry_after)
    return resp
