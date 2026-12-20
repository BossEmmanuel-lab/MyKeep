from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from .models import Currency, Subscription, WishlistItem
from .services import bootstrap_user_defaults, compute_dashboard_metrics, is_safe_public_url


class MyKeepCoreTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(username='alex', email='alex@example.com', password='secret123')
        self.settings = bootstrap_user_defaults(self.user)
        self.client.login(username='alex', password='secret123')

    def test_currency_conversion_and_dashboard_metrics(self):
        usd = Currency.objects.get(user=self.user, code='USD')
        eur = Currency.objects.get(user=self.user, code='EUR')
        eur.rate = Decimal('0.800000')
        eur.save()

        Subscription.objects.create(
            user=self.user,
            name='Netflix',
            price=Decimal('15.99'),
            currency=usd,
            cycle=Subscription.CYCLE_MONTHLY,
            frequency=1,
            next_payment=date.today() + timedelta(days=3),
        )
        Subscription.objects.create(
            user=self.user,
            name='Hetzner Cloud',
            price=Decimal('8.00'),
            currency=eur,
            cycle=Subscription.CYCLE_MONTHLY,
            frequency=1,
            next_payment=date.today() + timedelta(days=5),
        )
        WishlistItem.objects.create(
            user=self.user,
            name='MacBook Pro 14"',
            price=Decimal('1999.00'),
            saved_amount=Decimal('500.00'),
            currency=usd,
            priority='high',
            image_url='https://example.com/macbook.png',
            product_url='https://www.apple.com/macbook-pro/',
        )

        metrics = compute_dashboard_metrics(self.user)
        # 15.99 USD + (8.00 EUR / 0.80 = 10.00 USD) = 25.99 USD
        self.assertEqual(metrics['monthly_total'], Decimal('25.99'))
        self.assertEqual(metrics['active_count'], 2)
        self.assertEqual(metrics['wishlist_total'], Decimal('1999.00'))

    def test_wishlist_image_url_and_file_upload(self):
        # Create via image link URL
        resp = self.client.post(reverse('wishlist_save'), {
            'name': 'MacBook Pro M4',
            'price': '2499.00',
            'saved_amount': '1000.00',
            'priority': 'high',
            'image_url': 'https://images.example.com/mbp.jpg',
            'product_url': 'https://apple.com/macbook-pro',
        })
        self.assertEqual(resp.status_code, 302)
        item = WishlistItem.objects.get(user=self.user, name='MacBook Pro M4')
        self.assertEqual(item.image_url, 'https://images.example.com/mbp.jpg')
        self.assertEqual(item.domain, 'apple.com')

        # Create via uploaded image file
        png_bytes = (
            b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01'
            b'\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0'
            b'\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82'
        )
        upload = SimpleUploadedFile('macbook.png', png_bytes, content_type='image/png')
        resp2 = self.client.post(reverse('wishlist_save'), {
            'name': 'Studio Display',
            'price': '1599.00',
            'priority': 'medium',
            'image_file': upload,
        })
        self.assertEqual(resp2.status_code, 302)
        item2 = WishlistItem.objects.get(user=self.user, name='Studio Display')
        self.assertTrue(item2.image_url.endswith('.png'))

    def test_subscription_renewal_records_payment_and_advances_date(self):
        sub = Subscription.objects.create(
            user=self.user,
            name='Spotify',
            price=Decimal('10.99'),
            currency=self.settings.main_currency,
            cycle=Subscription.CYCLE_MONTHLY,
            frequency=1,
            next_payment=date(2026, 10, 1),
            auto_renew=False,
        )
        resp = self.client.post(reverse('subscription_renew', args=[sub.id]))
        self.assertEqual(resp.status_code, 302)
        sub.refresh_from_db()
        self.assertGreater(sub.next_payment, date(2026, 10, 1))
        self.assertEqual(sub.payment_records.count(), 1)

    def test_ssrf_guard_blocks_loopback_and_private_ips(self):
        self.assertFalse(is_safe_public_url('http://127.0.0.1:8000/admin'))
        self.assertFalse(is_safe_public_url('http://169.254.169.254/latest/meta-data/'))

    def test_pages_render_and_api_summary_works(self):
        for route in ('dashboard', 'subscriptions', 'wishlist', 'calendar', 'stats', 'settings', 'export_ical'):
            response = self.client.get(reverse(route))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['X-Frame-Options'], 'DENY')
            self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
            self.assertIn("default-src 'self'", response['Content-Security-Policy'])

        api_resp = self.client.get(reverse('api_summary') + f'?api_key={self.settings.api_key}')
        self.assertEqual(api_resp.status_code, 200)
        self.assertIn('monthly_total', api_resp.json())

    def test_subscription_clone_and_bulk_actions(self):
        sub = Subscription.objects.create(
            user=self.user,
            name='GitHub Copilot',
            price=Decimal('10.00'),
            currency=self.settings.main_currency,
            cycle=Subscription.CYCLE_MONTHLY,
            frequency=1,
            next_payment=date.today(),
        )
        # Clone subscription
        clone_resp = self.client.post(reverse('subscription_clone', args=[sub.id]))
        self.assertEqual(clone_resp.status_code, 302)
        cloned = Subscription.objects.filter(user=self.user, name='GitHub Copilot (Copy)').first()
        self.assertIsNotNone(cloned)

        # Bulk pause both subscriptions
        bulk_resp = self.client.post(reverse('subscriptions_bulk_action'), {
            'bulk_action': 'pause',
            'selected_ids': [str(sub.id), str(cloned.id)],
        })
        self.assertEqual(bulk_resp.status_code, 302)
        sub.refresh_from_db()
        cloned.refresh_from_db()
        self.assertTrue(sub.inactive)
        self.assertTrue(cloned.inactive)

    def test_totp_2fa_enrollment_login_and_recovery_codes(self):
        from .totp import get_current_totp_code

        # Visit settings to initialize pending TOTP secret
        resp = self.client.get(reverse('settings'))
        self.assertEqual(resp.status_code, 200)
        pending_secret = self.client.session.get('pending_totp_secret')
        self.assertTrue(pending_secret)

        # Enable 2FA with valid TOTP code
        valid_code = get_current_totp_code(pending_secret)
        enable_resp = self.client.post(reverse('settings_totp_setup'), {
            'action': 'enable',
            'code': valid_code,
        })
        self.assertEqual(enable_resp.status_code, 302)
        self.settings.refresh_from_db()
        self.assertTrue(self.settings.totp_enabled)
        recovery_codes = self.client.session.get('fresh_recovery_codes')
        self.assertEqual(len(recovery_codes), 8)

        # Log out and verify password login redirects to /login/2fa/
        self.client.post(reverse('logout'))
        login_resp = self.client.post(reverse('login'), {
            'username': 'alex',
            'password': 'secret123',
        })
        self.assertRedirects(login_resp, reverse('login_2fa'))

        # Verify TOTP code logs user in
        totp_resp = self.client.post(reverse('login_2fa'), {
            'code': get_current_totp_code(self.settings.totp_secret),
        })
        self.assertRedirects(totp_resp, reverse('dashboard'))

        # Log out again and sign in using a single-use recovery code
        self.client.post(reverse('logout'))
        self.client.post(reverse('login'), {'username': 'alex', 'password': 'secret123'})
        first_recovery = recovery_codes[0]
        rec_resp = self.client.post(reverse('login_2fa'), {'code': first_recovery})
        self.assertRedirects(rec_resp, reverse('dashboard'))

        # Verify the consumed recovery code cannot be reused
        self.client.post(reverse('logout'))
        self.client.post(reverse('login'), {'username': 'alex', 'password': 'secret123'})
        reuse_resp = self.client.post(reverse('login_2fa'), {'code': first_recovery})
        self.assertEqual(reuse_resp.status_code, 200)

    def test_input_sanitization_and_rate_limiting(self):
        from .ratelimit import check_rate_limit, reset_rate_limit
        from .validators import sanitize_text, sanitize_url
        from django.core.exceptions import ValidationError

        # HTML tags and control characters are stripped
        cleaned = sanitize_text('<script>alert(1)</script>Netflix\x00', max_length=50)
        self.assertEqual(cleaned, 'alert(1)Netflix')

        # Unsafe URLs (javascript:, data:) are rejected
        with self.assertRaises(ValidationError):
            sanitize_url('javascript:alert(1)')

        # Rate limiter blocks after threshold
        reset_rate_limit('test_scope', '127.0.0.1')
        for _ in range(3):
            ok, _ = check_rate_limit('test_scope', '127.0.0.1', limit=3, window_seconds=60)
            self.assertTrue(ok)
        blocked, _ = check_rate_limit('test_scope', '127.0.0.1', limit=3, window_seconds=60)
        self.assertFalse(blocked)

    def test_health_endpoint(self):
        resp = self.client.get(reverse('health'))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['app'], 'MyKeep')
        self.assertIn('version', data)
        self.assertIn('X-RateLimit-Limit', resp)
        self.assertIn('X-RateLimit-Remaining', resp)
        self.assertIn('X-Request-ID', resp)

    def test_default_theme_is_dark(self):
        self.assertEqual(self.settings.theme, 'dark')
        resp = self.client.get(reverse('dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'class="dark"')

    def test_first_run_redirects_to_signup_and_clean_auth_form(self):
        User.objects.all().delete()
        anon = Client()

        root_resp = anon.get('/')
        self.assertRedirects(root_resp, reverse('register'))

        login_resp = anon.get(reverse('login'))
        self.assertRedirects(login_resp, reverse('register'))

        reg_page = anon.get(reverse('register'))
        self.assertEqual(reg_page.status_code, 200)
        self.assertContains(reg_page, 'class="dark"')
        self.assertContains(reg_page, 'data-password-toggle')
        self.assertContains(reg_page, 'name="confirm_password"')
        self.assertNotContains(reg_page, 'name="email"')
        self.assertNotContains(reg_page, 'name="main_currency"')

        # Mismatched confirm password is rejected
        mismatch_resp = anon.post(reverse('register'), {
            'username': 'firstadmin',
            'password': 'StrongPassword!2026',
            'confirm_password': 'DifferentPassword!2026',
        })
        self.assertEqual(mismatch_resp.status_code, 200)
        self.assertContains(mismatch_resp, 'Passwords do not match.')
        self.assertFalse(User.objects.filter(username='firstadmin').exists())

        # Register first user without email or currency
        post_resp = anon.post(reverse('register'), {
            'username': 'firstadmin',
            'password': 'StrongPassword!2026',
            'confirm_password': 'StrongPassword!2026',
        })
        self.assertRedirects(post_resp, reverse('dashboard'))
        created = User.objects.get(username='firstadmin')
        self.assertEqual(created.email, '')
        self.assertTrue(created.is_superuser)
        self.assertEqual(created.settings.theme, 'dark')
        self.assertEqual(created.settings.main_currency.code, 'USD')

    def test_logout_requires_post(self):
        get_resp = self.client.get(reverse('logout'))
        self.assertEqual(get_resp.status_code, 405)
        post_resp = self.client.post(reverse('logout'))
        self.assertEqual(post_resp.status_code, 302)

    def test_endpoint_rate_limiting_and_headers(self):
        from django.core.cache import cache
        from unittest.mock import patch

        cache.clear()
        with patch.dict('os.environ', {'RATELIMIT_API_LIMIT': '2'}):
            r1 = self.client.get(reverse('api_summary'))
            r2 = self.client.get(reverse('api_summary'))
            r3 = self.client.get(reverse('api_summary'))
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r3.status_code, 429)
            self.assertIn('Retry-After', r3)
            self.assertEqual(r3['X-RateLimit-Remaining'], '0')
        cache.clear()

    def test_csv_and_ical_sanitization_and_ssrf_host(self):
        from .validators import is_safe_public_host, sanitize_csv_cell, sanitize_ical_text

        self.assertEqual(sanitize_csv_cell('=CMD()'), "'=CMD()")
        self.assertEqual(sanitize_csv_cell('+1+1'), "'+1+1")
        self.assertEqual(sanitize_csv_cell('Netflix'), 'Netflix')

        ical_clean = sanitize_ical_text('Netflix;\nINJECTED:VALUE')
        self.assertNotIn('\n', ical_clean)
        self.assertIn('\\;', ical_clean)

        self.assertFalse(is_safe_public_host('127.0.0.1', 587))
        self.assertFalse(is_safe_public_host('localhost', 587))

    def test_static_assets_and_security_headers(self):
        for asset in (
            '/static/css/fonts.css',
            '/static/css/tailwind.min.css',
            '/static/css/app.css',
            '/static/js/vendor/gsap.min.js',
            '/static/js/vendor/lenis.min.js',
            '/static/js/app.js',
            '/static/js/sw.js',
            '/static/img/logo.svg',
            '/static/img/favicon-32x32.png',
            '/static/img/apple-touch-icon.png',
            '/static/img/icon-192.png',
            '/static/img/icon-512.png',
        ):
            resp = self.client.get(asset)
            self.assertEqual(resp.status_code, 200, f'Missing static asset: {asset}')

        manifest_resp = self.client.get(reverse('pwa_manifest'))
        self.assertEqual(manifest_resp.status_code, 200)
        self.assertIn('application/manifest+json', manifest_resp['Content-Type'])
        manifest = manifest_resp.json()
        self.assertEqual(manifest['display'], 'standalone')
        self.assertEqual(manifest['start_url'], '/')
        icon_sizes = {icon['sizes'] for icon in manifest['icons']}
        self.assertTrue({'192x192', '512x512'}.issubset(icon_sizes))

        sw_resp = self.client.get(reverse('pwa_service_worker'))
        self.assertEqual(sw_resp.status_code, 200)
        self.assertIn('javascript', sw_resp['Content-Type'])
        self.assertEqual(sw_resp['Service-Worker-Allowed'], '/')

        dash_resp = self.client.get(reverse('dashboard'))
        self.assertContains(dash_resp, 'img/logo.svg')
        self.assertContains(dash_resp, 'rel="icon"')
        self.assertEqual(dash_resp['Cross-Origin-Opener-Policy'], 'same-origin')
        self.assertEqual(dash_resp['Cross-Origin-Resource-Policy'], 'same-origin')
        self.assertIn("default-src 'self'", dash_resp['Content-Security-Policy'])

    def test_calendar_projects_future_recurring_months(self):
        usd = Currency.objects.get(user=self.user, code='USD')
        Subscription.objects.create(
            user=self.user,
            name='Monthly Cloud',
            price=Decimal('12.00'),
            currency=usd,
            cycle=Subscription.CYCLE_MONTHLY,
            frequency=1,
            next_payment=date(2026, 1, 15),
        )
        # Browsing 2 months ahead should still project the monthly renewal
        resp = self.client.get(reverse('calendar') + '?year=2026&month=3')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Monthly Cloud')

    def test_feature_module_registry_and_pluggable_notifications(self):
        from django.test import override_settings
        from .modules import get_enabled_modules_map, is_module_enabled
        from .services.notifications import dispatch_notification, register_channel, unregister_channel

        with override_settings(DISABLED_MODULES={'wishlist', 'dashboard'}):
            # Core modules stay enabled; optional modules disable cleanly
            self.assertTrue(is_module_enabled('dashboard'))
            self.assertFalse(is_module_enabled('wishlist'))
            self.assertNotIn('wishlist', get_enabled_modules_map())

            dash = self.client.get(reverse('dashboard'))
            self.assertEqual(dash.status_code, 200)
            self.assertNotContains(dash, 'Wishlist Target')

        # Registering and unregistering a custom notification channel
        called = []

        @register_channel('custom_test_sink')
        def _sink(user, cfg, title, message):
            called.append((user.username, title, message))
            return True

        try:
            sent = dispatch_notification(self.user, 'Ping', 'Hello modular world')
            self.assertIn('custom_test_sink', sent)
            self.assertEqual(called, [('alex', 'Ping', 'Hello modular world')])
        finally:
            unregister_channel('custom_test_sink')

    def test_update_semver_check_and_one_click_tunnel(self):
        import json
        from unittest.mock import MagicMock, patch
        from django.core.cache import cache
        from django.test import override_settings
        from .services.updates import is_newer_version

        self.assertTrue(is_newer_version('1.0.0', 'v1.0.1'))
        self.assertTrue(is_newer_version('v1.0.0-rc.1', 'v1.0.0'))
        self.assertFalse(is_newer_version('v1.2.0', 'v1.2.0'))
        self.assertFalse(is_newer_version('v1.2.0', 'v1.2.0-rc.1'))

        health = self.client.get(reverse('health'))
        self.assertEqual(health.status_code, 200)
        self.assertIn('version', health.json())

        cache.clear()
        mock_release = MagicMock()
        mock_release.__enter__.return_value.read.return_value = json.dumps({
            'tag_name': 'v2.0.0',
            'name': 'MyKeep v2.0.0',
            'html_url': 'https://github.com/BossEmmanuel-lab/MyKeep/releases/tag/v2.0.0',
            'published_at': '2026-12-19T00:00:00Z',
        }).encode('utf-8')

        with override_settings(APP_VERSION='1.0.0', UPDATE_CHECK_ENABLED=True):
            with patch('urllib.request.urlopen', return_value=mock_release):
                resp = self.client.post(
                    reverse('settings_check_update'),
                    HTTP_X_REQUESTED_WITH='XMLHttpRequest',
                )
                self.assertEqual(resp.status_code, 200)
                data = resp.json()
                self.assertTrue(data['update_available'])
                self.assertEqual(data['latest_version'], 'v2.0.0')

        # Without webhook configured, apply returns 400
        with override_settings(UPDATE_WEBHOOK_URL=''):
            resp = self.client.post(
                reverse('settings_apply_update'),
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
            self.assertEqual(resp.status_code, 400)
            self.assertFalse(resp.json()['ok'])

        # With webhook configured, apply POSTs to tunnel with Bearer token
        mock_webhook = MagicMock()
        mock_webhook.__enter__.return_value.status = 200
        with override_settings(
            UPDATE_WEBHOOK_URL='http://watchtower:8080/v1/update',
            UPDATE_WEBHOOK_TOKEN='secret-token',
        ):
            with patch('urllib.request.urlopen', return_value=mock_webhook) as mocked_open:
                resp = self.client.post(
                    reverse('settings_apply_update'),
                    HTTP_X_REQUESTED_WITH='XMLHttpRequest',
                )
                self.assertEqual(resp.status_code, 200)
                self.assertTrue(resp.json()['ok'])
                req_obj = mocked_open.call_args[0][0]
                self.assertEqual(req_obj.full_url, 'http://watchtower:8080/v1/update')
                self.assertEqual(req_obj.headers.get('Authorization'), 'Bearer secret-token')
        cache.clear()
