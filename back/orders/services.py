"""Business rules for pricing, coupons and order creation.

Every amount is computed here from persisted prices. Callers pass only the
session cart (product id -> quantity) and an optional coupon code.
"""
import hashlib
import hmac
from collections import defaultdict
import logging
import time
import uuid
from decimal import ROUND_HALF_UP, Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.cache import cache
from django.db import transaction
from django.db.models import F, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from catalog.models import Product

from .models import (
    COUPON_CODE_MAX_LENGTH,
    MAX_ITEM_QUANTITY,
    MIN_ITEM_QUANTITY,
    ORDER_RESERVATION_MINUTES,
    Coupon,
    Order,
    OrderItem,
    normalize_coupon_code,
)

logger = logging.getLogger(__name__)

CENT = Decimal("0.01")
MAX_CART_LINES = 50
MAX_PENDING_ORDERS_PER_USER = 5
# Caps stock an account can hold in unpaid orders (inventory hoarding).
MAX_PENDING_UNITS_PER_USER = 20
# Caps units reserved from one client (the caller passes its IP) per reservation
# window, so many free accounts behind one client cannot hoard stock together.
MAX_PENDING_UNITS_PER_CLIENT = 30
MAX_PRODUCT_ID_DIGITS = 19
RELEASE_BATCH_SIZE = 200
RELEASE_THROTTLE_SECONDS = 30

# Simulated gateway (AGENTS.md, F06): only this test card is approved.
TEST_CARD_NUMBER = "4242424242424242"
MAX_CARD_INPUT_LENGTH = 32


def _money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _invalid_cart(message="Your cart is invalid."):
    return ValidationError(message, code="invalid_cart")


def _parse_product_id(raw_id):
    """Accept canonical positive integer ids only ("7", not "07", " 7" or "7.0")."""
    if isinstance(raw_id, bool):
        raise _invalid_cart()
    if isinstance(raw_id, int):
        product_id = raw_id
    elif (
        isinstance(raw_id, str)
        and 0 < len(raw_id) <= MAX_PRODUCT_ID_DIGITS
        and raw_id.isascii()
        and raw_id.isdigit()
        and str(int(raw_id)) == raw_id
    ):
        product_id = int(raw_id)
    else:
        raise _invalid_cart()
    if product_id < 1:
        raise _invalid_cart()
    return product_id


def _parse_quantity(raw_quantity):
    if isinstance(raw_quantity, bool) or not isinstance(raw_quantity, int):
        raise _invalid_cart()
    if not MIN_ITEM_QUANTITY <= raw_quantity <= MAX_ITEM_QUANTITY:
        raise ValidationError(
            "Quantity must be between %(min)s and %(max)s.",
            code="invalid_quantity",
            params={"min": MIN_ITEM_QUANTITY, "max": MAX_ITEM_QUANTITY},
        )
    return raw_quantity


def normalize_cart(cart):
    """Validate a session cart and return {product_id: quantity} with int keys."""
    if cart is None:
        return {}
    if not isinstance(cart, dict) or len(cart) > MAX_CART_LINES:
        raise _invalid_cart()
    normalized = {}
    for raw_id, raw_quantity in cart.items():
        product_id = _parse_product_id(raw_id)
        if product_id in normalized:
            raise _invalid_cart()
        normalized[product_id] = _parse_quantity(raw_quantity)
    return normalized


def _find_coupon(coupon_code, *, lock=False):
    if coupon_code is None or coupon_code == "":
        return None
    if not isinstance(coupon_code, str):
        raise ValidationError("Invalid coupon code.", code="invalid_coupon")
    code = normalize_coupon_code(coupon_code)
    if not code or len(code) > COUPON_CODE_MAX_LENGTH:
        raise ValidationError("Invalid coupon code.", code="invalid_coupon")
    queryset = Coupon.objects.filter(code=code, active=True)
    if lock:
        queryset = queryset.select_for_update()
    coupon = queryset.first()
    if coupon is None:
        raise ValidationError("Invalid coupon code.", code="invalid_coupon")
    return coupon


def _totals(lines, coupon):
    subtotal = _money(sum((product.price * quantity for product, quantity in lines), Decimal("0")))
    discount = Decimal("0.00")
    if coupon is not None:
        discount = _money(subtotal * Decimal(coupon.discount_percent) / Decimal(100))
        discount = min(max(discount, Decimal("0.00")), subtotal)
    return subtotal, discount, subtotal - discount


def _load_lines(cart, *, lock=False):
    queryset = Product.objects.filter(pk__in=cart.keys()).order_by("pk")
    if lock:
        queryset = queryset.select_for_update()
    products = list(queryset)
    if len(products) != len(cart):
        raise ValidationError(
            "Some products in your cart are no longer available.", code="unknown_product"
        )
    return [(product, cart[product.pk]) for product in products]


