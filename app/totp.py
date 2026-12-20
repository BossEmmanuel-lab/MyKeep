import base64
import hashlib
import hmac
import re
import secrets
import struct
import time
from urllib.parse import quote

from django.contrib.auth.hashers import check_password, make_password


def generate_totp_secret():
    """Generate a 160-bit RFC 6238 base32 secret (32 base32 chars without padding)."""
    raw = secrets.token_bytes(20)
    return base64.b32encode(raw).decode('ascii').rstrip('=')


def _totp_at(secret_b32, counter, digits=6):
    """Compute RFC 4226 / RFC 6238 HOTP/TOTP value for a given counter."""
    cleaned = re.sub(r'[^A-Z2-7]', '', str(secret_b32 or '').upper())
    if not cleaned:
        return ''
    pad_len = (8 - (len(cleaned) % 8)) % 8
    key = base64.b32decode(cleaned + ('=' * pad_len), casefold=True)
    msg = struct.pack('>Q', int(counter))
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10 ** digits)).zfill(digits)


def get_current_totp_code(secret_b32, timestamp=None, step=30):
    ts = int(timestamp if timestamp is not None else time.time())
    return _totp_at(secret_b32, ts // step)


def verify_totp_code(secret_b32, user_code, window=1, step=30, timestamp=None):
    """Constant-time RFC 6238 TOTP check across [-window, +window] steps."""
    code = re.sub(r'\s+', '', str(user_code or ''))
    if not code.isdigit() or len(code) != 6 or not secret_b32:
        return False
    ts = int(timestamp if timestamp is not None else time.time())
    current_counter = ts // step
    for delta in range(-window, window + 1):
        candidate = _totp_at(secret_b32, current_counter + delta)
        if candidate and hmac.compare_digest(candidate, code):
            return True
    return False


def build_otpauth_uri(secret_b32, username, issuer='MyKeep'):
    label = quote(f"{issuer}:{username}")
    issuer_param = quote(issuer)
    return f"otpauth://totp/{label}?secret={secret_b32}&issuer={issuer_param}&algorithm=SHA1&digits=6&period=30"


def generate_recovery_codes(count=8):
    """Generate single-use recovery codes (e.g. A1B2-C3D4) and their hashed storage representations."""
    alphabet = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'
    plain_codes = []
    hashed_codes = []
    for _ in range(count):
        part1 = ''.join(secrets.choice(alphabet) for _ in range(4))
        part2 = ''.join(secrets.choice(alphabet) for _ in range(4))
        code = f"{part1}-{part2}"
        plain_codes.append(code)
        hashed_codes.append(make_password(code))
    return plain_codes, hashed_codes


def verify_and_consume_recovery_code(hashed_list, submitted_code):
    """Check submitted recovery code against hashed list and remove it if matched."""
    normalized = str(submitted_code or '').strip().upper().replace(' ', '')
    if len(normalized) == 8 and '-' not in normalized:
        normalized = f"{normalized[:4]}-{normalized[4:]}"
    if not re.match(r'^[A-Z0-9]{4}-[A-Z0-9]{4}$', normalized):
        return False, hashed_list

    remaining = []
    matched = False
    for hashed in hashed_list:
        if not matched and check_password(normalized, hashed):
            matched = True
        else:
            remaining.append(hashed)
    return matched, remaining
