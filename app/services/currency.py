import json
from decimal import Decimal, ROUND_HALF_UP
from urllib.request import Request, urlopen

from django.core.cache import cache
from django.utils import timezone

from ..logging_utils import log_app_event
from ..models import Currency
from .bootstrap import bootstrap_user_defaults


def convert_amount(amount, from_currency, to_currency):
    """Convert an amount between two Currency instances using their rates relative to base."""
    amt = Decimal(str(amount or '0'))
    if not from_currency or not to_currency or from_currency.id == to_currency.id:
        return amt.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    from_rate = Decimal(str(from_currency.rate or '1'))
    to_rate = Decimal(str(to_currency.rate or '1'))
    if from_rate <= 0:
        from_rate = Decimal('1')
    if to_rate <= 0:
        to_rate = Decimal('1')

    converted = (amt / from_rate) * to_rate
    return converted.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def format_money(amount, currency=None):
    amt = Decimal(str(amount or '0')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    symbol = currency.symbol if currency and currency.symbol else '$'
    return f"{symbol}{amt:,.2f}"


def update_exchange_rates_for_user(user):
    """Fetch latest rates from Frankfurter or Fixer and update user's currencies."""
    user_settings = bootstrap_user_defaults(user)
    main_curr = user_settings.main_currency
    base_code = main_curr.code if main_curr else 'USD'

    cache_key = f"fx_rates:{user_settings.exchange_provider}:{base_code}"
    rates = cache.get(cache_key)

    if not rates:
        if user_settings.exchange_provider == 'fixer' and user_settings.fixer_api_key:
            url = f"https://data.fixer.io/api/latest?access_key={user_settings.fixer_api_key}"
        else:
            url = f"https://api.frankfurter.app/latest?from={base_code}"

        req = Request(url, headers={'User-Agent': 'MyKeep/1.0'})
        with urlopen(req, timeout=10) as resp:  # nosec B310
            payload = json.loads(resp.read().decode('utf-8'))
            raw_rates = payload.get('rates', {})
            base_factor = Decimal(str(raw_rates.get(base_code) or '1'))
            if base_factor <= 0:
                base_factor = Decimal('1')
            rates = {
                code: float((Decimal(str(val)) / base_factor).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP))
                for code, val in raw_rates.items()
            }
            rates[base_code] = 1.0
            cache.set(cache_key, rates, timeout=3600 * 6)

    updated = 0
    for curr in Currency.objects.filter(user=user):
        if curr.code == base_code:
            curr.rate = Decimal('1.000000')
            curr.save(update_fields=['rate', 'updated_at'])
            updated += 1
        elif curr.code in rates:
            curr.rate = Decimal(str(rates[curr.code])).quantize(Decimal('0.000001'))
            curr.save(update_fields=['rate', 'updated_at'])
            updated += 1

    user_settings.last_exchange_update = timezone.now()
    user_settings.save(update_fields=['last_exchange_update'])
    log_app_event(
        'exchange_rates_updated',
        user=user,
        details=f'provider={user_settings.exchange_provider} base={base_code} updated={updated}',
    )
    return updated
