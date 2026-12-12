import io
import os
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.validators import FileExtensionValidator, MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Length, Trim
from PIL import Image, ImageOps, UnidentifiedImageError

PRODUCT_NAME_MAX_LENGTH = 150
REVIEW_TEXT_MAX_LENGTH = 2000
MIN_PRICE = Decimal("0.01")
# Keeps any order total (50 lines x 10 units) inside Decimal(12, 2).
MAX_PRICE = Decimal("1000000.00")

ALLOWED_IMAGE_EXTENSIONS = ("jpg", "jpeg", "png", "webp")
# MPO is the multi-picture JPEG that many phone cameras produce.
ALLOWED_IMAGE_FORMATS = {"JPEG", "MPO", "PNG", "WEBP"}
MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_IMAGE_PIXELS = 4096 * 4096


def validate_image_upload(value):
    """Reject uploads that are not small, real JPEG/PNG/WEBP images (CWE-434)."""
    if getattr(value, "_committed", False):
        return  # Already stored: it was validated when uploaded.
    if value.size is None or value.size > MAX_IMAGE_BYTES:
        raise ValidationError("Image must be 2 MB or smaller.", code="image_too_large")
    file = getattr(value, "file", value)
    try:
        file.seek(0)
        with Image.open(file) as image:
            image_format = image.format
            width, height = image.size
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise ValidationError("Upload a valid JPEG, PNG or WEBP image.", code="invalid_image")
    finally:
        file.seek(0)
    if image_format not in ALLOWED_IMAGE_FORMATS:
        raise ValidationError("Upload a valid JPEG, PNG or WEBP image.", code="invalid_image")
    if width * height > MAX_IMAGE_PIXELS:
        raise ValidationError("Image dimensions are too large.", code="image_too_large")


REENCODE_TARGETS = {"JPEG": ("JPEG", ".jpg"), "MPO": ("JPEG", ".jpg"), "PNG": ("PNG", ".png"), "WEBP": ("WEBP", ".webp")}


def reencode_image(file):
    """Decode and re-encode an upload, keeping pixels only.

    Drops anything appended to the image (polyglot payloads) and all metadata
    such as EXIF/GPS. Call only on files that passed validate_image_upload.
    """
    file.seek(0)
    with Image.open(file) as source:
        target_format, extension = REENCODE_TARGETS[source.format]
        image = ImageOps.exif_transpose(source)
        if target_format == "JPEG" and image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        clean = Image.new(image.mode, image.size)
        clean.paste(image)
        if image.mode == "P" and image.getpalette():
            clean.putpalette(image.getpalette())
        buffer = io.BytesIO()
        options = {"quality": 88, "optimize": True} if target_format == "JPEG" else {}
        clean.save(buffer, format=target_format, **options)
    return ContentFile(buffer.getvalue(), name=f"image{extension}")


def product_image_path(instance, filename):
    """Store images under a random name; never trust the client filename."""
    extension = os.path.splitext(filename)[1].lower()
    if extension.lstrip(".") not in ALLOWED_IMAGE_EXTENSIONS:
        extension = ".img"
    return f"products/{uuid.uuid4().hex}{extension}"


class Product(models.Model):
    id = models.BigAutoField(primary_key=True)
    name = models.CharField(max_length=PRODUCT_NAME_MAX_LENGTH)
    price = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(MIN_PRICE), MaxValueValidator(MAX_PRICE)]
    )
    stock = models.IntegerField(validators=[MinValueValidator(0)])
    image = models.ImageField(
        upload_to=product_image_path,
        validators=[
            FileExtensionValidator(allowed_extensions=ALLOWED_IMAGE_EXTENSIONS),
            validate_image_upload,
        ],
    )

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gt=0), name="catalog_product_price_gt_0"),
            models.CheckConstraint(
                condition=models.Q(price__lte=MAX_PRICE), name="catalog_product_price_lte_max"
            ),
            models.CheckConstraint(condition=models.Q(stock__gte=0), name="catalog_product_stock_gte_0"),
        ]

    def save(self, *args, **kwargs):
        if self.image and not getattr(self.image, "_committed", True):
            self.image = reencode_image(self.image.file)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Review(models.Model):
    id = models.BigAutoField(primary_key=True)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="reviews")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reviews"
    )
    text = models.TextField(max_length=REVIEW_TEXT_MAX_LENGTH)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.lookups.GreaterThan(Length(Trim("text")), 0),
                name="catalog_review_text_not_blank",
            ),
            models.CheckConstraint(
                condition=models.lookups.LessThanOrEqual(Length("text"), REVIEW_TEXT_MAX_LENGTH),
                name="catalog_review_text_max_length",
            ),
        ]

    def clean(self):
        super().clean()
        self.text = (self.text or "").strip()
        if not self.text:
            raise ValidationError({"text": "Review text cannot be empty."})

    @property
    def author_display(self):
        """Public pseudonym: never expose the reviewer's email (CWE-359)."""
        initial = (self.user.email[:1] if self.user_id else "").upper() or "?"
        return f"Cliente {initial}."

    def __str__(self):
        return f"Review {self.pk} on {self.product_id}"


class ReviewQuota(models.Model):
    """Lifetime publications for a product/network pair, independent of moderation."""

    key = models.CharField(max_length=64, primary_key=True)
    used = models.PositiveSmallIntegerField(default=0)
