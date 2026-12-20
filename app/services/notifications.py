import json
from urllib.request import Request, urlopen

from ..logging_utils import log_app_event, log_security_event
from ..models import NotificationConfig
from ..validators import is_safe_public_url

# Registry of notification channel handlers: name -> fn(user, cfg, title, message) -> bool
NOTIFICATION_CHANNELS = {}


def register_channel(name):
    """Decorator to register a pluggable notification channel handler."""
    def _decorator(fn):
        NOTIFICATION_CHANNELS[name] = fn
        return fn
    return _decorator


def unregister_channel(name):
    NOTIFICATION_CHANNELS.pop(name, None)


@register_channel('telegram')
def _send_telegram(user, cfg, title, message):
    if not (cfg.telegram_enabled and cfg.telegram_bot_token and cfg.telegram_chat_id):
        return False
    tg_url = f"https://api.telegram.org/bot{cfg.telegram_bot_token}/sendMessage"
    data = json.dumps({'chat_id': cfg.telegram_chat_id, 'text': f"{title}\n{message}"}).encode('utf-8')
    req = Request(tg_url, data=data, headers={'Content-Type': 'application/json'})
    urlopen(req, timeout=8).read()  # nosec B310
    return True


@register_channel('ntfy')
def _send_ntfy(user, cfg, title, message):
    if not (cfg.ntfy_enabled and cfg.ntfy_url and cfg.ntfy_topic):
        return False
    if not is_safe_public_url(cfg.ntfy_url):
        log_security_event('ssrf_blocked_ntfy', user=user, level='warning')
        return False
    ntfy_endpoint = f"{cfg.ntfy_url.rstrip('/')}/{cfg.ntfy_topic.lstrip('/')}"
    req = Request(ntfy_endpoint, data=message.encode('utf-8'), headers={'Title': title})
    urlopen(req, timeout=8).read()  # nosec B310
    return True


def dispatch_notification(user, title, message):
    """Send notifications across all registered channels enabled for the user."""
    cfg, _ = NotificationConfig.objects.get_or_create(user=user)
    sent_channels = []

    for name, handler in list(NOTIFICATION_CHANNELS.items()):
        try:
            if handler(user, cfg, title, message):
                sent_channels.append(name)
        except Exception as exc:
            log_app_event(
                'notification_failed',
                user=user,
                details=f'channel={name} err={type(exc).__name__}',
                level='warning',
            )

    if sent_channels:
        log_app_event('notification_dispatched', user=user, details=f'channels={",".join(sent_channels)}')
    return sent_channels
