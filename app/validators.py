import io
import ipaddress
import os
import re
import socket
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse

from django.core.exceptions import ValidationError
from django.core.validators import validate_email as django_validate_email
from django.utils.http import url_has_allowed_host_and_scheme
from PIL import Image

CONTROL_CHARS_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
BIDI_CONTROL_RE = re.compile(r'[\u202a-\u202e\u2066-\u2069\u200e\u200f]')
HTML_TAG_RE = re.compile(r'<[^>]*>')
USERNAME_RE = re.compile(r'^[a-zA-Z0-9_.-]{3,32}$')
CURRENCY_CODE_RE = re.compile(r'^[A-Z]{2,6}$')
SAFE_SCHEMES = ('http', 'https')
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED_IMAGE_FORMATS = {'PNG': '.png', 'JPEG': '.jpg', 'WEBP': '.webp', 'GIF': '.gif'}
ALLOWED_IMPORT_EXTENSIONS = {'.json', '.csv'}
CSV_FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')


def sanitize_text(value, max_length=255, allow_newlines=False):
    """Strip control characters, bidi overrides, HTML tags, and clamp length."""
    if value is None:
        return ''
    text = str(value)
    text = CONTROL_CHARS_RE.sub('', text)
    text = BIDI_CONTROL_RE.sub('', text)
    if not allow_newlines:
        text = text.replace('\r', ' ').replace('\n', ' ')
    text = HTML_TAG_RE.sub('', text)
    return text.strip()[:max_length]


def sanitize_csv_cell(value):
    """Prevent CSV formula injection in spreadsheet applications."""
    text = str(value if value is not None else '')
    if text and text[0] in CSV_FORMULA_PREFIXES:
        return "'" + text
    return text


def sanitize_ical_text(value, max_length=500):
    """Escape special RFC 5545 iCalendar characters and prevent line folding injection."""
    clean = sanitize_text(value, max_length=max_length, allow_newlines=True)
    clean = clean.replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,')
    clean = clean.replace('\r\n', '\\n').replace('\r', '\\n').replace('\n', '\\n')
    return clean


def validate_username(username):
    clean = sanitize_text(username, max_length=32)
    if not USERNAME_RE.match(clean):
        raise ValidationError(
            'Username must be 3-32 characters and contain only letters, numbers, dots, hyphens, or underscores.'
        )
    return clean


def validate_email_optional(value):
    clean = sanitize_text(value, max_length=254)
    if not clean:
        return ''
    django_validate_email(clean)
    return clean


def sanitize_url(value, max_length=500):
    """Only allow http:// and https:// URLs or safe local /media/ paths; block javascript:, data:, file:."""
    if not value:
        return ''
    raw = sanitize_text(value, max_length=max_length)
    if raw.startswith('/media/'):
        if '..' in raw or '\\' in raw or '//' in raw[1:]:
            raise ValidationError('Invalid media path.')
        return raw
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in SAFE_SCHEMES or not parsed.netloc:
        raise ValidationError('URL must start with http:// or https://.')
    return raw


def is_safe_public_host(hostname, port=80):
    """Prevent SSRF against loopback, link-local, RFC1918, and reserved ranges unless explicitly allowlisted."""
    if not hostname:
        return False
    host = hostname.strip().lower()
    allowlist_raw = os.environ.get('SSRF_ALLOWLIST', '')
    allowlist = {h.strip().lower() for h in allowlist_raw.split(',') if h.strip()}
    if host in allowlist:
        return True

    try:
        infos = socket.getaddrinfo(host, port)
    except socket.gaierror:
        return False

    for info in infos:
        ip_str = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
                or ip_obj.is_unspecified
            ):
                return False
        except ValueError:
            return False

    return True


def is_safe_public_url(url):
    """Validate URL scheme and ensure resolved host is a safe public IP."""
    if not url:
        return False
    parsed = urlparse(url)
    if parsed.scheme not in SAFE_SCHEMES or not parsed.hostname:
        return False
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    return is_safe_public_host(parsed.hostname, port=port)


