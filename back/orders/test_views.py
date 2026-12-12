"""HTTP security tests for the web layer (R2): access control, CSRF, methods, XSS."""
import re
import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import Client, TestCase, override_settings

from catalog.models import Product, Review
from catalog.test_services import image_bytes
from orders.models import Coupon, Order

MEDIA_ROOT = tempfile.mkdtemp(prefix="picanton-view-media-")
User = get_user_model()
TEST_CARD = "4242 4242 4242 4242"


def make_product(name="Mate", price="100.00", stock=5):
    product = Product(name=name, price=Decimal(price), stock=stock)
    product.image.save("p.png", ContentFile(image_bytes()), save=False)
    product.save()
    return product


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class WebSecurityTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.mate = make_product("Mate", "100.00", stock=5)
        self.yerba = make_product("Yerba", "50.00", stock=5)
        self.alice = User.objects.create_user("alice@example.com", "Sup3r-secret!", shipping_address="Calle 1")
        self.bob = User.objects.create_user("bob@example.com", "Sup3r-secret!", shipping_address="Calle 2")
        Coupon.objects.create(code="SAVE10", discount_percent=10)

    def buy(self, client, user, product, quantity=1):
        client.force_login(user)
        client.post("/cart/add/", {"product_id": product.pk, "quantity": quantity})
        client.post("/checkout/")
        return Order.objects.filter(user=user).latest("created_at")

    # F01
    def test_register_login_logout_flow_and_no_privilege_fields(self):
        response = self.client.post(
            "/accounts/register/",
            {"email": "New@Example.com", "password1": "Sup3r-secret!", "password2": "Sup3r-secret!",
             "is_staff": "on", "is_superuser": "on"},
        )
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(email="new@example.com")
        self.assertFalse(user.is_staff or user.is_superuser)
        self.assertEqual(self.client.get("/accounts/profile/").status_code, 200)
        self.assertEqual(self.client.get("/accounts/logout/").status_code, 405)
        self.client.post("/accounts/logout/")
        self.assertEqual(self.client.get("/accounts/profile/").status_code, 302)
        self.client.post("/accounts/login/", {"username": "NEW@example.com", "password": "Sup3r-secret!"})
        self.assertEqual(self.client.get("/accounts/profile/").status_code, 200)

    def test_login_rejects_open_redirect(self):
        response = self.client.post(
            "/accounts/login/?next=https://evil.example/",
            {"username": "alice@example.com", "password": "Sup3r-secret!", "next": "https://evil.example/"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("evil.example", response["Location"])

    def test_csrf_enforced_on_state_changes(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.alice)
        for url, data in (
            ("/cart/add/", {"product_id": self.mate.pk, "quantity": 1}),
            ("/checkout/", {}),
            (f"/products/{self.mate.pk}/review/", {"text": "hola"}),
            ("/accounts/profile/", {"shipping_address": "Hack"}),
        ):
            with self.subTest(url=url):
                self.assertEqual(client.post(url, data).status_code, 403)
        self.alice.refresh_from_db()
        self.assertEqual(self.alice.shipping_address, "Calle 1")
        self.assertEqual(Review.objects.count(), 0)

    def test_wrong_methods_rejected(self):
        self.client.force_login(self.alice)
        for url in ("/cart/add/", "/cart/update/", "/cart/remove/", "/cart/coupon/", f"/products/{self.mate.pk}/review/"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 405)

    # F02 / F03 / F09
    def test_catalog_search_detail_and_escaped_review(self):
        self.assertContains(self.client.get("/?q=mat"), "Mate")
        self.assertNotContains(self.client.get("/?q=mat"), "Yerba")
        detail = self.client.get(f"/products/{self.mate.pk}/")
        self.assertContains(detail, "100,00")
        self.assertContains(detail, self.mate.image.url)
        self.assertEqual(self.client.post(f"/products/{self.mate.pk}/review/", {"text": "x"}).status_code, 302)
        self.assertEqual(Review.objects.count(), 0)  # anonymous cannot review
        self.client.force_login(self.alice)
        self.client.post(f"/products/{self.mate.pk}/review/", {"text": "<script>alert(1)</script> rico"})
        other = Client()
        other.force_login(self.bob)
        page = other.get(f"/products/{self.mate.pk}/").content.decode()
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; rico", page)
        self.assertNotIn("<script>alert(1)</script>", page)

    # F04 / F05
    def test_cart_totals_are_computed_on_server(self):
        self.client.post("/cart/add/", {"product_id": self.mate.pk, "quantity": 2, "price": "0.01"})
        self.client.post("/cart/add/", {"product_id": self.yerba.pk, "quantity": 1})
        self.assertContains(self.client.get("/cart/"), "250,00")
        self.client.post("/cart/update/", {"product_id": self.mate.pk, "quantity": 3})
        self.client.post("/cart/remove/", {"product_id": self.yerba.pk})
        self.assertContains(self.client.get("/cart/"), "300,00")
        for bad in (0, 11, -1, "abc"):
            self.client.post("/cart/update/", {"product_id": self.mate.pk, "quantity": bad})
        self.assertEqual(self.client.session["cart"], {str(self.mate.pk): 3})

    def test_coupon_invalid_rejected_valid_applied(self):
        self.client.post("/cart/add/", {"product_id": self.mate.pk, "quantity": 1})
        self.client.post("/cart/coupon/", {"code": "FAKE"})
        self.assertNotIn("coupon_code", self.client.session)
        self.assertContains(self.client.get("/cart/"), "100,00")
        self.client.post("/cart/coupon/", {"code": "save10"})
        self.assertContains(self.client.get("/cart/"), "90,00")

    # F06 / F07 / F08
    def test_checkout_pay_and_order_isolation(self):
        alice_client, bob_client = Client(), Client()
        order = self.buy(alice_client, self.alice, self.mate, 2)
        self.assertEqual((order.total, order.shipping_address), (Decimal("200.00"), "Calle 1"))
        self.assertEqual(order.status, Order.Status.PENDING)
        self.assertEqual(alice_client.get(f"/orders/{order.pk}/pay/").status_code, 405)

        bob_client.force_login(self.bob)
        self.assertEqual(bob_client.get(f"/orders/{order.pk}/").status_code, 404)
        self.assertEqual(bob_client.post(f"/orders/{order.pk}/pay/", {"card_number": TEST_CARD}).status_code, 404)
        self.assertNotContains(bob_client.get("/orders/"), str(order.pk)[:8])

        alice_client.post(f"/orders/{order.pk}/pay/", {"card_number": "4000 0000 0000 0002"})
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING)
        alice_client.post(f"/orders/{order.pk}/pay/", {"card_number": TEST_CARD, "status": "paid", "total": "1"})
        order.refresh_from_db()
        self.assertEqual((order.status, order.total), (Order.Status.PAID, Decimal("200.00")))
        self.assertTrue(re.match(r"^SIM-", order.payment_reference))
        self.assertContains(alice_client.get("/orders/"), str(order.pk)[:8])

    def test_private_pages_require_login(self):
        for url in ("/accounts/profile/", "/checkout/", "/orders/"):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/accounts/login/", response["Location"])


LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "rate-tests"}}
TIGHT = {"register": (2, 60), "coupon": (2, 60), "review": (2, 60), "checkout": (2, 60)}


