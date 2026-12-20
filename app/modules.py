from dataclasses import dataclass, field
from django.conf import settings
from django.urls import path


@dataclass(frozen=True)
class FeatureModule:
    key: str
    label: str
    mobile_label: str
    section: str
    url_name: str
    icon: str
    core: bool = False  # Core modules cannot be disabled (e.g. dashboard, settings)
    mobile_primary: bool = False  # Shown directly in the mobile bottom bar (rest go in More sheet)
    urlpatterns_factory: object = None
    dashboard_widgets: tuple = field(default_factory=tuple)


def _dashboard_urls():
    from . import views
    return [
        path('', views.dashboard_view, name='dashboard'),
        path('api/summary/', views.api_summary_view, name='api_summary'),
    ]


def _subscriptions_urls():
    from . import views
    return [
        path('subscriptions/', views.subscriptions_view, name='subscriptions'),
        path('subscriptions/save/', views.subscription_save_view, name='subscription_save'),
        path('subscriptions/bulk/', views.subscriptions_bulk_action_view, name='subscriptions_bulk_action'),
        path('subscriptions/<int:sub_id>/renew/', views.subscription_renew_view, name='subscription_renew'),
        path('subscriptions/<int:sub_id>/clone/', views.subscription_clone_view, name='subscription_clone'),
        path('subscriptions/<int:sub_id>/delete/', views.subscription_delete_view, name='subscription_delete'),
    ]


def _wishlist_urls():
    from . import views
    return [
        path('wishlist/', views.wishlist_view, name='wishlist'),
        path('wishlist/save/', views.wishlist_save_view, name='wishlist_save'),
        path('wishlist/<int:item_id>/toggle-purchased/', views.wishlist_toggle_purchased_view, name='wishlist_toggle_purchased'),
        path('wishlist/<int:item_id>/delete/', views.wishlist_delete_view, name='wishlist_delete'),
    ]


def _calendar_urls():
    from . import views
    return [
        path('calendar/', views.calendar_view, name='calendar'),
        path('calendar/ical/', views.export_ical_view, name='export_ical'),
    ]


def _stats_urls():
    from . import views
    return [
        path('stats/', views.stats_view, name='stats'),
    ]


def _settings_urls():
    from . import views
    return [
        path('settings/', views.settings_view, name='settings'),
        path('settings/general/', views.settings_save_general_view, name='settings_save_general'),
        path('settings/totp/', views.settings_totp_setup_view, name='settings_totp_setup'),
        path('settings/password/', views.settings_change_password_view, name='settings_change_password'),
        path('settings/theme-toggle/', views.theme_toggle_view, name='theme_toggle'),
        path('settings/update/check/', views.settings_check_update_view, name='settings_check_update'),
        path('settings/update/apply/', views.settings_apply_update_view, name='settings_apply_update'),
        path('settings/taxonomy/', views.settings_manage_taxonomy_view, name='settings_manage_taxonomy'),
        path('settings/notifications/', views.settings_save_notifications_view, name='settings_save_notifications'),
        path('settings/export/', views.export_data_view, name='export_data'),
        path('settings/import/', views.import_data_view, name='import_data'),
    ]


# Ordered registry of pluggable product modules.
# Add a new FeatureModule here to automatically wire its routes, sidebar nav, and mobile dock.
FEATURE_MODULES = [
    FeatureModule(
        key='dashboard',
        label='Dashboard',
        mobile_label='Home',
        section='Workspace',
        url_name='dashboard',
        icon='dashboard',
        core=True,
        mobile_primary=True,
        urlpatterns_factory=_dashboard_urls,
    ),
    FeatureModule(
        key='subscriptions',
        label='Subscriptions',
        mobile_label='Subs',
        section='Workspace',
        url_name='subscriptions',
        icon='subscriptions',
        mobile_primary=True,
        urlpatterns_factory=_subscriptions_urls,
    ),
    FeatureModule(
        key='wishlist',
        label='Wishlist',
        mobile_label='Wishlist',
        section='Workspace',
        url_name='wishlist',
        icon='wishlist',
        mobile_primary=True,
        urlpatterns_factory=_wishlist_urls,
        dashboard_widgets=('widgets/wishlist_summary.html',),
    ),
    FeatureModule(
        key='calendar',
        label='Calendar',
        mobile_label='Calendar',
        section='Planning',
        url_name='calendar',
        icon='calendar',
        urlpatterns_factory=_calendar_urls,
    ),
    FeatureModule(
        key='stats',
        label='Statistics',
        mobile_label='Stats',
        section='Planning',
        url_name='stats',
        icon='stats',
        urlpatterns_factory=_stats_urls,
    ),
    FeatureModule(
        key='settings',
        label='Settings',
        mobile_label='Settings',
        section='System',
        url_name='settings',
        icon='settings',
        core=True,
        urlpatterns_factory=_settings_urls,
    ),
]


def get_disabled_module_keys():
    raw = getattr(settings, 'DISABLED_MODULES', set())
    if isinstance(raw, str):
        return {k.strip().lower() for k in raw.split(',') if k.strip()}
    return {str(k).strip().lower() for k in raw if str(k).strip()}


def get_enabled_modules():
    disabled = get_disabled_module_keys()
    return [m for m in FEATURE_MODULES if m.core or m.key not in disabled]


def is_module_enabled(key):
    disabled = get_disabled_module_keys()
    for mod in FEATURE_MODULES:
        if mod.key == key:
            return mod.core or mod.key not in disabled
    return False


def get_enabled_modules_map():
    return {m.key: True for m in get_enabled_modules()}


def get_nav_sections():
    """Return enabled modules grouped by sidebar section in declaration order."""
    grouped = {}
    for mod in get_enabled_modules():
        grouped.setdefault(mod.section, []).append(mod)
    return [{'title': title, 'items': items} for title, items in grouped.items()]


def get_mobile_nav_split():
    """Split enabled modules into primary bottom-bar tabs and overflow sheet items."""
    enabled = get_enabled_modules()
    primary = [m for m in enabled if m.mobile_primary][:4]
    primary_keys = {m.key for m in primary}
    overflow = [m for m in enabled if m.key not in primary_keys]
    return primary, overflow


def get_enabled_urlpatterns():
    patterns = []
    for mod in get_enabled_modules():
        if mod.urlpatterns_factory:
            patterns.extend(mod.urlpatterns_factory())
    return patterns
