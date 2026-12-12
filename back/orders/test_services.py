import shutil
import tempfile
import threading
import io
import uuid
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.utils import timezone

from catalog.models import Product
from catalog.test_services import image_bytes
from orders.models import ORDER_RESERVATION_MINUTES, Coupon, Order, OrderItem
from orders.services import (
    MAX_PENDING_ORDERS_PER_USER,
    MAX_PENDING_UNITS_PER_CLIENT,
    MAX_PENDING_UNITS_PER_USER,
    cancel_pending_orders,
    confirm_payment,
    create_order_from_cart,
    quote_cart,
    release_expired_orders,
)

MEDIA_ROOT = tempfile.mkdtemp(prefix="picanton-test-media-")
User = get_user_model()
TEST_CARD = "4242 4242 4242 4242"


def make_product(name="Mate", price="100.00", stock=5):
    product = Product(name=name, price=Decimal(price), stock=stock)
    product.image.save("p.png", ContentFile(image_bytes()), save=False)
    product.save()
    return product


def make_buyer(email="buyer@example.com", address="Calle Falsa 123, CABA"):
    return User.objects.create_user(email=email, password="x", shipping_address=address)


def snapshot():
    """Persisted state that a rejected operation must leave untouched."""
    return (
        list(Product.objects.order_by("pk").values_list("pk", "stock", "price")),
        Order.objects.count(),
        OrderItem.objects.count(),
    )


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class QuoteCartTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.mate = make_product("Mate", "100.00")
        self.yerba = make_product("Yerba", "33.33")
        Coupon.objects.create(code="SAVE10", discount_percent=10)
        Coupon.objects.create(code="OFF", discount_percent=50, active=False)

    def test_totals_come_from_persisted_prices(self):
        quote = quote_cart({str(self.mate.pk): 2, str(self.yerba.pk): 3})
        self.assertEqual(quote["subtotal"], Decimal("299.99"))
        self.assertEqual(quote["discount"], Decimal("0.00"))
        self.assertEqual(quote["total"], Decimal("299.99"))
        self.assertEqual([i["line_total"] for i in quote["items"]], [Decimal("200.00"), Decimal("99.99")])

    def test_empty_cart_quotes_zero(self):
        self.assertEqual(quote_cart({})["total"], Decimal("0"))

    def test_valid_coupon_case_insensitive_and_rounded_half_up(self):
        quote = quote_cart({str(self.yerba.pk): 1}, coupon_code=" save10 ")
        # 33.33 * 10% = 3.333 -> 3.33
        self.assertEqual((quote["discount"], quote["total"]), (Decimal("3.33"), Decimal("30.00")))
        quote = quote_cart({str(self.mate.pk): 1, str(self.yerba.pk): 1}, coupon_code="SAVE10")
        # 133.33 * 10% = 13.333 -> 13.33
        self.assertEqual(quote["discount"], Decimal("13.33"))

    def test_half_cent_rounds_up(self):
        product = make_product("Cheap", "0.05")
        quote = quote_cart({str(product.pk): 1}, coupon_code="SAVE10")
        self.assertEqual(quote["discount"], Decimal("0.01"))  # 0.005 -> 0.01

    def test_invalid_or_inactive_coupon_rejected(self):
        for code in ("NOPE", "OFF", "x" * 33, 123, "' OR 1=1 --"):
            with self.subTest(code=code), self.assertRaises(ValidationError) as ctx:
                quote_cart({str(self.mate.pk): 1}, coupon_code=code)
            self.assertEqual(ctx.exception.code, "invalid_coupon")

    def test_tampered_carts_rejected(self):
        pk = str(self.mate.pk)
        bad_carts = [
            {pk: 0}, {pk: -1}, {pk: 11}, {pk: 10**9}, {pk: "2"}, {pk: 1.5}, {pk: True}, {pk: None},
            {"abc": 1}, {"-1": 1}, {"0": 1}, {"07": 1}, {" 7": 1}, {"1e3": 1}, {"999999": 1},
            ["not", "a", "dict"], {str(i): 1 for i in range(1, 60)}, {"9" * 5000: 1}, {"9" * 20: 1},
        ]
        for cart in bad_carts:
            with self.subTest(cart=str(cart)[:40]), self.assertRaises(ValidationError):
                quote_cart(cart)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class CreateOrderTests(TestCase):
    def setUp(self):
        self.mate = make_product("Mate", "100.00", stock=5)
        self.yerba = make_product("Yerba", "50.00", stock=2)
        self.buyer = make_buyer()
        Coupon.objects.create(code="SAVE10", discount_percent=10)

    def test_creates_pending_order_with_snapshots_and_reserves_stock(self):
        order = create_order_from_cart(
            self.buyer, {str(self.mate.pk): 2, str(self.yerba.pk): 1}, coupon_code="save10"
        )
        self.assertEqual(order.status, Order.Status.PENDING)
        self.assertIsNone(order.payment_reference)
        self.assertEqual(order.user, self.buyer)
        self.assertEqual(order.shipping_address, "Calle Falsa 123, CABA")
        self.assertEqual(
            (order.subtotal, order.discount, order.total, order.coupon_code),
            (Decimal("250.00"), Decimal("25.00"), Decimal("225.00"), "SAVE10"),
        )
        items = list(order.items.values_list("product_name", "quantity", "unit_price"))
        self.assertEqual(items, [("Mate", 2, Decimal("100.00")), ("Yerba", 1, Decimal("50.00"))])
        self.mate.refresh_from_db()
        self.yerba.refresh_from_db()
        self.assertEqual((self.mate.stock, self.yerba.stock), (3, 1))

    def test_order_keeps_historical_price_and_address(self):
        order = create_order_from_cart(self.buyer, {str(self.mate.pk): 1})
        Product.objects.filter(pk=self.mate.pk).update(price=Decimal("999.00"))
        User.objects.filter(pk=self.buyer.pk).update(shipping_address="Otra 456")
        order.refresh_from_db()
        self.assertEqual(order.items.get().unit_price, Decimal("100.00"))
        self.assertEqual(order.shipping_address, "Calle Falsa 123, CABA")

    def test_deleting_product_keeps_order_history(self):
        order = create_order_from_cart(self.buyer, {str(self.mate.pk): 1})
        self.mate.delete()
        item = order.items.get()
        self.assertIsNone(item.product)
        self.assertEqual(item.product_name, "Mate")

    def test_insufficient_stock_rolls_back_everything(self):
        before = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            create_order_from_cart(self.buyer, {str(self.mate.pk): 1, str(self.yerba.pk): 3})
        self.assertEqual(ctx.exception.code, "insufficient_stock")
        self.assertEqual(snapshot(), before)

    def test_invalid_coupon_rolls_back_everything(self):
        before = snapshot()
        with self.assertRaises(ValidationError):
            create_order_from_cart(self.buyer, {str(self.mate.pk): 1}, coupon_code="FAKE")
        self.assertEqual(snapshot(), before)

    def test_rejections_without_changes(self):
        cases = [
            (self.buyer, {}),
            (self.buyer, {str(self.mate.pk): 0}),
            (self.buyer, {str(self.mate.pk): 11}),
            (self.buyer, {"999999": 1}),
            (make_buyer("noaddr@example.com", address="   "), {str(self.mate.pk): 1}),
        ]
        before = snapshot()
        for user, cart in cases:
            with self.subTest(cart=cart), self.assertRaises(ValidationError):
                create_order_from_cart(user, cart)
        self.assertEqual(snapshot(), before)

    def test_anonymous_and_inactive_users_rejected(self):
        before = snapshot()
        with self.assertRaises(PermissionDenied):
            create_order_from_cart(AnonymousUser(), {str(self.mate.pk): 1})
        with self.assertRaises(PermissionDenied):
            create_order_from_cart(None, {str(self.mate.pk): 1})
        inactive = make_buyer("off@example.com")
        User.objects.filter(pk=inactive.pk).update(is_active=False)
        with self.assertRaises(PermissionDenied):
            create_order_from_cart(inactive, {str(self.mate.pk): 1})
        self.assertEqual(snapshot(), before)

    def test_pending_orders_per_user_are_capped(self):
        Product.objects.filter(pk=self.mate.pk).update(stock=100)
        for _ in range(MAX_PENDING_ORDERS_PER_USER):
            create_order_from_cart(self.buyer, {str(self.mate.pk): 1})
        before = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            create_order_from_cart(self.buyer, {str(self.mate.pk): 1})
        self.assertEqual(ctx.exception.code, "too_many_pending_orders")
        self.assertEqual(snapshot(), before)

    def test_pending_units_per_user_are_capped(self):
        Product.objects.filter(pk=self.mate.pk).update(stock=100)
        create_order_from_cart(self.buyer, {str(self.mate.pk): 10})
        create_order_from_cart(self.buyer, {str(self.mate.pk): 10})
        self.assertEqual(MAX_PENDING_UNITS_PER_USER, 20)
        before = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            create_order_from_cart(self.buyer, {str(self.mate.pk): 1})
        self.assertEqual(ctx.exception.code, "too_many_pending_orders")
        self.assertEqual(snapshot(), before)
        # Paying frees the allowance; another buyer is never affected.
        order = Order.objects.filter(user=self.buyer).first()
        confirm_payment(order.pk, TEST_CARD, user=self.buyer)
        create_order_from_cart(self.buyer, {str(self.mate.pk): 1})
        create_order_from_cart(make_buyer("other@example.com"), {str(self.mate.pk): 10})

    def test_database_rejects_inconsistent_orders(self):
        order = create_order_from_cart(self.buyer, {str(self.mate.pk): 1})
        bad_updates = [
            {"total": Decimal("1.00")},
            {"discount": Decimal("500.00")},
            {"status": "paid"},  # paid without payment reference
            {"status": "refunded"},
            {"payment_reference": "ref-1"},  # pending with a reference
        ]
        for update in bad_updates:
            with self.subTest(update=update), self.assertRaises(IntegrityError), transaction.atomic():
                Order.objects.filter(pk=order.pk).update(**update)
        for qty in (0, 11):
            with self.assertRaises(IntegrityError), transaction.atomic():
                OrderItem.objects.filter(order=order).update(quantity=qty)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ConfirmPaymentTests(TestCase):
    def setUp(self):
        self.product = make_product("Mate", "100.00", stock=5)
        self.buyer = make_buyer()
        self.order = create_order_from_cart(self.buyer, {str(self.product.pk): 2})

    def order_state(self):
        self.order.refresh_from_db()
        self.product.refresh_from_db()
        return (self.order.status, self.order.payment_reference, self.order.paid_at, self.product.stock)

    def test_test_card_pays_order_with_server_reference(self):
        paid = confirm_payment(self.order.pk, TEST_CARD, user=self.buyer)
        self.assertEqual(paid.status, Order.Status.PAID)
        self.assertRegex(paid.payment_reference, r"^SIM-[0-9a-f]{32}$")
        self.assertIsNotNone(paid.paid_at)
        self.assertEqual(paid.total, Decimal("200.00"))
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 3)  # reserved at checkout, not again

    def test_card_without_spaces_and_string_order_id_accepted(self):
        paid = confirm_payment(str(self.order.pk), "4242424242424242", user=self.buyer)
        self.assertEqual(paid.status, Order.Status.PAID)

    def test_declined_cards_leave_order_pending(self):
        before = self.order_state()
        declined = [
            "4000 0000 0000 0002", "4242-4242-4242-4242", "4242 4242 4242 424", "42424242424242420",
            "", "   ", None, 4242424242424242, "４２４２４２４２４２４２４２４２", "4242" * 50,
        ]
        for card in declined:
            with self.subTest(card=str(card)[:20]), self.assertRaises(ValidationError) as ctx:
                confirm_payment(self.order.pk, card, user=self.buyer)
            self.assertEqual(ctx.exception.code, "payment_declined")
        self.assertEqual(self.order_state(), before)

    def test_repeated_confirmation_is_idempotent(self):
        first = confirm_payment(self.order.pk, TEST_CARD, user=self.buyer)
        state = self.order_state()
        second = confirm_payment(self.order.pk, TEST_CARD, user=self.buyer)
        third = confirm_payment(self.order.pk, "0000", user=self.buyer)  # already paid: same answer, no change
        self.assertEqual(second.payment_reference, first.payment_reference)
        self.assertEqual(third.payment_reference, first.payment_reference)
        self.assertEqual(self.order_state(), state)

    def test_foreign_or_unknown_order_looks_missing(self):
        intruder = make_buyer("intruder@example.com")
        before = self.order_state()
        for order_id, user in (
            (self.order.pk, intruder),
            (self.order.pk, AnonymousUser()),
            (self.order.pk, None),
            (uuid.uuid4(), self.buyer),
            ("not-a-uuid", self.buyer),
            (None, self.buyer),
            ("1 OR 1=1", self.buyer),
        ):
            with self.subTest(order_id=order_id, user=user), self.assertRaises(Order.DoesNotExist):
                confirm_payment(order_id, TEST_CARD, user=user)
        self.assertEqual(self.order_state(), before)

    def test_user_is_mandatory(self):
        with self.assertRaises(TypeError):
            confirm_payment(self.order.pk, TEST_CARD)
        self.assertEqual(self.order_state()[0], Order.Status.PENDING)

    def test_inactive_owner_cannot_pay(self):
        User.objects.filter(pk=self.buyer.pk).update(is_active=False)
        self.buyer.refresh_from_db()
        with self.assertRaises(Order.DoesNotExist):
            confirm_payment(self.order.pk, TEST_CARD, user=self.buyer)

    def test_owner_can_pay_with_user_check(self):
        paid = confirm_payment(self.order.pk, TEST_CARD, user=self.buyer)
        self.assertEqual(paid.status, Order.Status.PAID)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
