import json
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse

from django.conf import settings
from django.core.cache import cache

UPDATE_CACHE_KEY = 'mykeep:update_status'
UPDATE_CACHE_TTL = 60 * 30  # 30 minutes

_SEMVER_RE = re.compile(r'^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$')


def get_current_version():
    return (getattr(settings, 'APP_VERSION', 'dev') or 'dev').strip()


def parse_semver(version_str):
    if not version_str:
        return None
    match = _SEMVER_RE.match(version_str.strip())
    if not match:
        return None
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    prerelease = match.group(4) or ''
    return (major, minor, patch, prerelease)


def is_newer_version(current, latest):
    cur_parsed = parse_semver(current)
    lat_parsed = parse_semver(latest)
    if not lat_parsed:
        return False
    if not cur_parsed:
        # Skip update banners on local dev builds unless explicitly opted in
        return bool(getattr(settings, 'UPDATE_CHECK_DEV', False))

    cur_core = cur_parsed[:3]
    lat_core = lat_parsed[:3]
    if lat_core != cur_core:
        return lat_core > cur_core

    cur_pre = cur_parsed[3]
    lat_pre = lat_parsed[3]
    # A stable release beats a prerelease with the same version number
    if cur_pre and not lat_pre:
        return True
    if not cur_pre and lat_pre:
        return False
    return lat_pre > cur_pre


def check_for_updates(force=False):
    current = get_current_version()
    webhook_configured = bool(getattr(settings, 'UPDATE_WEBHOOK_URL', ''))
    repo = getattr(settings, 'UPDATE_CHECK_REPO', 'BossEmmanuel-lab/MyKeep')

    default_status = {
        'current_version': current,
        'latest_version': '',
        'update_available': False,
        'release_url': f'https://github.com/{repo}/releases',
        'release_name': '',
        'published_at': '',
        'webhook_configured': webhook_configured,
        'checked': False,
        'error': '',
    }

    if not getattr(settings, 'UPDATE_CHECK_ENABLED', True) and not force:
        return default_status

    if not force:
        cached = cache.get(UPDATE_CACHE_KEY)
        if cached is not None:
            cached['current_version'] = current
            cached['webhook_configured'] = webhook_configured
            return cached

    api_url = f'https://api.github.com/repos/{repo}/releases/latest'
    req = urllib.request.Request(
        api_url,
        headers={
            'Accept': 'application/vnd.github+json',
            'User-Agent': f'MyKeep/{current}',
        },
    )

    status = dict(default_status)
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:  # nosec B310
            payload = json.loads(resp.read().decode('utf-8'))
        latest_tag = str(payload.get('tag_name') or '').strip()
        status.update({
            'latest_version': latest_tag,
            'update_available': is_newer_version(current, latest_tag),
            'release_url': str(payload.get('html_url') or default_status['release_url']),
            'release_name': str(payload.get('name') or latest_tag),
            'published_at': str(payload.get('published_at') or ''),
            'checked': True,
        })
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        status['error'] = str(exc)

    cache.set(UPDATE_CACHE_KEY, status, UPDATE_CACHE_TTL)
    return status


def trigger_one_click_update():
    webhook_url = (getattr(settings, 'UPDATE_WEBHOOK_URL', '') or '').strip()
    if not webhook_url:
        return False, 'One-click update tunnel is not configured yet. Set UPDATE_WEBHOOK_URL or start the Watchtower updater profile.'

    parsed = urlparse(webhook_url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return False, 'UPDATE_WEBHOOK_URL must be a valid http:// or https:// URL.'

    headers = {
        'User-Agent': f'MyKeep/{get_current_version()}',
        'Content-Type': 'application/json',
    }
    token = (getattr(settings, 'UPDATE_WEBHOOK_TOKEN', '') or '').strip()
    if token:
        headers['Authorization'] = f'Bearer {token}'

    req = urllib.request.Request(webhook_url, data=b'{}', headers=headers, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:  # nosec B310
            if 200 <= resp.status < 300:
                cache.delete(UPDATE_CACHE_KEY)
                return True, 'Update triggered! Pulling the latest image and restarting MyKeep...'
            return False, f'Update tunnel returned HTTP {resp.status}.'
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return False, f'Could not reach update tunnel: {exc}'
