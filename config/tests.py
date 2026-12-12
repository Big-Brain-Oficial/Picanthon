import tempfile
from pathlib import Path

from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from config.security import client_ip, login_rate_limit

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


class HealthzTests(SimpleTestCase):
    @override_settings(APP_VERSION="abc123")
    def test_reports_version(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.json(), {"status": "ok", "version": "abc123"})

    @override_settings(SECURE_SSL_REDIRECT=True)
    def test_only_healthz_skips_https_redirect(self):
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        self.assertEqual(self.client.get("/otra").status_code, 301)

    def test_rejects_post(self):
        self.assertEqual(self.client.post("/healthz").status_code, 405)


class HeaderTests(SimpleTestCase):
    def test_security_headers(self):
        response = self.client.get("/healthz")
        csp = response["Content-Security-Policy"]
        self.assertIn("default-src 'self'", csp)
        self.assertIn("form-action 'self' https://", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")


class MediaTests(SimpleTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "media"
        (root / "products").mkdir(parents=True)
        (root / "products" / "a.png").write_bytes(b"png")
        (Path(tmp.name) / "secreto.txt").write_text("contenido-privado")
        override = override_settings(MEDIA_ROOT=root)
        override.enable()
        self.addCleanup(override.disable)

    def test_serves_uploaded_file(self):
        response = self.client.get("/media/products/a.png")
        self.assertEqual(b"".join(response.streaming_content), b"png")
        self.assertEqual(response["Content-Type"], "image/png")

    def test_blocks_directory_listing(self):
        self.assertEqual(self.client.get("/media/products/").status_code, 404)

    def test_blocks_traversal(self):
        # Django responde 400 (ruta sospechosa) o 404 según cómo llegue la ruta.
        for path in ("../secreto.txt", "%2e%2e/secreto.txt"):
            with self.subTest(path=path):
                response = self.client.get(f"/media/{path}")
                self.assertIn(response.status_code, (400, 404))
                self.assertNotContains(
                    response, "contenido-privado", status_code=response.status_code
                )


@override_settings(
    CACHES=LOCMEM,
    BEHIND_PROXY=True,
    LOGIN_RATE_LIMIT_ACCOUNT=2,
    LOGIN_RATE_LIMIT_IP=4,
)
class LoginRateLimitTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.view = login_rate_limit(lambda request: HttpResponse("ok"))

    def post(self, ip="1.1.1.1", **data):
        request = RequestFactory().post("/", data, HTTP_X_REAL_IP=ip)
        return self.view(request)

    def test_limits_account_ignoring_case(self):
        self.assertEqual(self.post(username="a@x.com").status_code, 200)
        self.assertEqual(self.post(username=" A@X.com ").status_code, 200)
        response = self.post(username="a@x.com")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "60")
        self.assertEqual(self.post(username="b@x.com").status_code, 200)

    def test_decoy_field_does_not_bypass_account_limit(self):
        codes = [
            self.post(email="a@x.com", username=f"falso{i}").status_code
            for i in range(3)
        ]
        self.assertEqual(codes, [200, 200, 429])

    def test_limits_ip_across_accounts(self):
        codes = [self.post(username=f"u{i}").status_code for i in range(5)]
        self.assertEqual(codes, [200, 200, 200, 200, 429])
        self.assertEqual(self.post(ip="2.2.2.2", username="u9").status_code, 200)

    def test_get_is_not_limited(self):
        for _ in range(10):
            self.assertEqual(self.view(RequestFactory().get("/")).status_code, 200)

    def test_proxy_header_is_ignored_without_proxy(self):
        request = RequestFactory().get("/", HTTP_X_REAL_IP="9.9.9.9")
        self.assertEqual(client_ip(request), "9.9.9.9")
        with override_settings(BEHIND_PROXY=False):
            self.assertEqual(client_ip(request), "127.0.0.1")
