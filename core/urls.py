from django.conf import settings
from django.contrib import admin
from django.urls import path, re_path
from django.views.static import serve

from app import views
from app.modules import get_enabled_urlpatterns

urlpatterns = [
    # Core platform, PWA, and authentication routes
    path('admin/', admin.site.urls),
    path('health/', views.health_view, name='health'),
    path('manifest.webmanifest', views.pwa_manifest_view, name='pwa_manifest'),
    path('sw.js', views.pwa_service_worker_view, name='pwa_service_worker'),
    path('login/', views.login_view, name='login'),
    path('login/2fa/', views.login_2fa_view, name='login_2fa'),
    path('register/', views.register_view, name='register'),
    path('logout/', views.logout_view, name='logout'),
    # Pluggable feature module routes
    *get_enabled_urlpatterns(),
    # Static and user-uploaded media
    re_path(r'^static/(?P<path>.*)$', serve, {'document_root': settings.STATICFILES_DIRS[0]}),
    re_path(r'^media/(?P<path>.*)$', serve, {'document_root': settings.MEDIA_ROOT}),
]
