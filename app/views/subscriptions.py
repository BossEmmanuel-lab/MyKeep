from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ..logging_utils import log_app_event
from ..models import (
    Category,
    Currency,
    HouseholdMember,
    PaymentMethod,
    Subscription,
    SubscriptionPaymentRecord,
)
from ..services import (
    bootstrap_user_defaults,
    compute_dashboard_metrics,
    convert_amount,
    format_money,
    store_uploaded_file,
)
from ..validators import (
    sanitize_text,
    sanitize_url,
    validate_int_range,
    validate_positive_decimal,
    validate_safe_next_url,
)
from .common import base_context, parse_date


@login_required
def subscriptions_view(request):
    ctx = base_context(request, active_nav='subscriptions')
    user_settings = ctx['user_settings']
    main_curr = ctx['main_currency']

    qs = Subscription.objects.filter(user=request.user).select_related(
        'currency', 'category', 'payer', 'payment_method'
    )

    q = sanitize_text(request.GET.get('q', ''), max_length=100)
    category_id = sanitize_text(request.GET.get('category', ''), max_length=16)
    cycle = sanitize_text(request.GET.get('cycle', ''), max_length=8)
    status = sanitize_text(request.GET.get('status', ''), max_length=16)
    sort = sanitize_text(request.GET.get('sort', 'next_payment'), max_length=24)

    if q:
        qs = qs.filter(name__icontains=q)
    if category_id.isdigit():
        qs = qs.filter(category_id=int(category_id))
    if cycle.isdigit() and int(cycle) in (1, 2, 3, 4, 5):
        qs = qs.filter(cycle=int(cycle))
    if status == 'active':
        qs = qs.filter(inactive=False)
    elif status == 'inactive':
        qs = qs.filter(inactive=True)
    elif status == 'manual':
        qs = qs.filter(auto_renew=False, inactive=False)
    elif user_settings.hide_disabled and not status:
        qs = qs.filter(inactive=False)

    subs = list(qs)
    for sub in subs:
        sub.converted_price = convert_amount(sub.price, sub.currency, main_curr)
        sub.formatted_price = format_money(sub.price, sub.currency)
        sub.formatted_converted_price = format_money(sub.converted_price, main_curr)
        sub.is_different_currency = bool(sub.currency and main_curr and sub.currency.id != main_curr.id)
        sub.monthly_equivalent = (sub.converted_price * sub.monthly_multiplier()).quantize(Decimal('0.01'))
        sub.formatted_monthly_equivalent = format_money(sub.monthly_equivalent, main_curr)

    if sort == 'price_desc':
        subs.sort(key=lambda s: s.converted_price, reverse=True)
    elif sort == 'price_asc':
        subs.sort(key=lambda s: s.converted_price)
    elif sort == 'name':
        subs.sort(key=lambda s: s.name.lower())
    else:
        subs.sort(key=lambda s: (s.inactive, s.next_payment or date.max, s.name.lower()))

    metrics = compute_dashboard_metrics(request.user)
    ctx.update({
        'subscriptions': subs,
        'filter_q': q,
        'filter_category': category_id,
        'filter_cycle': cycle,
        'filter_status': status,
        'filter_sort': sort,
        'formatted_monthly_total': metrics['formatted_monthly_total'],
        'formatted_yearly_projection': metrics['formatted_yearly_projection'],
        'active_count': metrics['active_count'],
    })
    return render(request, 'subscriptions.html', ctx)


@login_required
@require_POST
def subscription_save_view(request):
    sub_id = sanitize_text(request.POST.get('subscription_id', ''), max_length=16)
    is_update = bool(sub_id and sub_id.isdigit())
    if is_update:
        sub = get_object_or_404(Subscription, id=int(sub_id), user=request.user)
    else:
        sub = Subscription(user=request.user)

    user_settings = bootstrap_user_defaults(request.user)
    name = sanitize_text(request.POST.get('name', ''), max_length=120)
    if not name:
        messages.error(request, 'Subscription name is required.')
        return redirect('subscriptions')

    try:
        sub.price = validate_positive_decimal(request.POST.get('price', '0.00'), field_name='Price', allow_zero=True)
        sub.url = sanitize_url(request.POST.get('url', ''), max_length=500)
        if 'logo_file' in request.FILES and request.FILES['logo_file']:
            sub.logo_url = store_uploaded_file(request.FILES['logo_file'], folder='logos')
        elif request.POST.get('logo_url', '').strip():
            sub.logo_url = sanitize_url(request.POST.get('logo_url', ''), max_length=500)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('subscriptions')

    sub.name = name
    currency_id = sanitize_text(request.POST.get('currency_id', ''), max_length=16)
    if currency_id.isdigit():
        sub.currency = Currency.objects.filter(id=int(currency_id), user=request.user).first()
    elif not sub.currency_id:
        sub.currency = user_settings.main_currency

    sub.cycle = validate_int_range(request.POST.get('cycle', '3'), Subscription.CYCLE_MONTHLY, 1, 5)
    sub.frequency = validate_int_range(request.POST.get('frequency', '1'), 1, 1, 365)
    sub.next_payment = parse_date(request.POST.get('next_payment'), fallback=date.today())
    sub.cancellation_date = parse_date(request.POST.get('cancellation_date'), fallback=None)

    cat_id = sanitize_text(request.POST.get('category_id', ''), max_length=16)
    sub.category = Category.objects.filter(id=int(cat_id), user=request.user).first() if cat_id.isdigit() else None

    payer_id = sanitize_text(request.POST.get('payer_id', ''), max_length=16)
    sub.payer = HouseholdMember.objects.filter(id=int(payer_id), user=request.user).first() if payer_id.isdigit() else None

    pm_id = sanitize_text(request.POST.get('payment_method_id', ''), max_length=16)
    sub.payment_method = PaymentMethod.objects.filter(id=int(pm_id), user=request.user).first() if pm_id.isdigit() else None

    sub.auto_renew = request.POST.get('auto_renew') in ('on', 'true', '1')
    sub.inactive = request.POST.get('inactive') in ('on', 'true', '1')
    sub.notify = request.POST.get('notify') in ('on', 'true', '1')
    sub.notes = sanitize_text(request.POST.get('notes', ''), max_length=2000, allow_newlines=True)

    sub.save()
    log_app_event(
        'subscription_updated' if is_update else 'subscription_created',
        request=request,
        user=request.user,
        details=f'id={sub.id} name={sub.name}',
    )
    return redirect('subscriptions')


