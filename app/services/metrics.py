from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from ..models import (
    AIRecommendation,
    Subscription,
    WishlistItem,
    YearlyCostSnapshot,
)
from .bootstrap import bootstrap_user_defaults
from .currency import convert_amount, format_money

CHART_PALETTE = [
    '#0071E3',
    '#5E5CE6',
    '#30D158',
    '#FF9F0A',
    '#BF5AF2',
    '#FF375F',
    '#64D2FF',
    '#AC8E68',
]


def _build_breakdown_list(totals_dict, monthly_total, main_curr):
    rows = []
    circumference = 251.327  # 2 * pi * 40
    cumulative_pct = 0.0
    for idx, (k, v) in enumerate(sorted(totals_dict.items(), key=lambda x: x[1], reverse=True)):
        exact_pct = float((v / monthly_total * Decimal('100'))) if monthly_total > 0 else 0.0
        share_pct = int(round(exact_pct))
        seg_len = round((exact_pct / 100.0) * circumference, 2)
        dash_offset = round(-((cumulative_pct / 100.0) * circumference), 2)
        cumulative_pct += exact_pct
        rows.append({
            'name': k,
            'monthly': v,
            'yearly': (v * Decimal('12')).quantize(Decimal('0.01')),
            'formatted': format_money(v, main_curr),
            'formatted_yearly': format_money(v * Decimal('12'), main_curr),
            'share_pct': share_pct,
            'exact_pct': round(exact_pct, 1),
            'color': CHART_PALETTE[idx % len(CHART_PALETTE)],
            'dash_array': f"{max(seg_len - 2.0, 1.0 if seg_len > 0 else 0.0)} {circumference}",
            'dash_offset': dash_offset,
        })
    return rows


