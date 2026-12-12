"""HTTP security tests for the web layer (R2): access control, CSRF, methods, XSS."""
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.cache import cache
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, override_settings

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
        self.assertEqual(codes, [302, 302, 429])
        self.assertEqual(Review.objects.get().text, "spam 0")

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
        authors = User.objects.bulk_create([User(email=f"review{i}@example.com") for i in range(60)])
        Review.objects.bulk_create(
            [Review(product=self.product, user=author, text=f"review-{i:03d}") for i, author in enumerate(authors)]
        )
        page = self.client.get(f"/products/{self.product.pk}/").content.decode()
        self.assertEqual(page.count("review-0"), 50)


@override_settings(MEDIA_ROOT=MEDIA_ROOT, CACHES=LOCMEM)
class JudgeReportRegressionTests(TestCase):
    """Regressions for the 500 errors seen in the judges' attack logs."""

    def setUp(self):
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


@override_settings(MEDIA_ROOT=MEDIA_ROOT, CACHES=LOCMEM, BEHIND_PROXY=False)
class ReservationAndReviewTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.product = make_product(stock=50)
        self.alice = User.objects.create_user("first@example.com", "Sup3r-secret!", shipping_address="Calle 1")
        self.bob = User.objects.create_user("second@example.com", "Sup3r-secret!", shipping_address="Calle 2")
        self.first = Client(REMOTE_ADDR="192.0.2.10")
        self.second = Client(REMOTE_ADDR="192.0.2.10")
        self.first.force_login(self.alice)
        self.second.force_login(self.bob)

    def add(self, client, quantity):
        response = client.post("/cart/add/", {"product_id": self.product.pk, "quantity": quantity})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(client.session["cart"], {str(self.product.pk): quantity})

    @mock.patch("orders.services.time")
    def test_shared_limit_preserves_stock_cart_coupon_and_isolates_connections(self, clock):
        # Keep all requests in one quota window even at the boundary.
        clock.time.return_value = 1800000000
        Coupon.objects.create(code="SAVE10", discount_percent=10)
        for count, client in enumerate((self.first, self.first, self.second), start=1):
            self.add(client, 10)
            self.assertEqual(client.post("/checkout/").status_code, 302)
            self.assertEqual(Order.objects.count(), count)
            self.product.refresh_from_db()
            self.assertEqual(self.product.stock, 50 - 10 * count)

        self.add(self.second, 1)
        self.second.post("/cart/coupon/", {"code": "SAVE10"})
        response = self.second.post("/checkout/", follow=True)
        self.assertContains(response, "Hay demasiadas reservas sin pagar desde tu conexión. Pagá o esperá a que venzan.")
        self.assertEqual(self.second.session["cart"], {str(self.product.pk): 1})
        self.assertEqual(self.second.session["coupon_code"], "SAVE10")
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 20)
        self.assertEqual(Order.objects.count(), 3)

        self.assertEqual(self.second.post("/checkout/", REMOTE_ADDR="192.0.2.11").status_code, 302)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 19)
        self.assertEqual(Order.objects.filter(user=self.bob).count(), 2)
        self.assertNotIn("coupon_code", self.second.session)

    def test_duplicate_does_not_replace_original_or_block_other_pairs(self):
        url = f"/products/{self.product.pk}/review/"
        self.assertEqual(self.first.post(url, {"text": " Original "}).status_code, 302)
        response = self.first.post(url, {"text": "Segundo intento"}, follow=True)
        self.assertContains(response, "Ya publicaste una reseña de este producto.")
        self.assertContains(response, "Original", count=1)
        self.assertNotContains(response, "Segundo intento")
        self.assertEqual(Review.objects.get().text, "Original")
        other = make_product("Otro")
        self.second.post(url, {"text": "Otro autor"})
        self.first.post(f"/products/{other.pk}/review/", {"text": "Otro producto"})
        self.assertEqual(Review.objects.filter(product=self.product).count(), 2)
        self.assertEqual(Review.objects.get(product=other).user, self.alice)

    def test_permanent_quota_survives_cache_clear_and_review_deletion(self):
        url = f"/products/{self.product.pk}/review/"
        for index in range(5):
            author = User.objects.create_user(f"quota{index}@example.com")
            self.first.force_login(author)
            self.first.post(url, {"text": f"Comentario {index}"})
        self.assertEqual(Review.objects.count(), 5)
        # The existing short-term limiter is independent of the permanent quota.
        self.assertEqual(self.second.post(url, {"text": "Sexta"}).status_code, 429)
        cache.clear()
        Review.objects.get(text="Comentario 0").delete()
        response = self.second.post(url, {"text": "Sexta"}, follow=True)
        self.assertContains(response, "límite de 5 reseñas para este producto")
        self.assertEqual(Review.objects.count(), 4)
        other = make_product("Otro")
        self.second.post(f"/products/{other.pk}/review/", {"text": "Otro producto"})
        self.assertTrue(Review.objects.filter(product=other, user=self.bob).exists())
        self.second.post(url, {"text": "Otra IP"}, REMOTE_ADDR="192.0.2.11")
        self.assertTrue(Review.objects.filter(product=self.product, user=self.bob).exists())

    def test_invalid_reviews_leave_no_rows(self):
        for text in ("   ", "a" * 2001):
            response = self.first.post(f"/products/{self.product.pk}/review/", {"text": text}, follow=True)
            self.assertContains(response, "La reseña no puede estar vacía ni superar el máximo de caracteres.")
        self.assertFalse(Review.objects.exists())