def validate_positive_decimal(value, field_name='Amount', max_value=Decimal('9999999.99'), allow_zero=True):
    try:
        dec = Decimal(str(value if value not in (None, '') else '0').strip())
    except (InvalidOperation, ValueError):
        raise ValidationError(f'{field_name} must be a valid number.')
    if dec.is_nan() or dec.is_infinite():
        raise ValidationError(f'{field_name} must be a finite number.')
    if allow_zero and dec < Decimal('0.00'):
        raise ValidationError(f'{field_name} cannot be negative.')
    if not allow_zero and dec <= Decimal('0.00'):
        raise ValidationError(f'{field_name} must be greater than zero.')
    if dec > max_value:
        raise ValidationError(f'{field_name} exceeds maximum allowed value.')
    return dec.quantize(Decimal('0.01'))


def validate_int_range(value, default, min_value, max_value):
    raw = sanitize_text(value, max_length=16)
    if not raw.lstrip('-').isdigit():
        return default
    try:
        parsed = int(raw)
    except ValueError:
        return default
    return min(max(parsed, min_value), max_value)


def parse_date_safe(val, fallback=None, min_year=1970, max_year=2100):
    if not val:
        return fallback
    try:
        parsed = datetime.strptime(str(val).strip()[:10], '%Y-%m-%d').date()
    except ValueError:
        return fallback
    if parsed.year < min_year or parsed.year > max_year:
        return fallback
    return parsed


def validate_safe_next_url(request, next_url, default='subscriptions'):
    """Prevent open redirects by validating next_url against allowed hosts."""
    if next_url and url_has_allowed_host_and_scheme(
        url=next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url
    return default


def validate_and_sanitize_image(uploaded_file):
    """Verify file size, magic bytes via Pillow, strip EXIF metadata, and re-encode cleanly."""
    if uploaded_file.size > MAX_UPLOAD_BYTES:
        raise ValidationError('Image file exceeds 5 MB limit.')

    raw_bytes = uploaded_file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise ValidationError('Image file exceeds 5 MB limit.')

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.verify()
        with Image.open(io.BytesIO(raw_bytes)) as img:
            fmt = (img.format or '').upper()
            if fmt not in ALLOWED_IMAGE_FORMATS:
                raise ValidationError('Unsupported image format. Please upload PNG, JPEG, WEBP, or GIF.')
            if img.width > 4096 or img.height > 4096:
                img.thumbnail((2048, 2048))
            out = io.BytesIO()
            save_fmt = 'PNG' if fmt == 'PNG' else ('WEBP' if fmt == 'WEBP' else 'JPEG')
            if save_fmt == 'JPEG' and img.mode not in ('RGB', 'L'):
                img = img.convert('RGB')
            img.save(out, format=save_fmt, quality=88)
            ext = '.png' if save_fmt == 'PNG' else ('.webp' if save_fmt == 'WEBP' else '.jpg')
            return out.getvalue(), ext
    except ValidationError:
        raise
    except Exception:
        raise ValidationError('Uploaded file is not a valid image.')


def validate_import_upload(uploaded_file):
    """Validate uploaded JSON/CSV import file size and extension."""
    if not uploaded_file:
        raise ValidationError('Please select a JSON or CSV file to import.')
    if uploaded_file.size > MAX_UPLOAD_BYTES:
        raise ValidationError('Import file exceeds 5 MB limit.')
    ext = Path(uploaded_file.name or '').suffix.lower()
    if ext not in ALLOWED_IMPORT_EXTENSIONS:
        raise ValidationError('Only .json and .csv files are supported for import.')
    raw_bytes = uploaded_file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise ValidationError('Import file exceeds 5 MB limit.')
    return raw_bytes.decode('utf-8', errors='replace'), ext
