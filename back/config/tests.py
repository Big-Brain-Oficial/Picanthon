import re
import tempfile
from pathlib import Path

from django.conf import settings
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
        self.assertIn("form-action 'self'", csp)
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

    @override_settings(LOGIN_RATE_LIMIT_ACCOUNT_GLOBAL=3, LOGIN_RATE_LIMIT_IP=100)
    def test_account_limit_holds_across_many_ips(self):
        codes = [self.post(ip=f"10.0.0.{i}", username="victim@x.com").status_code for i in range(4)]
        self.assertEqual(codes, [200, 200, 200, 429])
        self.assertEqual(self.post(ip="10.0.1.1", username="other@x.com").status_code, 200)

    def test_get_is_not_limited(self):
        for _ in range(10):
            self.assertEqual(self.view(RequestFactory().get("/")).status_code, 200)

    def test_proxy_header_is_ignored_without_proxy(self):
        request = RequestFactory().get("/", HTTP_X_REAL_IP="9.9.9.9")
        self.assertEqual(client_ip(request), "9.9.9.9")
        with override_settings(BEHIND_PROXY=False):
            self.assertEqual(client_ip(request), "127.0.0.1")

    @override_settings(LOGIN_RATE_LIMIT_IP=0)
    def test_admin_login_is_limited(self):
        with self.assertLogs("config.security", "WARNING") as logs:
            response = self.client.post("/admin/login/", {"username": "a@x.com"})
        self.assertEqual(response.status_code, 429)
        self.assertNotIn("a@x.com", "".join(logs.output))


class ForbiddenPatternTests(SimpleTestCase):
    """Frena en CI los atajos que abren inyección SQL, XSS, CSRF o ejecución de código."""

    PYTHON = {
        "SQL crudo: usar el ORM": r"\.raw\(|\.extra\(|\bRawSQL\b|\bcursor\(",
        "HTML sin escapar": r"\bmark_safe\b|\bSafeString\b",
        "CSRF desactivado": r"\bcsrf_exempt\b",
        "ejecución de código": r"\beval\(|\bexec\(|\bos\.system\b|\bsubprocess\b|\bpickle\b",
        "TLS sin verificar": r"verify\s*=\s*False",
        "campos sin lista explícita": r"fields\s*=\s*[\"']__all__[\"']",
    }
    HTML = {
        "HTML sin escapar": r"\|\s*safe\b|autoescape\s+off",
        "script inline": r"<script(?![^>]*\bsrc=)",
        "evento o estilo inline": r"<[^>]+\s(on[a-z]+|style)\s*=",
    }

    def scan(self, root, glob, patterns):
        found = []
        for path in sorted(root.rglob(glob)):
            if path.name.startswith("test"):
                continue
            for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
                for reason, pattern in patterns.items():
                    if re.search(pattern, line, re.IGNORECASE):
                        found.append(f"{path.relative_to(root)}:{number} {reason}")
        return found

    def test_python(self):
        for app in ("accounts", "catalog", "orders", "config"):
            root = settings.BASE_DIR / app
            self.assertEqual(self.scan(root, "*.py", self.PYTHON), [], app)

    def test_templates(self):
        root = settings.FRONT_DIR / "templates"
        self.assertEqual(self.scan(root, "*.html", self.HTML), [])

    def test_scanner_detects_violations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("Product.objects.raw(q)\n", "utf-8")
            (root / "a.html").write_text(
                "{{ review.text|safe }}\n<script>x()</script>\n"
                '<a onclick="x()">\n<script src="/static/a.js"></script>\n',
                "utf-8",
            )
            self.assertEqual(len(self.scan(root, "*.py", self.PYTHON)), 1)
            self.assertEqual(len(self.scan(root, "*.html", self.HTML)), 3)