@override_settings(CACHES=LOCMEM, MEDIA_ROOT=MEDIA_ROOT)
class WebConcurrencyTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    @override_settings(BEHIND_PROXY=False)
    def test_only_one_account_can_claim_last_network_slot(self):
        product = make_product()
        url = f"/products/{product.pk}/review/"
        clients = [Client(REMOTE_ADDR="192.0.2.20") for _ in range(6)]
        for index, client in enumerate(clients):
            client.force_login(User.objects.create_user(f"slot{index}@example.com"))
        for client in clients[:4]:
            client.post(url, {"text": "Reseña inicial"})
        self.assertEqual(Review.objects.count(), 4)
        cache.clear()
        barrier = Barrier(2, timeout=30)

        def publish(client):
            try:
                barrier.wait()
                return client.post(url, {"text": "Última plaza"}).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(publish, clients[4:])), [302, 302])
        self.assertEqual(Review.objects.filter(text="Última plaza").count(), 1)
        self.assertEqual(Review.objects.count(), 5)

    def test_two_sessions_of_one_reviewer_publish_only_once(self):
        product = make_product()
        author = User.objects.create_user("reviewer@example.com", "Sup3r-secret!")
        clients = [Client(), Client()]
        for client in clients:
            client.force_login(author)
        barrier = Barrier(2, timeout=30)

        def publish(pair):
            index, client = pair
            try:
                barrier.wait()
                return client.post(f"/products/{product.pk}/review/", {"text": f"Opinion {index}"}).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(publish, enumerate(clients))), [302, 302])
        review = Review.objects.get(product=product, user=author)
        self.assertIn(review.text, ("Opinion 0", "Opinion 1"))

    def test_one_registration_wins_and_only_that_session_is_authenticated(self):
        barrier = Barrier(8, timeout=30)
        email = "concurrent@example.com"

        def register(_):
            try:
                client = Client()
                barrier.wait()
                response = client.post(
                    "/accounts/register/",
                    {"email": email, "password1": "Sup3r-secret!", "password2": "Sup3r-secret!"},
                )
                return response.status_code, client.session.get("_auth_user_id")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(register, range(8)))
        winner = User.objects.get(email=email)
        # One winner, never a 500. Losers get the form error (200) or, when the
        # per-process password-hashing cap is full, an immediate 429.
        self.assertEqual(results.count((302, str(winner.pk))), 1)
        losers = [result for result in results if result != (302, str(winner.pk))]
        self.assertEqual(len(losers), 7)
        self.assertTrue(all(result in ((200, None), (429, None)) for result in losers), results)