def quote_cart(cart, coupon_code=None):
    """Price a session cart with current persisted prices.

    Returns {"subtotal", "discount", "total", "items"} where amounts are Decimal
    and items is a list of {"product", "quantity", "unit_price", "line_total"}.
    Raises ValidationError for an invalid cart or coupon; no discount is applied
    for an invalid coupon. Stock is checked at checkout, not here.
    """
    normalized = normalize_cart(cart)
    lines = _load_lines(normalized) if normalized else []
    coupon = _find_coupon(coupon_code)
    subtotal, discount, total = _totals(lines, coupon)
    return {
        "subtotal": subtotal,
        "discount": discount,
        "total": total,
        "items": [
            {
                "product": product,
                "quantity": quantity,
                "unit_price": product.price,
                "line_total": _money(product.price * quantity),
            }
            for product, quantity in lines
        ],
    }


CLIENT_WINDOW_SECONDS = ORDER_RESERVATION_MINUTES * 60


def _client_units_key(client_key):
    # The window number is part of the key, so a counter that ever lost its
    # expiry is simply never read again instead of blocking the client forever.
    window = int(time.time() // CLIENT_WINDOW_SECONDS)
    digest = hashlib.sha256(client_key.encode("utf-8")).hexdigest()
    return f"orders:client-units:{window}:{digest}"


def _reserve_client_units(client_key, units):
    """Count ``units`` against the client's quota and return the counter key.

    Raises ValidationError, without counting them, when the quota is exceeded.
    """
    key = _client_units_key(client_key)
    cache.add(key, 0, timeout=2 * CLIENT_WINDOW_SECONDS)
    try:
        total = cache.incr(key, units)
    except ValueError:  # Evicted between add and incr.
        cache.set(key, units, timeout=2 * CLIENT_WINDOW_SECONDS)
        total = units
    if total > MAX_PENDING_UNITS_PER_CLIENT:
        _release_client_units(key, units)
        raise ValidationError(
            "Too many unpaid items were reserved from this connection.",
            code="too_many_pending_client_units",
        )
    return key


def _release_client_units(key, units):
    """Give back units to the same window they were counted in."""
    try:
        cache.decr(key, units)
    except ValueError:  # Already expired: nothing left to give back.
        pass


def create_order_from_cart(user, cart, coupon_code=None, *, client_key=None):
    """Create a pending order for ``user`` and reserve its stock atomically.

    ``client_key`` (the caller passes the client IP) adds a cap on units reserved
    from that client during one reservation window, shared by every account.
    Raises ValidationError on any business rejection, leaving no partial changes.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        raise PermissionDenied("Authentication required.")
    normalized = normalize_cart(cart)
    if not normalized:
        raise ValidationError("Your cart is empty.", code="empty_cart")

    units = sum(normalized.values())
    quota_key = _reserve_client_units(client_key, units) if client_key else None
    try:
        return _create_order(user, normalized, coupon_code)
    except BaseException:
        if quota_key:
            _release_client_units(quota_key, units)
        raise


def _create_order(user, normalized, coupon_code):
    # Give back stock held by expired reservations before checking availability.
    release_expired_orders()

    with transaction.atomic():
        # Lock order: user row, then products by pk, then coupon. Always the same.
        buyer = get_user_model().objects.select_for_update().get(pk=user.pk)
        if not buyer.is_active:
            raise PermissionDenied("Inactive account.")
        shipping_address = buyer.shipping_address.strip()
        if not shipping_address:
            raise ValidationError(
                "Add a shipping address to your profile before checking out.",
                code="missing_shipping_address",
            )
        pending = Order.objects.filter(
            user=buyer, status=Order.Status.PENDING, expires_at__gt=timezone.now()
        )
        pending_units = OrderItem.objects.filter(order__in=pending).aggregate(
            units=Coalesce(Sum("quantity"), 0)
        )["units"]
        if (
            pending.count() >= MAX_PENDING_ORDERS_PER_USER
            or pending_units + sum(normalized.values()) > MAX_PENDING_UNITS_PER_USER
        ):
            raise ValidationError(
                "You have too many unpaid items. Pay your pending orders before creating another.",
                code="too_many_pending_orders",
            )

        lines = _load_lines(normalized, lock=True)
        for product, quantity in lines:
            if product.stock < quantity:
                raise ValidationError(
                    "Not enough stock for %(name)s.",
                    code="insufficient_stock",
                    params={"name": product.name},
                )
        coupon = _find_coupon(coupon_code, lock=True)
        subtotal, discount, total = _totals(lines, coupon)

        order = Order.objects.create(
            user=buyer,
            shipping_address=shipping_address,
            coupon_code=coupon.code if coupon else "",
            subtotal=subtotal,
            discount=discount,
            total=total,
        )
        OrderItem.objects.bulk_create(
            [
                OrderItem(
                    order=order,
                    product=product,
                    product_name=product.name,
                    quantity=quantity,
                    unit_price=product.price,
                )
                for product, quantity in lines
            ]
        )
        for product, quantity in lines:
            updated = Product.objects.filter(pk=product.pk, stock__gte=quantity).update(
                stock=F("stock") - quantity
            )
            if updated != 1:
                raise ValidationError(
                    "Not enough stock for %(name)s.",
                    code="insufficient_stock",
                    params={"name": product.name},
                )
    return order


def _card_is_approved(card_number):
    """Compare the submitted card with the test card. Never stored or logged."""
    if not isinstance(card_number, str) or len(card_number) > MAX_CARD_INPUT_LENGTH:
        return False
    digits = card_number.replace(" ", "")
    return hmac.compare_digest(digits.encode("utf-8"), TEST_CARD_NUMBER.encode("utf-8"))


def confirm_payment(order_id, card_number, *, user):
    """Mark a pending order as paid when the simulated gateway approves the card.

    The amount always comes from the stored order. Paying twice returns the order
    unchanged (same reference, no stock effect). A declined card raises
    ValidationError and leaves the order pending. ``user`` is mandatory: an order
    owned by someone else, or by an inactive account, raises Order.DoesNotExist,
    exactly like a missing one. An order whose reservation expired is cancelled,
    its stock returned, and ValidationError(code="order_expired") is raised.
    """
    try:
        order_uuid = order_id if isinstance(order_id, uuid.UUID) else uuid.UUID(str(order_id))
    except (TypeError, ValueError, AttributeError):
        raise Order.DoesNotExist("Order not found.")

    expired = False
    with transaction.atomic():
        order = (
            Order.objects.select_for_update(of=("self",))
            .filter(pk=order_uuid, user_id=getattr(user, "pk", None), user__is_active=True)
            .first()
        )
        if order is None:
            raise Order.DoesNotExist("Order not found.")
        if order.status == Order.Status.PAID:
            return order
        if order.status == Order.Status.CANCELLED:
            raise _order_expired()
        now = timezone.now()
        if order.expires_at <= now:
            _cancel_locked_orders([order], now)
            expired = True
        elif not _card_is_approved(card_number):
            logger.info("Simulated payment declined for order %s", order.pk)
            raise ValidationError("The payment was declined.", code="payment_declined")
        else:
            order.status = Order.Status.PAID
            order.payment_reference = f"SIM-{uuid.uuid4().hex}"
            order.paid_at = now
            order.save(update_fields=["status", "payment_reference", "paid_at"])
    if expired:
        # Raised after commit so the cancellation and stock return persist.
        raise _order_expired()
    logger.info("Simulated payment approved for order %s", order.pk)
    return order


def _order_expired():
    return ValidationError(
        "This order expired before it was paid. Its items were returned to stock.",
        code="order_expired",
    )


def _cancel_locked_orders(orders, now):
    """Cancel already-locked pending orders and return their stock exactly once."""
    order_ids = [order.pk for order in orders]
    quantities = defaultdict(int)
    items = OrderItem.objects.filter(order_id__in=order_ids, product__isnull=False)
    for product_id, quantity in items.values_list("product_id", "quantity"):
        quantities[product_id] += quantity
    for product_id in sorted(quantities):  # Stable lock order, same as checkout.
        Product.objects.filter(pk=product_id).update(stock=F("stock") + quantities[product_id])
    Order.objects.filter(pk__in=order_ids, status=Order.Status.PENDING).update(
        status=Order.Status.CANCELLED, cancelled_at=now
    )
    for order in orders:
        order.status = Order.Status.CANCELLED
        order.cancelled_at = now


def cancel_pending_orders(order_ids):
    """Cancel the given orders that are still pending and return their stock.

    For staff remediation (Django admin). Paid or cancelled orders, unknown or
    malformed ids, and orders locked by a payment in progress are left alone.
    Returns how many orders were cancelled.
    """
    ids = []
    for raw_id in order_ids:
        try:
            ids.append(raw_id if isinstance(raw_id, uuid.UUID) else uuid.UUID(str(raw_id)))
        except (TypeError, ValueError, AttributeError):
            continue
    if not ids:
        return 0
    now = timezone.now()
    with transaction.atomic():
        orders = list(
            Order.objects.select_for_update(skip_locked=True)
            .filter(pk__in=ids, status=Order.Status.PENDING)
            .order_by("pk")
        )
        if orders:
            _cancel_locked_orders(orders, now)
    if orders:
        logger.info("Staff cancelled %s pending orders", len(orders))
    return len(orders)


def release_expired_orders():
    """Cancel pending orders past their reservation window and return their stock.

    Safe to call often and concurrently: rows locked by a payment in progress are
    skipped, and each order is released at most once. Returns how many were released.
    """
    now = timezone.now()
    with transaction.atomic():
        expired = list(
            Order.objects.select_for_update(skip_locked=True)
            .filter(status=Order.Status.PENDING, expires_at__lte=now)
            .order_by("pk")[:RELEASE_BATCH_SIZE]
        )
        if expired:
            _cancel_locked_orders(expired, now)
    if expired:
        logger.info("Released %s expired orders", len(expired))
    return len(expired)


def release_expired_orders_throttled():
    """Run release_expired_orders at most once per RELEASE_THROTTLE_SECONDS.

    For read-only pages: keeps displayed stock fresh without turning every GET
    into a database write (CWE-400). Checkout and payment call the unthrottled one.
    """
    if cache.add("orders:release-expired", 1, timeout=RELEASE_THROTTLE_SECONDS):
        return release_expired_orders()
    return 0
