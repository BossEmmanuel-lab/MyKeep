import json
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from ..logging_utils import log_app_event, log_security_event
from ..models import (
    Category,
    Currency,
    HouseholdMember,
    NotificationConfig,
    PaymentMethod,
)
from ..services import (
    bootstrap_user_defaults,
    check_for_updates,
    dispatch_notification,
    generate_local_recommendations,
    trigger_one_click_update,
    update_exchange_rates_for_user,
)
from ..totp import (
    build_otpauth_uri,
    generate_recovery_codes,
    generate_totp_secret,
    verify_totp_code,
)
from ..validators import (
    CURRENCY_CODE_RE,
    sanitize_text,
    sanitize_url,
    validate_email_optional,
    validate_int_range,
    validate_positive_decimal,
)
from .common import base_context


@login_required
def settings_view(request):
    ctx = base_context(request, active_nav='settings')
    user_settings = ctx['user_settings']
    notif_config, _ = NotificationConfig.objects.get_or_create(user=request.user)
    ctx['notification_config'] = notif_config
    ctx['all_payment_methods'] = PaymentMethod.objects.filter(user=request.user)

    if not user_settings.totp_enabled:
        pending_secret = request.session.get('pending_totp_secret')
        if not pending_secret:
            pending_secret = generate_totp_secret()
            request.session['pending_totp_secret'] = pending_secret
        ctx['pending_totp_secret'] = pending_secret
        ctx['pending_otpauth_uri'] = build_otpauth_uri(pending_secret, request.user.username)

    try:
        remaining_recovery = len(json.loads(user_settings.recovery_codes_hashes or '[]'))
    except json.JSONDecodeError:
        remaining_recovery = 0
    ctx['remaining_recovery_codes_count'] = remaining_recovery
    ctx['fresh_recovery_codes'] = request.session.pop('fresh_recovery_codes', None)

    return render(request, 'settings.html', ctx)


@login_required
@require_POST
def settings_totp_setup_view(request):
    user_settings = bootstrap_user_defaults(request.user)
    action = sanitize_text(request.POST.get('action', ''), max_length=32)

    if action == 'enable':
        pending_secret = request.session.get('pending_totp_secret', '')
        code = sanitize_text(request.POST.get('code', ''), max_length=16)
        if not pending_secret or not verify_totp_code(pending_secret, code):
            log_security_event('totp_enable_failed', request=request, user=request.user, level='warning')
            messages.error(request, 'Invalid 6-digit authenticator code. Please check your authenticator app and try again.')
            return redirect('settings')

        plain_codes, hashed_codes = generate_recovery_codes(count=8)
        user_settings.totp_secret = pending_secret
        user_settings.totp_enabled = True
        user_settings.recovery_codes_hashes = json.dumps(hashed_codes)
        user_settings.save(update_fields=['totp_secret', 'totp_enabled', 'recovery_codes_hashes'])
        request.session.pop('pending_totp_secret', None)
        request.session['fresh_recovery_codes'] = plain_codes
        log_security_event('totp_enabled', request=request, user=request.user)
        messages.success(request, 'Two-factor authentication enabled. Save your recovery codes below.')
        return redirect('settings')

    if action == 'disable':
        current_password = request.POST.get('current_password', '')
        if not request.user.check_password(current_password):
            log_security_event('totp_disable_failed_bad_password', request=request, user=request.user, level='warning')
            messages.error(request, 'Current password is required to disable 2FA.')
            return redirect('settings')

        user_settings.totp_enabled = False
        user_settings.totp_secret = ''
        user_settings.recovery_codes_hashes = '[]'
        user_settings.save(update_fields=['totp_enabled', 'totp_secret', 'recovery_codes_hashes'])
        log_security_event('totp_disabled', request=request, user=request.user)
        messages.success(request, 'Two-factor authentication has been disabled.')
        return redirect('settings')

    if action == 'regenerate_recovery':
        current_password = request.POST.get('current_password', '')
        if not request.user.check_password(current_password):
            log_security_event('recovery_regen_failed_bad_password', request=request, user=request.user, level='warning')
            messages.error(request, 'Current password is required to regenerate recovery codes.')
            return redirect('settings')

        if user_settings.totp_enabled:
            plain_codes, hashed_codes = generate_recovery_codes(count=8)
            user_settings.recovery_codes_hashes = json.dumps(hashed_codes)
            user_settings.save(update_fields=['recovery_codes_hashes'])
            request.session['fresh_recovery_codes'] = plain_codes
            log_security_event('recovery_codes_regenerated', request=request, user=request.user)
            messages.success(request, 'New recovery codes generated. Previous recovery codes are now invalid.')

    return redirect('settings')


