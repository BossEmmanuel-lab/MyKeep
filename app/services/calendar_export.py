from ..models import Subscription, WishlistItem
from ..validators import sanitize_ical_text
from .currency import format_money


def generate_ical_feed(user):
    """Build RFC 5545 iCalendar feed for active subscriptions and target wishlist dates."""
    lines = [
        'BEGIN:VCALENDAR',
        'VERSION:2.0',
        'PRODID:-//MyKeep//Subscription & Wishlist Tracker//EN',
        'CALSCALE:GREGORIAN',
        'METHOD:PUBLISH',
    ]
    subs = Subscription.objects.filter(user=user, inactive=False).select_related('currency')
    for sub in subs:
        if not sub.next_payment:
            continue
        dt_str = sub.next_payment.strftime('%Y%m%d')
        price_str = format_money(sub.price, sub.currency)
        summary = sanitize_ical_text(f"{sub.name} ({price_str})", max_length=200)
        desc = sanitize_ical_text(f"Billing Cycle: {sub.cycle_label}\nNotes: {sub.notes}", max_length=600)
        lines.extend([
            'BEGIN:VEVENT',
            f'UID:mykeep-sub-{sub.id}@mykeep.local',
            f'DTSTART;VALUE=DATE:{dt_str}',
            f'DTEND;VALUE=DATE:{dt_str}',
            f'SUMMARY:{summary}',
            f'DESCRIPTION:{desc}',
            'END:VEVENT',
        ])

    wishes = WishlistItem.objects.filter(
        user=user, is_purchased=False, target_date__isnull=False
    ).select_related('currency')
    for item in wishes:
        dt_str = item.target_date.strftime('%Y%m%d')
        price_str = format_money(item.price, item.currency)
        summary = sanitize_ical_text(f"Wishlist Target: {item.name} ({price_str})", max_length=200)
        desc = sanitize_ical_text(f"Store URL: {item.product_url}\nNotes: {item.notes}", max_length=600)
        lines.extend([
            'BEGIN:VEVENT',
            f'UID:mykeep-wish-{item.id}@mykeep.local',
            f'DTSTART;VALUE=DATE:{dt_str}',
            f'DTEND;VALUE=DATE:{dt_str}',
            f'SUMMARY:{summary}',
            f'DESCRIPTION:{desc}',
            'END:VEVENT',
        ])

    lines.append('END:VCALENDAR')
    return '\r\n'.join(lines)
