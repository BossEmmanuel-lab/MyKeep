import json
import time

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from ..logging_utils import get_client_ip, log_security_event
from ..ratelimit import evaluate_rate_limit, rate_limit_exceeded_response, reset_rate_limit
from ..services import bootstrap_user_defaults
from ..totp import verify_and_consume_recovery_code, verify_totp_code
from ..validators import sanitize_text, validate_username


@require_http_methods(['GET', 'POST'])
def login_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    if not User.objects.exists():
        return redirect('register')

    error = None
    if request.method == 'POST':
        ip = get_client_ip(request)
        raw_username = sanitize_text(request.POST.get('username', ''), max_length=64)
        password = request.POST.get('password', '')

        allowed_ip, _, reset_ip, limit_ip = evaluate_rate_limit('auth_login_ip', ip)
        allowed_user, _, reset_user, limit_user = evaluate_rate_limit(
            'auth_login_user', raw_username.lower() or 'blank'
        )
        if not allowed_ip or not allowed_user:
            log_security_event('login_rate_limited', request=request, details=f'username={raw_username}', level='warning')
            return rate_limit_exceeded_response(
                'Too many login attempts. Please wait 5 minutes before trying again.',
                retry_after=max(reset_ip, reset_user),
                limit=min(limit_ip, limit_user),
            )

        user = authenticate(request, username=raw_username, password=password)
        if user is not None and user.is_active:
            user_settings = bootstrap_user_defaults(user)
            if user_settings.totp_enabled and user_settings.totp_secret:
                request.session['pre_2fa_user_id'] = user.id
                request.session['pre_2fa_timestamp'] = int(time.time())
                log_security_event('login_password_verified_awaiting_2fa', request=request, user=user)
                return redirect('login_2fa')

            reset_rate_limit('auth_login_ip', ip)
            reset_rate_limit('auth_login_user', raw_username.lower())
            login(request, user)
            log_security_event('login_success', request=request, user=user)
            return redirect('dashboard')

        log_security_event('login_failed', request=request, details=f'username={raw_username}', level='warning')
        error = 'Invalid username or password.'

    return render(request, 'auth/login.html', {'error': error})


@require_http_methods(['GET', 'POST'])
def login_2fa_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')

    pre_user_id = request.session.get('pre_2fa_user_id')
    pre_ts = request.session.get('pre_2fa_timestamp', 0)
    if not pre_user_id or (int(time.time()) - int(pre_ts) > 300):
        request.session.pop('pre_2fa_user_id', None)
        request.session.pop('pre_2fa_timestamp', None)
        return redirect('login')

    user = User.objects.filter(id=pre_user_id, is_active=True).first()
    if not user:
        return redirect('login')

    user_settings = bootstrap_user_defaults(user)
    error = None

    if request.method == 'POST':
        ip = get_client_ip(request)
        allowed, _, reset_after, limit = evaluate_rate_limit('auth_2fa', f"{ip}:{user.id}")
        if not allowed:
            log_security_event('totp_rate_limited', request=request, user=user, level='warning')
            return rate_limit_exceeded_response(
                'Too many 2FA verification attempts. Please wait 5 minutes.',
                retry_after=reset_after,
                limit=limit,
            )

        token = sanitize_text(request.POST.get('code', ''), max_length=32)
        if verify_totp_code(user_settings.totp_secret, token):
            request.session.pop('pre_2fa_user_id', None)
            request.session.pop('pre_2fa_timestamp', None)
            reset_rate_limit('auth_2fa', f"{ip}:{user.id}")
            login(request, user)
            log_security_event('login_2fa_totp_success', request=request, user=user)
            return redirect('dashboard')

        try:
            hashed_list = json.loads(user_settings.recovery_codes_hashes or '[]')
        except json.JSONDecodeError:
            hashed_list = []

        matched, remaining = verify_and_consume_recovery_code(hashed_list, token)
        if matched:
            user_settings.recovery_codes_hashes = json.dumps(remaining)
            user_settings.save(update_fields=['recovery_codes_hashes'])
            request.session.pop('pre_2fa_user_id', None)
            request.session.pop('pre_2fa_timestamp', None)
            reset_rate_limit('auth_2fa', f"{ip}:{user.id}")
            login(request, user)
            log_security_event(
                'login_2fa_recovery_code_used',
                request=request,
                user=user,
                details=f'remaining={len(remaining)}',
            )
            messages.warning(
                request,
                f'Signed in with a recovery code. You have {len(remaining)} recovery codes left.',
            )
            return redirect('dashboard')

        log_security_event('login_2fa_failed', request=request, user=user, level='warning')
        error = 'Invalid authenticator code or recovery code.'

    return render(request, 'auth/totp_verify.html', {'error': error, 'username': user.username})


@require_http_methods(['GET', 'POST'])
def register_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')

    is_first_run = not User.objects.exists()
    error = None
    if request.method == 'POST':
        ip = get_client_ip(request)
        allowed, _, reset_after, limit = evaluate_rate_limit('auth_register', ip)
        if not allowed:
            log_security_event('register_rate_limited', request=request, level='warning')
            return rate_limit_exceeded_response(
                'Too many registration attempts. Please try again later.',
                retry_after=reset_after,
                limit=limit,
            )

        raw_username = request.POST.get('username', '')
        password = request.POST.get('password', '')
        confirm_password = request.POST.get('confirm_password', '')

        try:
            username = validate_username(raw_username)
            if User.objects.filter(username__iexact=username).exists():
                raise ValidationError('Username is already taken.')
            if password != confirm_password:
                raise ValidationError('Passwords do not match.')
            temp_user = User(username=username)
            validate_password(password, user=temp_user)
        except ValidationError as exc:
            error = ' '.join(exc.messages)
            log_security_event('register_validation_failed', request=request, details=f'username={raw_username[:32]}')
        else:
            user = User.objects.create_user(username=username, email='', password=password)
            if is_first_run:
                user.is_staff = True
                user.is_superuser = True
                user.save(update_fields=['is_staff', 'is_superuser'])
            bootstrap_user_defaults(user)
            login(request, user)
            log_security_event(
                'user_registered',
                request=request,
                user=user,
                details=f'first_run={is_first_run}',
            )
            return redirect('dashboard')

    return render(request, 'auth/register.html', {'error': error, 'is_first_run': is_first_run})


@require_POST
def logout_view(request):
    if request.user.is_authenticated:
        log_security_event('user_logout', request=request, user=request.user)
    logout(request)
    return redirect('login')
