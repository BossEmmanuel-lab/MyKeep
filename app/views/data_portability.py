import csv
import hmac
import io
import json
from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.views.decorators.http import require_GET, require_POST

from ..logging_utils import log_app_event, log_security_event
from ..models import Category, Currency, Subscription, UserSettings, WishlistItem
from ..services import bootstrap_user_defaults, compute_dashboard_metrics
from ..validators import (
    sanitize_csv_cell,
    sanitize_text,
    sanitize_url,
    validate_import_upload,
    validate_int_range,
    validate_positive_decimal,
)
from .common import parse_date


@login_required
@require_GET
def export_data_view(request):
    fmt = sanitize_text(request.GET.get('format', 'json'), max_length=10).lower()
    subs = Subscription.objects.filter(user=request.user).select_related(
        'currency', 'category', 'payer', 'payment_method'
    )
    wishes = WishlistItem.objects.filter(user=request.user).select_related('currency', 'category')

    if fmt == 'csv':
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            'Type', 'Name', 'Price', 'Currency', 'Cycle', 'Frequency',
            'Next Payment / Target Date', 'Category', 'Payment Method', 'Payer', 'URL', 'Notes',
        ])
        for s in subs:
            writer.writerow([
                'Subscription',
                sanitize_csv_cell(s.name),
                str(s.price),
                sanitize_csv_cell(s.currency.code if s.currency else 'USD'),
                sanitize_csv_cell(s.get_cycle_display()),
                s.frequency,
                s.next_payment.isoformat() if s.next_payment else '',
                sanitize_csv_cell(s.category.name if s.category else ''),
                sanitize_csv_cell(s.payment_method.name if s.payment_method else ''),
                sanitize_csv_cell(s.payer.name if s.payer else ''),
                sanitize_csv_cell(s.url),
                sanitize_csv_cell(s.notes),
            ])
        for w in wishes:
            writer.writerow([
                'Wishlist',
                sanitize_csv_cell(w.name),
                str(w.price),
                sanitize_csv_cell(w.currency.code if w.currency else 'USD'),
                sanitize_csv_cell(w.priority),
                1,
                w.target_date.isoformat() if w.target_date else '',
                sanitize_csv_cell(w.category.name if w.category else ''),
                '',
                '',
                sanitize_csv_cell(w.product_url),
                sanitize_csv_cell(w.notes),
            ])
        log_app_event('data_exported', request=request, user=request.user, details='format=csv')
        resp = HttpResponse(buf.getvalue(), content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = 'attachment; filename="mykeep_export.csv"'
        return resp

    payload = {
        'subscriptions': [
            {
                'name': s.name,
                'price': str(s.price),
                'currency': s.currency.code if s.currency else 'USD',
                'cycle': s.cycle,
                'frequency': s.frequency,
                'next_payment': s.next_payment.isoformat() if s.next_payment else None,
                'auto_renew': s.auto_renew,
                'inactive': s.inactive,
                'category': s.category.name if s.category else None,
                'payer': s.payer.name if s.payer else None,
                'payment_method': s.payment_method.name if s.payment_method else None,
                'logo_url': s.logo_url,
                'url': s.url,
                'notes': s.notes,
            }
            for s in subs
        ],
        'wishlist': [
            {
                'name': w.name,
                'price': str(w.price),
                'saved_amount': str(w.saved_amount),
                'currency': w.currency.code if w.currency else 'USD',
                'category': w.category.name if w.category else None,
                'priority': w.priority,
                'image_url': w.image_url,
                'product_url': w.product_url,
                'target_date': w.target_date.isoformat() if w.target_date else None,
                'is_purchased': w.is_purchased,
                'notes': w.notes,
            }
            for w in wishes
        ],
    }
    log_app_event('data_exported', request=request, user=request.user, details='format=json')
    resp = HttpResponse(json.dumps(payload, indent=2), content_type='application/json')
    resp['Content-Disposition'] = 'attachment; filename="mykeep_export.json"'
    return resp


@login_required
@require_POST
def import_data_view(request):
    upload = request.FILES.get('import_file')
    try:
        raw_text, _ = validate_import_upload(upload)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('settings')

    user_settings = bootstrap_user_defaults(request.user)
    default_curr = user_settings.main_currency
    imported_count = 0

    try:
        data = json.loads(raw_text)
        sub_list = data if isinstance(data, list) else data.get('subscriptions', [])
        wish_list = [] if isinstance(data, list) else data.get('wishlist', [])

        for row in (sub_list if isinstance(sub_list, list) else [])[:500]:
            if not isinstance(row, dict):
                continue
            name = sanitize_text(row.get('name') or row.get('Name') or '', max_length=120)
            if not name:
                continue
            price_raw = str(row.get('price') or row.get('Price') or '0').replace('$', '').replace('€', '').replace('£', '').strip()
            cat_name = sanitize_text(row.get('category') or row.get('category_name') or '', max_length=80)
            cat = Category.objects.get_or_create(user=request.user, name=cat_name)[0] if cat_name else None
            curr_code = sanitize_text(row.get('currency') or row.get('currency_code') or '', max_length=10).upper()
            curr = Currency.objects.filter(user=request.user, code=curr_code).first() or default_curr

            try:
                price_val = validate_positive_decimal(price_raw, allow_zero=True)
            except ValidationError:
                price_val = Decimal('0.00')

            try:
                safe_url = sanitize_url(row.get('url') or '', max_length=500)
            except ValidationError:
                safe_url = ''

            Subscription.objects.create(
                user=request.user,
                name=name,
                price=price_val,
                currency=curr,
                cycle=validate_int_range(row.get('cycle', 3), 3, 1, 5),
                frequency=validate_int_range(row.get('frequency', 1), 1, 1, 365),
                next_payment=parse_date(row.get('next_payment'), fallback=date.today()),
                category=cat,
                url=safe_url,
                notes=sanitize_text(row.get('notes') or '', max_length=2000, allow_newlines=True),
            )
            imported_count += 1

        for w in (wish_list if isinstance(wish_list, list) else [])[:500]:
            if not isinstance(w, dict):
                continue
            name = sanitize_text(w.get('name') or '', max_length=150)
            if not name:
                continue
            try:
                price_val = validate_positive_decimal(w.get('price', '0'), allow_zero=True)
                saved_val = validate_positive_decimal(w.get('saved_amount', '0'), allow_zero=True)
            except ValidationError:
                price_val, saved_val = Decimal('0.00'), Decimal('0.00')

            try:
                safe_product_url = sanitize_url(w.get('product_url') or '', max_length=600)
                safe_image_url = sanitize_url(w.get('image_url') or '', max_length=600)
            except ValidationError:
                safe_product_url, safe_image_url = '', ''

            WishlistItem.objects.create(
                user=request.user,
                name=name,
                price=price_val,
                saved_amount=saved_val,
                currency=default_curr,
                priority=w.get('priority', 'medium') if w.get('priority') in ('high', 'medium', 'low') else 'medium',
                product_url=safe_product_url,
                image_url=safe_image_url,
                notes=sanitize_text(w.get('notes', ''), max_length=2000, allow_newlines=True),
            )
            imported_count += 1
    except json.JSONDecodeError:
        reader = csv.DictReader(io.StringIO(raw_text))
        for idx, row in enumerate(reader):
            if idx >= 500:
                break
            name = sanitize_text(row.get('Name') or row.get('name') or '', max_length=120)
            if not name:
                continue
            row_type = sanitize_text(row.get('Type') or 'Subscription', max_length=32).lower()
            price_raw = (row.get('Price') or row.get('price') or '0').replace('$', '').replace('€', '').strip()
            try:
                price_val = validate_positive_decimal(price_raw, allow_zero=True)
            except ValidationError:
                price_val = Decimal('0.00')

            if row_type == 'wishlist':
                WishlistItem.objects.create(
                    user=request.user,
                    name=name,
                    price=price_val,
                    currency=default_curr,
                    notes=sanitize_text(row.get('Notes') or '', max_length=2000, allow_newlines=True),
                )
            else:
                Subscription.objects.create(
                    user=request.user,
                    name=name,
                    price=price_val,
                    currency=default_curr,
                    next_payment=parse_date(row.get('Next Payment') or row.get('Next Payment / Target Date'), fallback=date.today()),
                    notes=sanitize_text(row.get('Notes') or '', max_length=2000, allow_newlines=True),
                )
            imported_count += 1

    log_security_event('data_imported', request=request, user=request.user, details=f'count={imported_count}')
    messages.success(request, f'Imported {imported_count} items.')
    return redirect('settings')


@require_GET
def api_summary_view(request):
    api_key = sanitize_text(request.headers.get('X-API-Key') or request.GET.get('api_key') or '', max_length=64)
    user = request.user if request.user.is_authenticated else None
    if not user and api_key:
        us = UserSettings.objects.filter(api_key=api_key).select_related('user').first()
        if us and hmac.compare_digest(us.api_key, api_key):
            user = us.user
    if not user:
        log_security_event('api_unauthorized', request=request, level='warning')
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    metrics = compute_dashboard_metrics(user)
    return JsonResponse({
        'monthly_total': str(metrics['monthly_total']),
        'yearly_projection': str(metrics['yearly_projection']),
        'active_subscriptions': metrics['active_count'],
        'due_next_7_days': str(metrics['due_next_7_days']),
        'wishlist_total': str(metrics['wishlist_total']),
        'wishlist_count': metrics['wishlist_count'],
    })
