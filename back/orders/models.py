import uuid
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Upper
from django.utils import timezone

from accounts.models import SHIPPING_ADDRESS_MAX_LENGTH
from catalog.models import PRODUCT_NAME_MAX_LENGTH

COUPON_CODE_MAX_LENGTH = 32
MIN_ITEM_QUANTITY = 1
MAX_ITEM_QUANTITY = 10
# Unpaid orders hold their stock only this long; then they are cancelled.
ORDER_RESERVATION_MINUTES = 10


def default_order_expiry():
    return timezone.now() + timedelta(minutes=ORDER_RESERVATION_MINUTES)


def normalize_coupon_code(code):
    return (code or "").strip().upper()


class Coupon(models.Model):
    id = models.BigAutoField(primary_key=True)
    code = models.CharField(max_length=COUPON_CODE_MAX_LENGTH, unique=True)
    discount_percent = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(100)]
    )
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(Upper("code"), name="orders_coupon_code_ci_unique"),
            models.CheckConstraint(
                condition=models.Q(discount_percent__gte=1, discount_percent__lte=100),
                name="orders_coupon_discount_percent_range",
            ),
            models.CheckConstraint(condition=~models.Q(code=""), name="orders_coupon_code_not_empty"),
        ]

    def save(self, *args, **kwargs):
        self.code = normalize_coupon_code(self.code)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.code


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PAID = "paid", "Paid"
        CANCELLED = "cancelled", "Cancelled (expired)"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="orders"
    )
    shipping_address = models.TextField(max_length=SHIPPING_ADDRESS_MAX_LENGTH)
    coupon_code = models.CharField(max_length=COUPON_CODE_MAX_LENGTH, blank=True)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    total = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    payment_reference = models.CharField(max_length=128, unique=True, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(default=default_order_expiry)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="orders_order_user_created"),
            models.Index(fields=["status", "expires_at"], name="orders_order_status_expiry"),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(subtotal__gt=0), name="orders_order_subtotal_gt_0"),
            models.CheckConstraint(
                condition=models.Q(discount__gte=0, discount__lte=models.F("subtotal")),
                name="orders_order_discount_range",
            ),
            models.CheckConstraint(
                condition=models.Q(total=models.F("subtotal") - models.F("discount")),
                name="orders_order_total_consistent",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["pending", "paid", "cancelled"]),
                name="orders_order_status_valid",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        status="pending",
                        payment_reference__isnull=True,
                        paid_at__isnull=True,
                        cancelled_at__isnull=True,
                    )
                    | models.Q(
                        status="paid",
                        payment_reference__isnull=False,
                        paid_at__isnull=False,
                        cancelled_at__isnull=True,
                    )
                    | models.Q(
                        status="cancelled",
                        payment_reference__isnull=True,
                        paid_at__isnull=True,
                        cancelled_at__isnull=False,
                    )
                ),
                name="orders_order_payment_state_consistent",
            ),
        ]

    def __str__(self):
        return f"Order {self.pk}"


class OrderItem(models.Model):
    id = models.BigAutoField(primary_key=True)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(
        "catalog.Product", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    product_name = models.CharField(max_length=PRODUCT_NAME_MAX_LENGTH)
    quantity = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(MIN_ITEM_QUANTITY), MaxValueValidator(MAX_ITEM_QUANTITY)]
    )
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gte=MIN_ITEM_QUANTITY, quantity__lte=MAX_ITEM_QUANTITY),
                name="orders_orderitem_quantity_range",
            ),
            models.CheckConstraint(
                condition=models.Q(unit_price__gt=0), name="orders_orderitem_unit_price_gt_0"
            ),
            models.UniqueConstraint(
                fields=["order", "product"],
                condition=models.Q(product__isnull=False),
                name="orders_orderitem_unique_product_per_order",
            ),
        ]

    @property
    def line_total(self):
        return self.unit_price * self.quantity

    def __str__(self):
        return f"{self.quantity} x {self.product_name}"