@override_settings(MEDIA_ROOT=MEDIA_ROOT, CACHES=LOCMEM, RATE_LIMITS=TIGHT)
class AbuseLimitTests(TestCase):
    """Throttling of actions that cost nothing to an attacker (CWE-770/307)."""

    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.addCleanup(cache.clear)
        self.product = make_product("Mate", "100.00", stock=50)
        self.user = User.objects.create_user("rate@example.com", "Sup3r-secret!", shipping_address="Calle")

    def test_registration_is_rate_limited(self):
        codes = []
        for i in range(3):
            self.client.logout()  # A bot signs up fresh accounts from the same IP.
            codes.append(
                self.client.post(
                    "/accounts/register/",
                    {"email": f"bot{i}@example.com", "password1": "Sup3r-secret!", "password2": "Sup3r-secret!"},
                ).status_code
            )
        self.assertEqual(codes, [302, 302, 429])
        self.assertEqual(User.objects.filter(email__startswith="bot").count(), 2)

    def test_coupon_guessing_is_rate_limited(self):
        codes = [self.client.post("/cart/coupon/", {"code": f"GUESS{i}"}).status_code for i in range(3)]
        self.assertEqual(codes, [302, 302, 429])

    def test_review_spam_is_rate_limited(self):
        self.client.force_login(self.user)
        codes = [
            self.client.post(f"/products/{self.product.pk}/review/", {"text": f"spam {i}"}).status_code
            for i in range(3)
        ]
        self.assertEqual(codes[-1], 429)
        self.assertEqual(Review.objects.count(), 2)

    def test_checkout_is_rate_limited(self):
        self.client.force_login(self.user)
        codes = []
        for _ in range(3):
            self.client.post("/cart/add/", {"product_id": self.product.pk, "quantity": 1})
            codes.append(self.client.post("/checkout/").status_code)
        self.assertEqual(codes[-1], 429)
        self.assertEqual(Order.objects.count(), 2)

    def test_reviewer_email_is_not_disclosed(self):
        Review.objects.create(product=self.product, user=self.user, text="Muy bueno")
        page = self.client.get(f"/products/{self.product.pk}/").content.decode()
        self.assertIn("Muy bueno", page)
        self.assertNotIn("rate@example.com", page)
        self.assertNotIn("example.com", page)

    def test_product_page_caps_rendered_reviews(self):
        Review.objects.bulk_create(
            [Review(product=self.product, user=self.user, text=f"review-{i:03d}") for i in range(60)]
        )
        page = self.client.get(f"/products/{self.product.pk}/").content.decode()
        self.assertEqual(page.count("review-0"), 50)


