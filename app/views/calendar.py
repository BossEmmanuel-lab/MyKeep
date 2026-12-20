import calendar
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render

from ..logging_utils import log_app_event
from ..models import Subscription, WishlistItem
from ..services import convert_amount, format_money, generate_ical_feed
from .common import base_context


def _add_months(dt, months):
    total = (dt.year * 12 + (dt.month - 1)) + months
    year, month_idx = divmod(total, 12)
    month = month_idx + 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _occurrences_in_month(sub, year, month):
    if not sub.next_payment:
        return []
    first_day = date(year, month, 1)
    last_day = date(year, month, calendar.monthrange(year, month)[1])
    occ = sub.next_payment
    if occ > last_day:
        return []

    if sub.cycle == Subscription.CYCLE_ONCE:
        return [occ] if first_day <= occ <= last_day else []

    freq = max(int(sub.frequency or 1), 1)
    results = []
    if sub.cycle == Subscription.CYCLE_DAILY:
        if occ < first_day:
            delta_days = (first_day - occ).days
            steps = (delta_days + freq - 1) // freq
            occ = occ + timedelta(days=steps * freq)
        while occ <= last_day:
            results.append(occ)
            occ = occ + timedelta(days=freq)
    elif sub.cycle == Subscription.CYCLE_WEEKLY:
        step_days = 7 * freq
        if occ < first_day:
            delta_days = (first_day - occ).days
            steps = (delta_days + step_days - 1) // step_days
            occ = occ + timedelta(days=steps * step_days)
        while occ <= last_day:
            results.append(occ)
            occ = occ + timedelta(days=step_days)
    elif sub.cycle == Subscription.CYCLE_MONTHLY:
        if occ < first_day:
            month_diff = (year - occ.year) * 12 + (month - occ.month)
            steps = max(0, (month_diff + freq - 1) // freq)
            occ = _add_months(occ, steps * freq)
        while occ <= last_day:
            if occ >= first_day:
                results.append(occ)
            occ = _add_months(occ, freq)
    elif sub.cycle == Subscription.CYCLE_YEARLY:
        step_months = 12 * freq
        if occ < first_day:
            year_diff = year - occ.year
            steps = max(0, year_diff // freq)
            occ = _add_months(occ, steps * step_months)
            if occ < first_day:
                occ = _add_months(occ, step_months)
        if first_day <= occ <= last_day:
            results.append(occ)
    return results


@login_required
def calendar_view(request):
    ctx = base_context(request, active_nav='calendar')
    main_curr = ctx['main_currency']

    today = date.today()
    try:
        year = min(max(int(request.GET.get('year', today.year)), 2000), 2100)
        month = int(request.GET.get('month', today.month))
    except ValueError:
        year, month = today.year, today.month

    if month < 1:
        month = 12
        year -= 1
    elif month > 12:
        month = 1
        year += 1

    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    next_month = month + 1 if month < 12 else 1
    next_year = year if month < 12 else year + 1

    cal = calendar.Calendar(firstweekday=6)
    month_days = list(cal.itermonthdates(year, month))

    subs = Subscription.objects.filter(user=request.user, inactive=False).select_related('currency')
    wishes = WishlistItem.objects.filter(
        user=request.user, is_purchased=False, target_date__isnull=False
    ).select_related('currency')

    events_by_date = {}
    monthly_due_total = Decimal('0.00')

    for sub in subs:
        occs = _occurrences_in_month(sub, year, month)
        if not occs:
            continue
        conv = convert_amount(sub.price, sub.currency, main_curr)
        formatted = format_money(sub.price, sub.currency)
        for occ in occs:
            events_by_date.setdefault(occ, []).append({
                'name': sub.name,
                'price': formatted,
                'type': 'subscription',
            })
            monthly_due_total += conv

    for item in wishes:
        if item.target_date and item.target_date.year == year and item.target_date.month == month:
            events_by_date.setdefault(item.target_date, []).append({
                'name': f"Wishlist: {item.name}",
                'price': format_money(item.price, item.currency),
                'type': 'wishlist',
            })

    weeks = []
    for i in range(0, len(month_days), 7):
        week_row = []
        for d in month_days[i:i + 7]:
            week_row.append({
                'date': d,
                'day': d.day,
                'in_month': d.month == month,
                'is_today': d == today,
                'events': events_by_date.get(d, []),
            })
        weeks.append(week_row)

    ctx.update({
        'year': year,
        'month': month,
        'month_name': calendar.month_name[month],
        'prev_month': prev_month,
        'prev_year': prev_year,
        'next_month': next_month,
        'next_year': next_year,
        'weeks': weeks,
        'formatted_monthly_due_total': format_money(monthly_due_total, main_curr),
    })
    return render(request, 'calendar.html', ctx)


@login_required
def export_ical_view(request):
    ical_content = generate_ical_feed(request.user)
    log_app_event('ical_exported', request=request, user=request.user)
    response = HttpResponse(ical_content, content_type='text/calendar; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="mykeep.ics"'
    return response
