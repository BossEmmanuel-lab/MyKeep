from decimal import Decimal

from ..logging_utils import log_app_event
from ..models import (
    Category,
    Currency,
    HouseholdMember,
    NotificationConfig,
    PaymentMethod,
    UserSettings,
)

DEFAULT_CURRENCIES = [
    ('US Dollar', 'USD', '$', Decimal('1.000000')),
    ('Euro', 'EUR', '€', Decimal('0.920000')),
    ('British Pound', 'GBP', '£', Decimal('0.790000')),
    ('Canadian Dollar', 'CAD', 'CA$', Decimal('1.360000')),
    ('Japanese Yen', 'JPY', '¥', Decimal('152.000000')),
    ('Nigerian Naira', 'NGN', '₦', Decimal('1600.000000')),
]

DEFAULT_CATEGORIES = [
    'Entertainment',
    'Development',
    'Music',
    'Infrastructure',
    'Productivity',
    'Utilities',
    'Hardware & Tech',
    'Home & Office',
]

DEFAULT_PAYMENT_METHODS = [
    'Credit Card',
    'Debit Card',
    'PayPal',
    'Apple Pay',
    'Bank Transfer',
]


def bootstrap_user_defaults(user):
    """Ensure a user has default currencies, categories, household, payment methods, and settings."""
    created_currencies = {}
    for name, code, symbol, rate in DEFAULT_CURRENCIES:
        curr, _ = Currency.objects.get_or_create(
            user=user,
            code=code,
            defaults={'name': name, 'symbol': symbol, 'rate': rate},
        )
        created_currencies[code] = curr

    for idx, cat_name in enumerate(DEFAULT_CATEGORIES):
        Category.objects.get_or_create(
            user=user,
            name=cat_name,
            defaults={'sort_order': idx},
        )

    for pm_name in DEFAULT_PAYMENT_METHODS:
        PaymentMethod.objects.get_or_create(
            user=user,
            name=pm_name,
        )

    if not HouseholdMember.objects.filter(user=user).exists():
        HouseholdMember.objects.create(
            user=user,
            name=user.first_name or user.username,
            email=user.email or '',
        )

    user_settings, created = UserSettings.objects.get_or_create(
        user=user,
        defaults={
            'main_currency': created_currencies.get('USD'),
            'monthly_budget': Decimal('200.00'),
            'theme': 'dark',
        },
    )
    if created:
        log_app_event('user_defaults_bootstrapped', user=user, details='theme=dark currency=USD')

    if not user_settings.main_currency:
        user_settings.main_currency = created_currencies.get('USD') or Currency.objects.filter(user=user).first()
        user_settings.save(update_fields=['main_currency'])

    NotificationConfig.objects.get_or_create(user=user)
    return user_settings