@skipUnlessDBFeature("has_select_for_update")
class ConcurrentCheckoutTests(TransactionTestCase):
    """Two buyers race for the last unit: exactly one order may win (CWE-362)."""

    def test_last_unit_sold_once(self):
        product = make_product("Last one", "10.00", stock=1)
        buyers = [make_buyer(f"racer{i}@example.com") for i in range(4)]
        barrier = threading.Barrier(len(buyers))
        results = []

        def attempt(user):
            try:
                barrier.wait()
                create_order_from_cart(user, {str(product.pk): 1})
                results.append("ok")
            except ValidationError as error:
                results.append(error.code)
            finally:
                connection.close()

        threads = [threading.Thread(target=attempt, args=(b,)) for b in buyers]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        product.refresh_from_db()
        self.assertEqual(results.count("ok"), 1, results)
        self.assertEqual(results.count("insufficient_stock"), len(buyers) - 1, results)
        self.assertEqual(product.stock, 0)
        self.assertEqual(Order.objects.count(), 1)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
@skipUnlessDBFeature("has_select_for_update")
class ConcurrentPaymentTests(TransactionTestCase):
    """Parallel confirmations of the same order produce a single payment."""

    def test_parallel_confirmations_pay_once(self):
        product = make_product("Pay once", "10.00", stock=3)
        buyer = make_buyer()
        order = create_order_from_cart(buyer, {str(product.pk): 1})
        barrier = threading.Barrier(4)
        references = []

        def attempt():
            try:
                barrier.wait()
                references.append(confirm_payment(order.pk, TEST_CARD, user=buyer).payment_reference)
            finally:
                connection.close()

        threads = [threading.Thread(target=attempt) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        order.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual(len(references), 4)
        self.assertEqual(set(references), {order.payment_reference})
        self.assertEqual(product.stock, 2)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class AdminAccessTests(TestCase):
    """F10: staff manages products and reads every order; customers get nothing."""

    def setUp(self):
        self.product = make_product("Mate", "100.00", stock=5)
        self.buyer = make_buyer()
        self.order = create_order_from_cart(self.buyer, {str(self.product.pk): 1})
        self.admin = User.objects.create_superuser(email="root@example.com", password="x")

    def test_customer_cannot_reach_admin(self):
        self.client.force_login(self.buyer)
        for url in (
            "/admin/",
            "/admin/orders/order/",
            f"/admin/orders/order/{self.order.pk}/change/",
            "/admin/catalog/product/add/",
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/admin/login/", response["Location"])
        before = snapshot()
        self.client.post(f"/admin/catalog/product/{self.product.pk}/delete/", {"post": "yes"})
        self.assertEqual(snapshot(), before)

    def test_admin_sees_all_orders_read_only(self):
        other = make_buyer("other@example.com")
        create_order_from_cart(other, {str(self.product.pk): 1})
        self.client.force_login(self.admin)
        response = self.client.get("/admin/orders/order/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "buyer@example.com")
        self.assertContains(response, "other@example.com")
        self.assertEqual(self.client.get(f"/admin/orders/order/{self.order.pk}/change/").status_code, 200)

        before = snapshot()
        self.assertEqual(self.client.get("/admin/orders/order/add/").status_code, 403)
        self.client.post(
            f"/admin/orders/order/{self.order.pk}/change/",
            {"status": "paid", "total": "1.00", "payment_reference": "FAKE"},
        )
        self.assertEqual(self.client.post(f"/admin/orders/order/{self.order.pk}/delete/", {"post": "yes"}).status_code, 403)
        self.order.refresh_from_db()
        self.assertEqual((self.order.status, self.order.payment_reference), (Order.Status.PENDING, None))
        self.assertEqual(snapshot(), before)

    def test_admin_changes_product_price(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            f"/admin/catalog/product/{self.product.pk}/change/",
            {"name": "Mate", "price": "150.00", "stock": "5"},
        )
        self.assertEqual(response.status_code, 302)
        self.product.refresh_from_db()
        self.assertEqual(self.product.price, Decimal("150.00"))



def expire(order):
    Order.objects.filter(pk=order.pk).update(expires_at=timezone.now() - timedelta(seconds=1))


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ReservationExpiryTests(TestCase):
    """Unpaid orders hold stock for a limited time, then give it back (CWE-400/840)."""

    def setUp(self):
        self.product = make_product("Mate", "100.00", stock=10)
        self.buyer = make_buyer()

    def stock(self):
        self.product.refresh_from_db()
        return self.product.stock

    def test_new_order_expires_after_reservation_window(self):
        before = timezone.now()
        order = create_order_from_cart(self.buyer, {str(self.product.pk): 1})
        window = timedelta(minutes=ORDER_RESERVATION_MINUTES)
        self.assertTrue(before + window <= order.expires_at <= timezone.now() + window)
        self.assertEqual(ORDER_RESERVATION_MINUTES, 10)

    def test_release_cancels_expired_orders_and_returns_stock_once(self):
        expired = create_order_from_cart(self.buyer, {str(self.product.pk): 3})
        active = create_order_from_cart(make_buyer("b@example.com"), {str(self.product.pk): 2})
        paid = create_order_from_cart(make_buyer("c@example.com"), {str(self.product.pk): 1})
        confirm_payment(paid.pk, TEST_CARD, user=paid.user)
        expire(expired)
        expire(paid)
        self.assertEqual(self.stock(), 4)

        self.assertEqual(release_expired_orders(), 1)
        self.assertEqual(self.stock(), 7)
        self.assertEqual(release_expired_orders(), 0)
        self.assertEqual(self.stock(), 7)

        statuses = dict(Order.objects.values_list("pk", "status"))
        self.assertEqual(statuses[expired.pk], Order.Status.CANCELLED)
        self.assertEqual(statuses[active.pk], Order.Status.PENDING)
        self.assertEqual(statuses[paid.pk], Order.Status.PAID)
        expired.refresh_from_db()
        self.assertIsNotNone(expired.cancelled_at)
        self.assertIsNone(expired.payment_reference)

    def test_expired_order_cannot_be_paid_and_returns_stock(self):
        order = create_order_from_cart(self.buyer, {str(self.product.pk): 4})
        expire(order)
        for _ in range(2):
            with self.assertRaises(ValidationError) as ctx:
                confirm_payment(order.pk, TEST_CARD, user=self.buyer)
            self.assertEqual(ctx.exception.code, "order_expired")
        order.refresh_from_db()
        self.assertEqual((order.status, order.payment_reference), (Order.Status.CANCELLED, None))
        self.assertEqual(self.stock(), 10)

    def test_checkout_reclaims_stock_held_by_expired_orders(self):
        Product.objects.filter(pk=self.product.pk).update(stock=5)
        hoarder = make_buyer("hoarder@example.com")
        hoarded = create_order_from_cart(hoarder, {str(self.product.pk): 5})
        self.assertEqual(self.stock(), 0)
        with self.assertRaises(ValidationError):
            create_order_from_cart(self.buyer, {str(self.product.pk): 1})
        expire(hoarded)
        order = create_order_from_cart(self.buyer, {str(self.product.pk): 1})
        self.assertEqual(order.status, Order.Status.PENDING)
        self.assertEqual(self.stock(), 4)

    def test_expired_orders_do_not_count_against_pending_limits(self):
        Product.objects.filter(pk=self.product.pk).update(stock=100)
        for _ in range(2):
            expire(create_order_from_cart(self.buyer, {str(self.product.pk): 10}))
        create_order_from_cart(self.buyer, {str(self.product.pk): 10})

    def test_deleted_product_is_skipped_on_release(self):
        other = make_product("Yerba", "50.00", stock=5)
        order = create_order_from_cart(self.buyer, {str(self.product.pk): 1, str(other.pk): 2})
        other.delete()
        expire(order)
        self.assertEqual(release_expired_orders(), 1)
        self.assertEqual(self.stock(), 10)

    def test_management_command_releases_expired_orders(self):
        expire(create_order_from_cart(self.buyer, {str(self.product.pk): 2}))
        out = io.StringIO()
        call_command("release_expired_orders", stdout=out)
        self.assertEqual(self.stock(), 10)
        self.assertIn("1", out.getvalue())

    def test_database_rejects_inconsistent_cancelled_orders(self):
        order = create_order_from_cart(self.buyer, {str(self.product.pk): 1})
        for update in (
            {"status": "cancelled"},  # no cancelled_at
            {"status": "cancelled", "cancelled_at": timezone.now(), "payment_reference": "x"},
            {"cancelled_at": timezone.now()},  # pending with cancelled_at
        ):
            with self.subTest(update=update), self.assertRaises(IntegrityError), transaction.atomic():
                Order.objects.filter(pk=order.pk).update(**update)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
@skipUnlessDBFeature("has_select_for_update")
class ConcurrentExpiryTests(TransactionTestCase):
    """Payment and expiry racing on the same order: exactly one outcome wins."""

    def test_pay_and_release_race_has_single_outcome(self):
        product = make_product("Race", "10.00", stock=5)
        buyer = make_buyer()
        order = create_order_from_cart(buyer, {str(product.pk): 2})
        expire(order)
        barrier = threading.Barrier(2)
        outcomes = []

        def pay():
            try:
                barrier.wait()
                confirm_payment(order.pk, TEST_CARD, user=buyer)
                outcomes.append("paid")
            except ValidationError as error:
                outcomes.append(error.code)
            finally:
                connection.close()

        def release():
            try:
                barrier.wait()
                outcomes.append(f"released:{release_expired_orders()}")
            finally:
                connection.close()

        threads = [threading.Thread(target=pay), threading.Thread(target=release)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        order.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED, outcomes)
        self.assertIn("order_expired", outcomes)
        self.assertEqual(product.stock, 5, outcomes)  # returned exactly once


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ClientReservationCapTests(TestCase):
    """Accounts sharing one client (IP) cannot jointly hoard stock (FaradAI #3, #4)."""

    CLIENT = "203.0.113.7"

    def setUp(self):
        cache.clear()
        self.product = make_product("Mate", "100.00", stock=100)
        self.cart = {str(self.product.pk): 10}

    def test_cap_is_30_units(self):
        self.assertEqual(MAX_PENDING_UNITS_PER_CLIENT, 30)

    def test_accounts_from_same_client_share_the_unit_cap(self):
        for i in range(3):
            create_order_from_cart(make_buyer(f"a{i}@example.com"), self.cart, client_key=self.CLIENT)
        before = snapshot()
        with self.assertRaises(ValidationError) as ctx:
            create_order_from_cart(make_buyer("a3@example.com"), {str(self.product.pk): 1}, client_key=self.CLIENT)
        self.assertEqual(ctx.exception.code, "too_many_pending_client_units")
        self.assertEqual(snapshot(), before)

        other = create_order_from_cart(make_buyer("b@example.com"), self.cart, client_key="198.51.100.9")
        self.assertEqual(other.status, Order.Status.PENDING)

    def test_rejected_order_does_not_consume_client_quota(self):
        scarce = make_product("Termo", "100.00", stock=1)
        for i in range(4):
            with self.assertRaises(ValidationError) as ctx:
                create_order_from_cart(
                    make_buyer(f"x{i}@example.com"), {str(scarce.pk): 10}, client_key=self.CLIENT
                )
            self.assertEqual(ctx.exception.code, "insufficient_stock")
        for i in range(3):
            create_order_from_cart(make_buyer(f"a{i}@example.com"), self.cart, client_key=self.CLIENT)
        self.assertEqual(Order.objects.count(), 3)

    def test_without_client_key_only_account_caps_apply(self):
        for i in range(4):
            create_order_from_cart(make_buyer(f"a{i}@example.com"), self.cart)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 60)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class CancelPendingOrdersTests(TestCase):
    """Staff can release hoarded stock at once instead of waiting (FaradAI #1-#4)."""

    def setUp(self):
        self.product = make_product("Mate", "100.00", stock=10)
        self.buyer = make_buyer()
        self.order = create_order_from_cart(self.buyer, {str(self.product.pk): 4})

    def stock(self):
        self.product.refresh_from_db()
        return self.product.stock

    def test_cancels_pending_order_and_returns_stock_once(self):
        self.assertEqual(self.stock(), 6)
        self.assertEqual(cancel_pending_orders([self.order.pk]), 1)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CANCELLED)
        self.assertIsNotNone(self.order.cancelled_at)
        self.assertEqual(self.stock(), 10)
        self.assertEqual(cancel_pending_orders([self.order.pk]), 0)
        self.assertEqual(self.stock(), 10)

    def test_paid_order_is_left_untouched(self):
        confirm_payment(self.order.pk, TEST_CARD, user=self.buyer)
        before = snapshot()
        self.assertEqual(cancel_pending_orders([self.order.pk]), 0)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PAID)
        self.assertEqual(snapshot(), before)

    def test_invalid_ids_are_ignored(self):
        before = snapshot()
        self.assertEqual(cancel_pending_orders(["nope", None, 7, uuid.uuid4()]), 0)
        self.assertEqual(snapshot(), before)

    def test_admin_action_cancels_selected_pending_orders(self):
        admin_user = User.objects.create_superuser(email="root@example.com", password="x")
        self.client.force_login(admin_user)
        changelist = self.client.get("/admin/orders/order/")
        self.assertContains(changelist, "Cancelar pedidos pendientes y devolver stock")
        response = self.client.post(
            "/admin/orders/order/",
            {"action": "cancel_selected_pending_orders", "_selected_action": [str(self.order.pk)]},
        )
        self.assertEqual(response.status_code, 302)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CANCELLED)
        self.assertEqual(self.stock(), 10)

    def test_staff_with_view_only_permission_cannot_cancel(self):
        staff = User.objects.create_user(email="staff@example.com", password="x")
        staff.is_staff = True
        staff.save()
        staff.user_permissions.add(Permission.objects.get(codename="view_order"))
        self.client.force_login(staff)
        changelist = self.client.get("/admin/orders/order/")
        self.assertEqual(changelist.status_code, 200)
        self.assertNotContains(changelist, "Cancelar pedidos pendientes y devolver stock")
        self.client.post(
            "/admin/orders/order/",
            {"action": "cancel_selected_pending_orders", "_selected_action": [str(self.order.pk)]},
        )
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PENDING)
        self.assertEqual(self.stock(), 6)