@login_required
@require_POST
def subscription_renew_view(request, sub_id):
    sub = get_object_or_404(Subscription, id=sub_id, user=request.user)
    paid_date = sub.next_payment if sub.next_payment and sub.next_payment <= date.today() else date.today()
    with transaction.atomic():
        SubscriptionPaymentRecord.objects.create(
            subscription=sub,
            paid_date=paid_date,
            amount=sub.price,
            currency_code=sub.currency.code if sub.currency else 'USD',
            notes='Renewal recorded',
        )
        ref_date = max(date.today(), sub.next_payment or date.today())
        sub.advance_next_payment(reference_date=ref_date)
        sub.save(update_fields=['next_payment', 'updated_at'])
    log_app_event('subscription_renewed', request=request, user=request.user, details=f'id={sub.id}')
    target = validate_safe_next_url(request, request.POST.get('next', ''), default='subscriptions')
    return redirect(target)


@login_required
@require_POST
def subscription_delete_view(request, sub_id):
    sub = get_object_or_404(Subscription, id=sub_id, user=request.user)
    sub_name = sub.name
    sub.delete()
    log_app_event('subscription_deleted', request=request, user=request.user, details=f'id={sub_id} name={sub_name}')
    return redirect('subscriptions')


@login_required
@require_POST
def subscription_clone_view(request, sub_id):
    orig = get_object_or_404(Subscription, id=sub_id, user=request.user)
    cloned = Subscription.objects.create(
        user=request.user,
        name=sanitize_text(f"{orig.name} (Copy)", max_length=120),
        price=orig.price,
        currency=orig.currency,
        cycle=orig.cycle,
        frequency=orig.frequency,
        next_payment=orig.next_payment,
        cancellation_date=orig.cancellation_date,
        auto_renew=orig.auto_renew,
        inactive=orig.inactive,
        notify=orig.notify,
        category=orig.category,
        payer=orig.payer,
        payment_method=orig.payment_method,
        logo_url=orig.logo_url,
        url=orig.url,
        notes=orig.notes,
    )
    cloned.categories.set(orig.categories.all())
    cloned.payers.set(orig.payers.all())
    log_app_event('subscription_cloned', request=request, user=request.user, details=f'orig={orig.id} new={cloned.id}')
    messages.success(request, f'Cloned "{orig.name}".')
    return redirect('subscriptions')


@login_required
@require_POST
def subscriptions_bulk_action_view(request):
    raw_ids = request.POST.getlist('selected_ids')
    valid_ids = list(dict.fromkeys(int(i) for i in raw_ids[:200] if str(i).isdigit()))
    action = sanitize_text(request.POST.get('bulk_action', ''), max_length=32)

    if not valid_ids or action not in ('pause', 'resume', 'enable_auto_renew', 'disable_auto_renew', 'delete'):
        return redirect('subscriptions')

    with transaction.atomic():
        qs = Subscription.objects.filter(user=request.user, id__in=valid_ids)
        count = qs.count()
        if action == 'pause':
            qs.update(inactive=True)
            messages.success(request, f'Paused {count} subscriptions.')
        elif action == 'resume':
            qs.update(inactive=False)
            messages.success(request, f'Resumed {count} subscriptions.')
        elif action == 'enable_auto_renew':
            qs.update(auto_renew=True)
            messages.success(request, f'Enabled auto-renew on {count} subscriptions.')
        elif action == 'disable_auto_renew':
            qs.update(auto_renew=False)
            messages.success(request, f'Set {count} subscriptions to manual renewal.')
        elif action == 'delete':
            qs.delete()
            messages.success(request, f'Deleted {count} subscriptions.')
    log_app_event('subscriptions_bulk_action', request=request, user=request.user, details=f'action={action} count={count}')
    return redirect('subscriptions')
