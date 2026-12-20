from .auth import login_2fa_view, login_view, logout_view, register_view
from .calendar import calendar_view, export_ical_view
from .common import health_view, pwa_manifest_view, pwa_service_worker_view
from .dashboard import dashboard_view, stats_view
from .data_portability import api_summary_view, export_data_view, import_data_view
from .settings import (
    settings_apply_update_view,
    settings_change_password_view,
    settings_check_update_view,
    settings_manage_taxonomy_view,
    settings_save_general_view,
    settings_save_notifications_view,
    settings_totp_setup_view,
    settings_view,
    theme_toggle_view,
)
from .subscriptions import (
    subscription_clone_view,
    subscription_delete_view,
    subscription_renew_view,
    subscription_save_view,
    subscriptions_bulk_action_view,
    subscriptions_view,
)
from .wishlist import (
    wishlist_delete_view,
    wishlist_save_view,
    wishlist_toggle_purchased_view,
    wishlist_view,
)

__all__ = [
    'api_summary_view',
    'calendar_view',
    'dashboard_view',
    'export_data_view',
    'export_ical_view',
    'health_view',
    'import_data_view',
    'login_2fa_view',
    'login_view',
    'logout_view',
    'pwa_manifest_view',
    'pwa_service_worker_view',
    'register_view',
    'settings_apply_update_view',
    'settings_change_password_view',
    'settings_check_update_view',
    'settings_manage_taxonomy_view',
    'settings_save_general_view',
    'settings_save_notifications_view',
    'settings_totp_setup_view',
    'settings_view',
    'stats_view',
    'subscription_clone_view',
    'subscription_delete_view',
    'subscription_renew_view',
    'subscription_save_view',
    'subscriptions_bulk_action_view',
    'subscriptions_view',
    'theme_toggle_view',
    'wishlist_delete_view',
    'wishlist_save_view',
    'wishlist_toggle_purchased_view',
    'wishlist_view',
]