def _build_cashflow_projection(active_subs, today, main_curr):
    month_names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
    cashflow_months = []
    for offset in range(12):
        m_num = ((today.month - 1 + offset) % 12) + 1
        y_num = today.year + ((today.month - 1 + offset) // 12)
        m_total = Decimal('0.00')
        for sub in active_subs:
            conv = sub.converted_price
            if sub.cycle == Subscription.CYCLE_MONTHLY and sub.frequency == 1:
                m_total += conv
            elif sub.cycle == Subscription.CYCLE_WEEKLY:
                m_total += (conv * Decimal('4.33') / Decimal(max(sub.frequency, 1))).quantize(Decimal('0.01'))
            elif sub.cycle == Subscription.CYCLE_DAILY:
                m_total += (conv * Decimal('30') / Decimal(max(sub.frequency, 1))).quantize(Decimal('0.01'))
            elif sub.cycle == Subscription.CYCLE_YEARLY:
                if sub.next_payment and sub.next_payment.month == m_num:
                    m_total += conv
            elif sub.cycle == Subscription.CYCLE_MONTHLY and sub.frequency > 1:
                if sub.next_payment:
                    diff_months = (y_num - sub.next_payment.year) * 12 + (m_num - sub.next_payment.month)
                    if diff_months >= 0 and diff_months % sub.frequency == 0:
                        m_total += conv
        cashflow_months.append({
            'label': month_names[m_num - 1],
            'year': y_num,
            'amount': m_total.quantize(Decimal('0.01')),
            'formatted': format_money(m_total, main_curr),
        })

    max_cf = max((m['amount'] for m in cashflow_months), default=Decimal('1.00'))
    if max_cf <= 0:
        max_cf = Decimal('1.00')

    chart_w = 660.0
    chart_h = 160.0
    pad_top = 20.0
    usable_h = chart_h - pad_top - 20.0
    step_x = chart_w / 11.0
    pts = []
    for i, m in enumerate(cashflow_months):
        ratio = float(m['amount'] / max_cf) if max_cf > 0 else 0.0
        m['height_pct'] = max(int(round(ratio * 100)), 8 if m['amount'] > 0 else 4)
        cx = round(i * step_x, 1)
        cy = round(pad_top + usable_h * (1.0 - ratio), 1)
        m['cx'] = cx
        m['cy'] = cy
        pts.append((cx, cy))

    if pts:
        d_parts = [f"M {pts[0][0]} {pts[0][1]}"]
        for i in range(len(pts) - 1):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            cpx1 = round(x0 + (x1 - x0) * 0.45, 1)
            cpx2 = round(x1 - (x1 - x0) * 0.45, 1)
            d_parts.append(f"C {cpx1} {y0}, {cpx2} {y1}, {x1} {y1}")
        svg_line = ' '.join(d_parts)
        svg_area = f"{svg_line} L {pts[-1][0]} {chart_h} L {pts[0][0]} {chart_h} Z"
    else:
        svg_line = ''
        svg_area = ''

    return cashflow_months, svg_line, svg_area


def compute_dashboard_metrics(user):
    """Compute summary metrics, upcoming renewals, overdue renewals, and wishlist totals."""
    user_settings = bootstrap_user_defaults(user)
    main_curr = user_settings.main_currency

    active_subs = list(
        Subscription.objects.filter(user=user, inactive=False)
        .select_related('currency', 'category', 'payer', 'payment_method')
    )
    inactive_subs = list(
        Subscription.objects.filter(user=user, inactive=True)
        .select_related('currency')
    )

    monthly_total = Decimal('0.00')
    due_next_7_days = Decimal('0.00')
    due_next_7_count = 0
    today = date.today()
    seven_days = today + timedelta(days=7)
    thirty_days = today + timedelta(days=30)

    upcoming_renewals = []
    overdue_renewals = []
    upcoming_cancellations = []
    category_totals = {}
    member_totals = {}
    payment_method_totals = {}
    most_expensive_sub = None
    most_expensive_monthly = Decimal('0.00')

    for sub in active_subs:
        converted_price = convert_amount(sub.price, sub.currency, main_curr)
        sub.converted_price = converted_price
        sub.formatted_price = format_money(sub.price, sub.currency)
        sub.formatted_converted_price = format_money(converted_price, main_curr)
        sub.is_different_currency = bool(sub.currency and main_curr and sub.currency.id != main_curr.id)

        monthly_cost = (converted_price * sub.monthly_multiplier()).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP
        )
        sub.monthly_equivalent = monthly_cost
        monthly_total += monthly_cost

        if monthly_cost >= most_expensive_monthly:
            most_expensive_monthly = monthly_cost
            most_expensive_sub = sub

        cat_name = sub.category.name if sub.category else 'Uncategorized'
        category_totals[cat_name] = category_totals.get(cat_name, Decimal('0.00')) + monthly_cost

        member_name = sub.payer.name if sub.payer else 'Default'
        member_totals[member_name] = member_totals.get(member_name, Decimal('0.00')) + monthly_cost

        pm_name = sub.payment_method.name if sub.payment_method else 'Unspecified'
        payment_method_totals[pm_name] = payment_method_totals.get(pm_name, Decimal('0.00')) + monthly_cost

        if sub.cancellation_date and sub.cancellation_date >= today:
            upcoming_cancellations.append(sub)

        if sub.next_payment:
            if sub.next_payment < today and not sub.auto_renew and sub.cycle != Subscription.CYCLE_ONCE:
                overdue_renewals.append(sub)
            elif today <= sub.next_payment <= thirty_days:
                upcoming_renewals.append(sub)
            if today <= sub.next_payment <= seven_days:
                due_next_7_days += converted_price
                due_next_7_count += 1

    upcoming_renewals.sort(key=lambda s: s.next_payment)
    overdue_renewals.sort(key=lambda s: s.next_payment)
    upcoming_cancellations.sort(key=lambda s: s.cancellation_date)

    monthly_savings = Decimal('0.00')
    for sub in inactive_subs:
        converted_price = convert_amount(sub.price, sub.currency, main_curr)
        monthly_savings += (converted_price * sub.monthly_multiplier()).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP
        )

    wishlist_qs = list(
        WishlistItem.objects.filter(user=user, is_purchased=False).select_related('currency', 'category')
    )
    wishlist_total = Decimal('0.00')
    wishlist_saved_total = Decimal('0.00')
    for item in wishlist_qs:
        item.converted_price = convert_amount(item.price, item.currency, main_curr)
        item.converted_saved = convert_amount(item.saved_amount, item.currency, main_curr)
        item.formatted_price = format_money(item.price, item.currency)
        item.formatted_converted_price = format_money(item.converted_price, main_curr)
        wishlist_total += item.converted_price
        wishlist_saved_total += item.converted_saved

    yearly_projection = (monthly_total * Decimal('12')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    budget = user_settings.monthly_budget or Decimal('0.00')
    budget_remaining = max(budget - monthly_total, Decimal('0.00'))

    sorted_categories = _build_breakdown_list(category_totals, monthly_total, main_curr)
    sorted_members = _build_breakdown_list(member_totals, monthly_total, main_curr)
    sorted_payment_methods = _build_breakdown_list(payment_method_totals, monthly_total, main_curr)
    cashflow_months, cashflow_svg_line, cashflow_svg_area = _build_cashflow_projection(
        active_subs, today, main_curr
    )

    average_monthly_per_sub = (
        (monthly_total / Decimal(len(active_subs))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if active_subs
        else Decimal('0.00')
    )
    over_budget_amount = max(monthly_total - budget, Decimal('0.00')) if budget > 0 else Decimal('0.00')
    budget_used_pct = (
        ((monthly_total / budget) * Decimal('100')).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
        if budget > 0
        else Decimal('0.0')
    )

    return {
        'main_currency': main_curr,
        'monthly_total': monthly_total,
        'formatted_monthly_total': format_money(monthly_total, main_curr),
        'yearly_projection': yearly_projection,
        'formatted_yearly_projection': format_money(yearly_projection, main_curr),
        'monthly_budget': budget,
        'formatted_monthly_budget': format_money(budget, main_curr),
        'budget_remaining': budget_remaining,
        'formatted_budget_remaining': format_money(budget_remaining, main_curr),
        'over_budget_amount': over_budget_amount,
        'formatted_over_budget_amount': format_money(over_budget_amount, main_curr),
        'budget_used_pct': budget_used_pct,
        'active_count': len(active_subs),
        'inactive_count': len(inactive_subs),
        'monthly_savings': monthly_savings,
        'formatted_monthly_savings': format_money(monthly_savings, main_curr),
        'formatted_yearly_savings': format_money(monthly_savings * Decimal('12'), main_curr),
        'average_monthly_per_sub': average_monthly_per_sub,
        'formatted_average_monthly_per_sub': format_money(average_monthly_per_sub, main_curr),
        'most_expensive_sub': most_expensive_sub,
        'formatted_most_expensive_monthly': format_money(most_expensive_monthly, main_curr),
        'due_next_7_days': due_next_7_days,
        'formatted_due_next_7_days': format_money(due_next_7_days, main_curr),
        'due_next_7_count': due_next_7_count,
        'upcoming_renewals': upcoming_renewals,
        'overdue_renewals': overdue_renewals,
        'upcoming_cancellations': upcoming_cancellations,
        'wishlist_items': wishlist_qs,
        'wishlist_count': len(wishlist_qs),
        'wishlist_total': wishlist_total,
        'formatted_wishlist_total': format_money(wishlist_total, main_curr),
        'wishlist_saved_total': wishlist_saved_total,
        'formatted_wishlist_saved_total': format_money(wishlist_saved_total, main_curr),
        'category_breakdown': sorted_categories,
        'member_breakdown': sorted_members,
        'payment_method_breakdown': sorted_payment_methods,
        'cashflow_months': cashflow_months,
        'cashflow_svg_line': cashflow_svg_line,
        'cashflow_svg_area': cashflow_svg_area,
    }


def record_yearly_cost_snapshot(user):
    """Record a historical snapshot of monthly and yearly recurring spend."""
    metrics = compute_dashboard_metrics(user)
    snapshot, _ = YearlyCostSnapshot.objects.update_or_create(
        user=user,
        recorded_date=date.today(),
        defaults={
            'total_monthly': metrics['monthly_total'],
            'total_yearly': metrics['yearly_projection'],
            'active_count': metrics['active_count'],
        },
    )
    return snapshot


def generate_local_recommendations(user):
    """Generate actionable cost optimization recommendations locally."""
    metrics = compute_dashboard_metrics(user)
    main_curr = metrics['main_currency']
    subs = Subscription.objects.filter(user=user, inactive=False).select_related('currency', 'category')

    AIRecommendation.objects.filter(user=user).delete()
    created = []

    by_category = {}
    for sub in subs:
        cat_name = sub.category.name if sub.category else 'Other'
        by_category.setdefault(cat_name, []).append(sub)

    for cat_name, items in by_category.items():
        if len(items) >= 2:
            total_cat = sum(
                convert_amount(s.price, s.currency, main_curr) * s.monthly_multiplier()
                for s in items
            )
            names = ', '.join(s.name for s in items[:3])
            rec = AIRecommendation.objects.create(
                user=user,
                title=f"Consolidate {len(items)} {cat_name} subscriptions",
                description=(
                    f"You have multiple active services in {cat_name} ({names}). "
                    "Rotating or consolidating could lower monthly burn."
                ),
                savings=f"{format_money(total_cat * Decimal('0.35'), main_curr)}/mo",
            )
            created.append(rec)

    monthly_subs = [s for s in subs if s.cycle == Subscription.CYCLE_MONTHLY and s.frequency == 1]
    for sub in monthly_subs[:2]:
        conv = convert_amount(sub.price, sub.currency, main_curr)
        annual_save = (conv * Decimal('2')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if annual_save > 0:
            rec = AIRecommendation.objects.create(
                user=user,
                title=f"Consider annual billing for {sub.name}",
                description=(
                    f"Switching {sub.name} from monthly to annual billing "
                    "typically saves ~16% (2 months free)."
                ),
                savings=f"{format_money(annual_save, main_curr)}/yr",
            )
            created.append(rec)

    return created
