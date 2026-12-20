import logging
import os
import re

app_logger = logging.getLogger('mykeep.app')
security_logger = logging.getLogger('mykeep.security')
access_logger = logging.getLogger('mykeep.access')

_LOG_CONTROL_RE = re.compile(r'[\x00-\x1f\x7f]')


def _clean_log_value(value, max_length=300):
    if value is None:
        return ''
    text = _LOG_CONTROL_RE.sub(' ', str(value))
    return text.strip()[:max_length]


def get_client_ip(request):
    """Extract client IP safely. Only honors X-Forwarded-For when TRUST_PROXY_HEADERS=true."""
    if not request:
        return 'unknown'
    trust_proxy = os.environ.get('TRUST_PROXY_HEADERS', 'false').lower() in ('1', 'true', 'yes')
    if trust_proxy:
        xff = request.META.get('HTTP_X_FORWARDED_FOR', '')
        if xff:
            first_ip = xff.split(',')[0].strip()
            if first_ip:
                return first_ip[:45]
    remote_addr = request.META.get('REMOTE_ADDR', 'unknown')
    return remote_addr.strip()[:45]


def _resolve_username(request=None, user=None):
    if user is not None:
        return getattr(user, 'username', None) or 'anonymous'
    if request is not None:
        req_user = getattr(request, 'user', None)
        if req_user is not None and getattr(req_user, 'is_authenticated', False):
            return req_user.username
    return 'anonymous'


def log_security_event(event_type, request=None, user=None, details='', level='info'):
    """Structured security audit logging."""
    ip = get_client_ip(request) if request else 'system'
    uname = _resolve_username(request=request, user=user)
    req_id = getattr(request, 'request_id', '-') if request else '-'
    log_fn = getattr(security_logger, level, security_logger.info)
    log_fn(
        'event=%s req_id=%s ip=%s user=%s details=%s',
        _clean_log_value(event_type, 80),
        req_id,
        ip,
        _clean_log_value(uname, 64),
        _clean_log_value(details, 300),
    )


def log_app_event(event_type, request=None, user=None, details='', level='info'):
    """Structured application event logging."""
    uname = _resolve_username(request=request, user=user)
    req_id = getattr(request, 'request_id', '-') if request else '-'
    log_fn = getattr(app_logger, level, app_logger.info)
    log_fn(
        'event=%s req_id=%s user=%s details=%s',
        _clean_log_value(event_type, 80),
        req_id,
        _clean_log_value(uname, 64),
        _clean_log_value(details, 300),
    )


def log_http_access(request, response, duration_ms, request_id='-'):
    """Structured HTTP access log for every request."""
    ip = get_client_ip(request)
    uname = _resolve_username(request=request)
    status_code = getattr(response, 'status_code', 0)
    level = 'warning' if status_code >= 400 else 'info'
    log_fn = getattr(access_logger, level, access_logger.info)
    log_fn(
        'req_id=%s method=%s path=%s status=%d duration_ms=%.2f ip=%s user=%s',
        request_id,
        request.method,
        _clean_log_value(request.path, 200),
        status_code,
        duration_ms,
        ip,
        _clean_log_value(uname, 64),
    )
