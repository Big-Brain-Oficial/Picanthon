"""Business rules for reviews."""
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from django.utils.crypto import salted_hmac

from .models import REVIEW_TEXT_MAX_LENGTH, Review, ReviewQuota

MAX_REVIEWS_PER_NETWORK_PRODUCT = 5


def _consume_review_slot(product_id, client_key):
    # Scope the digest to one product. Never persist the raw network address.
    key = salted_hmac(
        "catalog.review-quota.v1", f"{product_id}:{client_key}", algorithm="sha256"
    ).hexdigest()
    ReviewQuota.objects.get_or_create(pk=key)
    # PostgreSQL rechecks the condition after a concurrent writer releases the row.
    updated = ReviewQuota.objects.filter(
        pk=key, used__lt=MAX_REVIEWS_PER_NETWORK_PRODUCT,
    ).update(used=F("used") + 1)
    if not updated:
        raise ValidationError("Review quota reached.", code="review_quota_reached")


def publish_review(user, product, text, *, client_key):
    """Publish ``user``'s plain-text review of ``product``.

    One review per user and product (stops review bombing). Raises
    ValidationError with code "invalid_review" for blank or oversized text and
    "duplicate_review" when the user already reviewed the product.
    "review_quota_reached" indicates a full lifetime network quota.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        raise PermissionDenied("Authentication required.")
    cleaned = text.strip() if isinstance(text, str) else ""
    # NUL is rejected by PostgreSQL text columns: refuse it here instead of a 500.
    if not cleaned or len(cleaned) > REVIEW_TEXT_MAX_LENGTH or "\x00" in cleaned:
        raise ValidationError("The review must be 1-2000 characters long.", code="invalid_review")
    with transaction.atomic():
        # Serializes two simultaneous posts from the same user (CWE-362).
        author = get_user_model().objects.select_for_update().get(pk=user.pk)
        if not author.is_active:
            raise PermissionDenied("Inactive account.")
        if Review.objects.filter(user_id=user.pk, product_id=product.pk).exists():
            raise ValidationError("You already reviewed this product.", code="duplicate_review")
        _consume_review_slot(product.pk, client_key)
        return Review.objects.create(product=product, user_id=user.pk, text=cleaned)