@override_settings(MEDIA_ROOT=MEDIA_ROOT, CACHES=LOCMEM)
class JudgeReportRegressionTests(TestCase):
    """Regressions for the 500 errors seen in the judges' attack logs."""

    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.addCleanup(cache.clear)
        self.product = make_product("Mate", "100.00", stock=5)

    def test_search_with_null_byte_does_not_crash(self):
        for query in ("%00", "a%00b", "%00%00mate", "mat%00e"):
            with self.subTest(query=query):
                response = self.client.get(f"/?q={query}")
                self.assertEqual(response.status_code, 200)
        self.assertContains(self.client.get("/?q=ma%00te"), "Mate")

    def test_concurrent_duplicate_registration_returns_form_error_not_500(self):
        """Two sign-ups with the same email pass form validation at once; the DB rejects one."""
        from unittest import mock

        from accounts.forms import RegisterForm

        User.objects.create_user("race@example.com", "Sup3r-secret!")
        # Both validation checks pass for both requests in a real race; only the DB insert fails.
        with mock.patch.object(RegisterForm, "clean_email", lambda form: form.cleaned_data["email"].lower()), \
                mock.patch.object(RegisterForm, "validate_unique", lambda form: None), \
                mock.patch.object(User, "validate_constraints", lambda *args, **kwargs: None), \
                mock.patch.object(User, "validate_unique", lambda *args, **kwargs: None):
            with self.assertNoLogs("django.request", level="ERROR"):
                response = self.client.post(
                    "/accounts/register/",
                    {"email": "race@example.com", "password1": "Sup3r-secret!", "password2": "Sup3r-secret!"},
                )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No se pudo crear la cuenta con ese email.")
        self.assertNotContains(response, "already exists")
        self.assertEqual(User.objects.filter(email="race@example.com").count(), 1)
        self.assertNotIn("_auth_user_id", self.client.session)
