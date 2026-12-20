from django.conf import settings
from django.http import HttpResponse, JsonResponse

from ..models import Category, Currency, HouseholdMember, PaymentMethod
from ..modules import get_enabled_modules, get_enabled_modules_map, get_mobile_nav_split, get_nav_sections
from ..services import bootstrap_user_defaults, check_for_updates, get_current_version
from ..validators import parse_date_safe


def parse_date(val, fallback=None):
    return parse_date_safe(val, fallback=fallback)


def base_context(request, active_nav='dashboard'):
    user_settings = bootstrap_user_defaults(request.user)
    mobile_primary, mobile_overflow = get_mobile_nav_split()
    return {
        'active_nav': active_nav,
        'user_settings': user_settings,
        'main_currency': user_settings.main_currency,
        'currencies': Currency.objects.filter(user=request.user),
        'categories': Category.objects.filter(user=request.user),
        'household_members': HouseholdMember.objects.filter(user=request.user),
        'payment_methods': PaymentMethod.objects.filter(user=request.user, enabled=True),
        'update_status': check_for_updates(force=False),
        'nav_sections': get_nav_sections(),
        'nav_items': get_enabled_modules(),
        'mobile_nav_primary': mobile_primary,
        'mobile_nav_overflow': mobile_overflow,
        'mobile_more_active': any(m.key == active_nav for m in mobile_overflow),
        'enabled_modules': get_enabled_modules_map(),
    }


def health_view(request):
    return JsonResponse({
        'status': 'ok',
        'app': 'MyKeep',
        'version': get_current_version(),
    })


def pwa_manifest_view(request):
    manifest = {
        'id': '/',
        'name': 'MyKeep',
        'short_name': 'MyKeep',
        'description': 'Self-hosted personal subscription & wishlist tracker',
        'start_url': '/',
        'scope': '/',
        'display': 'standalone',
        'background_color': '#09090B',
        'theme_color': '#09090B',
        'orientation': 'any',
        'categories': ['finance', 'productivity', 'utilities'],
        'icons': [
            {'src': '/static/img/icon-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/static/img/icon-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'maskable'},
            {'src': '/static/img/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/static/img/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
    }
    response = JsonResponse(manifest, content_type='application/manifest+json')
    response['Cache-Control'] = 'public, max-age=3600'
    return response


def pwa_service_worker_view(request):
    sw_path = settings.BASE_DIR / 'static' / 'js' / 'sw.js'
    response = HttpResponse(sw_path.read_text(encoding='utf-8'), content_type='application/javascript; charset=utf-8')
    response['Cache-Control'] = 'no-cache'
    response['Service-Worker-Allowed'] = '/'
    return response