@login_required
@require_POST
def settings_change_password_view(request):
    current_password = request.POST.get('current_password', '')
    new_password = request.POST.get('new_password', '')
    if not request.user.check_password(current_password):
        log_security_event('password_change_failed_wrong_current', request=request, user=request.user, level='warning')
        messages.error(request, 'Current password is incorrect.')
        return redirect('settings')

    try:
        validate_password(new_password, user=request.user)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('settings')

    request.user.set_password(new_password)
    request.user.save()
    update_session_auth_hash(request, request.user)
    log_security_event('password_changed', request=request, user=request.user)
    messages.success(request, 'Password updated.')
    return redirect('settings')


@login_required
@require_POST
def settings_save_general_view(request):
    user_settings = bootstrap_user_defaults(request.user)
    main_curr_id = sanitize_text(request.POST.get('main_currency_id', ''), max_length=16)
    if main_curr_id.isdigit():
        curr = Currency.objects.filter(id=int(main_curr_id), user=request.user).first()
        if curr:
            user_settings.main_currency = curr

    try:
        user_settings.monthly_budget = validate_positive_decimal(
            request.POST.get('monthly_budget', '0.00'),
            field_name='Monthly budget',
            allow_zero=True,
        )
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('settings')

    theme = sanitize_text(request.POST.get('theme', 'dark'), max_length=16).lower()
    if theme in ('light', 'dark', 'system'):
        user_settings.theme = theme

    provider = sanitize_text(request.POST.get('exchange_provider', 'frankfurter'), max_length=24).lower()
    if provider in ('frankfurter', 'fixer'):
        user_settings.exchange_provider = provider
    user_settings.fixer_api_key = sanitize_text(request.POST.get('fixer_api_key', ''), max_length=128)
    user_settings.show_monthly_price = request.POST.get('show_monthly_price') in ('on', 'true', '1')
    user_settings.show_original_price = request.POST.get('show_original_price') in ('on', 'true', '1')
    user_settings.hide_disabled = request.POST.get('hide_disabled') in ('on', 'true', '1')
    user_settings.save()
    log_app_event('settings_general_saved', request=request, user=request.user, details=f'theme={user_settings.theme}')
    messages.success(request, 'General settings saved.')
    return redirect('settings')


@login_required
@require_POST
def theme_toggle_view(request):
    user_settings = bootstrap_user_defaults(request.user)
    user_settings.theme = 'dark' if user_settings.theme != 'dark' else 'light'
    user_settings.save(update_fields=['theme'])
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'theme': user_settings.theme})
    return redirect('dashboard')


@login_required
@require_POST
def settings_check_update_view(request):
    status = check_for_updates(force=True)
    log_app_event(
        'update_checked',
        request=request,
        user=request.user,
        details=f"current={status['current_version']} latest={status['latest_version']} available={status['update_available']}",
    )
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse(status)
    if status.get('error'):
        messages.warning(request, 'Could not reach GitHub Releases right now. Please try again later.')
    elif status.get('update_available'):
        messages.info(request, f"MyKeep {status['latest_version']} is available.")
    else:
        messages.success(request, f"MyKeep is up to date ({status['current_version']}).")
    return redirect('settings')


@login_required
@require_POST
def settings_apply_update_view(request):
    ok, msg = trigger_one_click_update()
    log_security_event(
        'update_triggered' if ok else 'update_trigger_failed',
        request=request,
        user=request.user,
        details=msg,
    )
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'ok': ok, 'message': msg}, status=200 if ok else 400)
    if ok:
        messages.success(request, msg)
    else:
        messages.error(request, msg)
    return redirect('settings')


