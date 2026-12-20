from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ..logging_utils import log_app_event
from ..models import Category, Currency, WishlistItem
from ..services import (
    bootstrap_user_defaults,
    compute_dashboard_metrics,
    convert_amount,
    format_money,
    store_uploaded_file,
)
from ..validators import sanitize_text, sanitize_url, validate_positive_decimal
from .common import base_context, parse_date


@login_required
def wishlist_view(request):
    ctx = base_context(request, active_nav='wishlist')
    main_curr = ctx['main_currency']

    tab = sanitize_text(request.GET.get('tab', 'active'), max_length=16)
    q = sanitize_text(request.GET.get('q', ''), max_length=100)
    category_id = sanitize_text(request.GET.get('category', ''), max_length=16)
    priority = sanitize_text(request.GET.get('priority', ''), max_length=16)
    sort = sanitize_text(request.GET.get('sort', 'priority'), max_length=24)

    all_items = WishlistItem.objects.filter(user=request.user).select_related('currency', 'category')
    active_count = all_items.filter(is_purchased=False).count()
    purchased_count = all_items.filter(is_purchased=True).count()

    qs = all_items.filter(is_purchased=(tab == 'purchased'))
    if q:
        qs = qs.filter(name__icontains=q)
    if category_id.isdigit():
        qs = qs.filter(category_id=int(category_id))
    if priority in ('high', 'medium', 'low'):
        qs = qs.filter(priority=priority)

    items = list(qs)
    priority_rank = {'high': 0, 'medium': 1, 'low': 2}
    for item in items:
        item.converted_price = convert_amount(item.price, item.currency, main_curr)
        item.converted_saved = convert_amount(item.saved_amount, item.currency, main_curr)
        item.formatted_price = format_money(item.price, item.currency)
        item.formatted_saved = format_money(item.saved_amount, item.currency)
        item.formatted_converted_price = format_money(item.converted_price, main_curr)
        item.is_different_currency = bool(item.currency and main_curr and item.currency.id != main_curr.id)
        item.remaining_amount = max(item.price - item.saved_amount, Decimal('0.00'))
        item.formatted_remaining = format_money(item.remaining_amount, item.currency)

    if sort == 'price_desc':
        items.sort(key=lambda x: x.converted_price, reverse=True)
    elif sort == 'price_asc':
        items.sort(key=lambda x: x.converted_price)
    elif sort == 'date':
        items.sort(key=lambda x: x.created_at, reverse=True)
    else:
        items.sort(key=lambda x: (priority_rank.get(x.priority, 1), -x.converted_price))

    metrics = compute_dashboard_metrics(request.user)
    ctx.update({
        'wishlist_items': items,
        'tab': tab,
        'active_wishlist_count': active_count,
        'purchased_wishlist_count': purchased_count,
        'filter_q': q,
        'filter_category': category_id,
        'filter_priority': priority,
        'filter_sort': sort,
        'formatted_wishlist_total': metrics['formatted_wishlist_total'],
        'formatted_wishlist_saved_total': metrics['formatted_wishlist_saved_total'],
    })
    return render(request, 'wishlist.html', ctx)


@login_required
@require_POST
def wishlist_save_view(request):
    item_id = sanitize_text(request.POST.get('item_id', ''), max_length=16)
    is_update = bool(item_id and item_id.isdigit())
    if is_update:
        item = get_object_or_404(WishlistItem, id=int(item_id), user=request.user)
    else:
        item = WishlistItem(user=request.user)

    user_settings = bootstrap_user_defaults(request.user)
    name = sanitize_text(request.POST.get('name', ''), max_length=150)
    if not name:
        messages.error(request, 'Item name is required.')
        return redirect('wishlist')

    try:
        item.price = validate_positive_decimal(request.POST.get('price', '0.00'), field_name='Price', allow_zero=True)
        item.saved_amount = validate_positive_decimal(
            request.POST.get('saved_amount', '0.00'), field_name='Saved amount', allow_zero=True
        )
        item.product_url = sanitize_url(request.POST.get('product_url', ''), max_length=600)
        if 'image_file' in request.FILES and request.FILES['image_file']:
            item.image_url = store_uploaded_file(request.FILES['image_file'], folder='wishlist')
        elif 'image_url' in request.POST:
            raw_img = request.POST.get('image_url', '').strip()
            if raw_img:
                item.image_url = sanitize_url(raw_img, max_length=600)
            elif not item.id:
                item.image_url = ''
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('wishlist')

    item.name = name
    currency_id = sanitize_text(request.POST.get('currency_id', ''), max_length=16)
    if currency_id.isdigit():
        item.currency = Currency.objects.filter(id=int(currency_id), user=request.user).first()
    elif not item.currency_id:
        item.currency = user_settings.main_currency

    cat_id = sanitize_text(request.POST.get('category_id', ''), max_length=16)
    item.category = Category.objects.filter(id=int(cat_id), user=request.user).first() if cat_id.isdigit() else None

    priority = sanitize_text(request.POST.get('priority', 'medium'), max_length=16).lower()
    if priority in ('high', 'medium', 'low'):
        item.priority = priority

    item.target_date = parse_date(request.POST.get('target_date'), fallback=None)
    item.notes = sanitize_text(request.POST.get('notes', ''), max_length=2000, allow_newlines=True)

    item.save()
    log_app_event(
        'wishlist_updated' if is_update else 'wishlist_created',
        request=request,
        user=request.user,
        details=f'id={item.id} name={item.name}',
    )
    return redirect('wishlist')


@login_required
@require_POST
def wishlist_toggle_purchased_view(request, item_id):
    item = get_object_or_404(WishlistItem, id=item_id, user=request.user)
    item.is_purchased = not item.is_purchased
    item.purchased_at = date.today() if item.is_purchased else None
    if item.is_purchased and item.saved_amount < item.price:
        item.saved_amount = item.price
    item.save(update_fields=['is_purchased', 'purchased_at', 'saved_amount', 'updated_at'])
    log_app_event(
        'wishlist_toggled',
        request=request,
        user=request.user,
        details=f'id={item.id} purchased={item.is_purchased}',
    )
    return redirect('wishlist')


@login_required
@require_POST
def wishlist_delete_view(request, item_id):
    item = get_object_or_404(WishlistItem, id=item_id, user=request.user)
    item_name = item.name
    item.delete()
    log_app_event('wishlist_deleted', request=request, user=request.user, details=f'id={item_id} name={item_name}')
    return redirect('wishlist')