@login_required
@require_POST
def settings_manage_taxonomy_view(request):
    action = sanitize_text(request.POST.get('action', ''), max_length=32)
    if action == 'add_category':
        name = sanitize_text(request.POST.get('name', ''), max_length=80)
        if name:
            Category.objects.get_or_create(user=request.user, name=name)
            log_app_event('category_added', request=request, user=request.user, details=name)
    elif action == 'delete_category':
        cid = sanitize_text(request.POST.get('id', ''), max_length=16)
        if cid.isdigit():
            Category.objects.filter(id=int(cid), user=request.user).delete()
    elif action == 'add_currency':
        name = sanitize_text(request.POST.get('name', ''), max_length=64)
        code = sanitize_text(request.POST.get('code', ''), max_length=10).upper()
        symbol = sanitize_text(request.POST.get('symbol', '$'), max_length=10)
        try:
            rate = validate_positive_decimal(request.POST.get('rate', '1.0'), field_name='Rate', allow_zero=False)
        except ValidationError:
            rate = Decimal('1.0')
        if name and CURRENCY_CODE_RE.match(code):
            Currency.objects.update_or_create(
                user=request.user,
                code=code,
                defaults={'name': name, 'symbol': symbol, 'rate': rate},
            )
            log_app_event('currency_added', request=request, user=request.user, details=code)
        else:
            messages.error(request, 'Invalid currency name or code (use 2-6 uppercase letters, e.g. CHF).')
    elif action == 'delete_currency':
        cid = sanitize_text(request.POST.get('id', ''), max_length=16)
        if cid.isdigit():
            Currency.objects.filter(id=int(cid), user=request.user).delete()
    elif action == 'add_household':
        name = sanitize_text(request.POST.get('name', ''), max_length=80)
        try:
            email = validate_email_optional(request.POST.get('email', ''))
        except ValidationError:
            messages.error(request, 'Please provide a valid email address for the household member.')
            return redirect('settings')
        if name:
            HouseholdMember.objects.create(user=request.user, name=name, email=email)
    elif action == 'delete_household':
        hid = sanitize_text(request.POST.get('id', ''), max_length=16)
        if hid.isdigit():
            HouseholdMember.objects.filter(id=int(hid), user=request.user).delete()
    elif action == 'add_payment_method':
        name = sanitize_text(request.POST.get('name', ''), max_length=80)
        if name:
            PaymentMethod.objects.get_or_create(user=request.user, name=name)
    elif action == 'delete_payment_method':
        pid = sanitize_text(request.POST.get('id', ''), max_length=16)
        if pid.isdigit():
            PaymentMethod.objects.filter(id=int(pid), user=request.user).delete()
    elif action == 'refresh_rates':
        try:
            update_exchange_rates_for_user(request.user)
            messages.success(request, 'Exchange rates updated.')
        except Exception as exc:
            log_app_event('exchange_rates_failed', request=request, user=request.user, details=str(exc), level='warning')
            messages.error(request, 'Could not refresh exchange rates. Please try again later.')
    elif action == 'generate_recommendations':
        generate_local_recommendations(request.user)
        messages.success(request, 'Recommendations updated.')
    elif action == 'regenerate_api_key':
        user_settings = bootstrap_user_defaults(request.user)
        user_settings.regenerate_api_key()
        log_security_event('api_key_regenerated', request=request, user=request.user)
        messages.success(request, 'API key regenerated.')
    return redirect('settings')


@login_required
@require_POST
def settings_save_notifications_view(request):
    cfg, _ = NotificationConfig.objects.get_or_create(user=request.user)
    cfg.days_before = validate_int_range(request.POST.get('days_before', '3'), 3, 1, 60)

    try:
        cfg.ntfy_url = sanitize_url(request.POST.get('ntfy_url', ''), max_length=500)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('settings')

    cfg.telegram_enabled = request.POST.get('telegram_enabled') in ('on', 'true', '1')
    cfg.telegram_bot_token = sanitize_text(request.POST.get('telegram_bot_token', ''), max_length=255)
    cfg.telegram_chat_id = sanitize_text(request.POST.get('telegram_chat_id', ''), max_length=128)
    cfg.ntfy_enabled = request.POST.get('ntfy_enabled') in ('on', 'true', '1')
    cfg.ntfy_topic = sanitize_text(request.POST.get('ntfy_topic', ''), max_length=128)

    cfg.save()
    log_app_event('settings_notifications_saved', request=request, user=request.user)
    if request.POST.get('send_test') == '1':
        sent = dispatch_notification(
            request.user,
            title='MyKeep Test Notification',
            message='Your MyKeep notification channels are configured and working.',
        )
        if sent:
            messages.success(request, f'Test notification sent via: {", ".join(sent)}.')
        else:
            messages.warning(request, 'Saved settings, but no enabled channel succeeded during test dispatch.')
    else:
        messages.success(request, 'Notification settings saved.')
    return redirect('settings')
