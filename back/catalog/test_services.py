import io
import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.db.models import F
from django.test import TestCase, override_settings
from PIL import Image

from catalog.models import MAX_IMAGE_BYTES, Product, Review
from catalog.services import publish_review
from orders.models import Coupon

MEDIA_ROOT = tempfile.mkdtemp(prefix="picanton-test-media-")


def image_bytes(fmt="PNG", size=(10, 10)):
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 100, 50)).save(buffer, format=fmt)
    return buffer.getvalue()


def upload(name="photo.png", content=None, content_type="image/png"):
    return SimpleUploadedFile(name, content if content is not None else image_bytes(), content_type)


def make_product(**overrides):
    data = {"name": "Mate", "price": Decimal("100.00"), "stock": 5, "image": upload()}
    data.update(overrides)
    product = Product(**data)
    product.full_clean()
    product.save()
    return product


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ProductTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def test_valid_product_is_saved_with_random_image_name(self):
        product = make_product(image=upload(name="../../etc/passwd.png"))
        self.assertTrue(product.image.name.startswith("products/"))
        self.assertNotIn("passwd", product.image.name)
        self.assertNotIn("..", product.image.name)

    def test_price_must_be_positive_in_database(self):
        product = make_product()
        for bad_price in (Decimal("0"), Decimal("-1"), Decimal("1000000.01")):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Product.objects.filter(pk=product.pk).update(price=bad_price)
        product.refresh_from_db()
        self.assertEqual(product.price, Decimal("100.00"))

    def test_stock_cannot_be_negative_in_database(self):
        product = make_product()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Product.objects.filter(pk=product.pk).update(stock=-1)

    def test_validation_rejects_bad_price_and_stock(self):
        for field, value in (
            ("price", Decimal("0.00")),
            ("price", Decimal("1000000.01")),
            ("stock", -1),
        ):
            with self.assertRaises(ValidationError):
                make_product(**{field: value})
        self.assertEqual(Product.objects.count(), 0)

    def test_rejects_svg_and_html_disguised_as_images(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        cases = [
            upload("logo.svg", svg, "image/svg+xml"),
            upload("logo.png", svg, "image/png"),
            upload("page.png", b"<html><script>alert(1)</script></html>", "image/png"),
        ]
        for bad in cases:
            with self.assertRaises(ValidationError):
                make_product(image=bad)
        self.assertEqual(Product.objects.count(), 0)

    def test_rejects_disallowed_real_image_format(self):
        with self.assertRaises(ValidationError):
            make_product(image=upload("anim.gif", image_bytes("GIF"), "image/gif"))

    def test_rejects_oversized_image(self):
        big = image_bytes() + b"\0" * (MAX_IMAGE_BYTES + 1)
        with self.assertRaises(ValidationError):
            make_product(image=upload("big.png", big))

    def test_upload_is_reencoded_dropping_appended_payload(self):
        polyglot = image_bytes() + b"<script>alert(1)</script><?php system($_GET[0]); ?>"
        product = make_product(image=upload("poly.png", polyglot))
        with product.image.open("rb") as stored:
            data = stored.read()
        self.assertNotIn(b"<script>", data)
        self.assertNotIn(b"<?php", data)
        self.assertTrue(product.image.name.endswith(".png"))

    def test_upload_metadata_is_stripped(self):
        buffer = io.BytesIO()
        exif = Image.Exif()
        exif[0x010E] = "secret-gps-location"  # ImageDescription
        Image.new("RGB", (10, 10), (1, 2, 3)).save(buffer, format="JPEG", exif=exif.tobytes())
        product = make_product(image=upload("meta.jpg", buffer.getvalue(), "image/jpeg"))
        with product.image.open("rb") as stored:
            self.assertNotIn(b"secret-gps-location", stored.read())

    def test_phone_mpo_is_stored_as_jpeg(self):
        product = make_product(name="Phone", image=upload("phone.mpo.jpg", image_bytes("MPO"), "image/jpeg"))
        self.assertTrue(product.image.name.endswith(".jpg"))
        with product.image.open("rb") as stored, Image.open(stored) as image:
            self.assertEqual(image.format, "JPEG")

    def test_accepts_phone_mpo_jpeg(self):
        make_product(name="Phone", image=upload("phone.jpg", image_bytes("MPO"), "image/jpeg"))
        self.assertEqual(Product.objects.count(), 1)

    def test_accepts_jpeg_and_webp(self):
        make_product(name="A", image=upload("a.jpg", image_bytes("JPEG"), "image/jpeg"))
        make_product(name="B", image=upload("b.webp", image_bytes("WEBP"), "image/webp"))
        self.assertEqual(Product.objects.count(), 2)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ReviewTests(TestCase):
    def setUp(self):
        self.product = make_product()
        self.user = get_user_model().objects.create_user(email="r@example.com", password="x")

    def test_review_keeps_text_verbatim(self):
        text = "<script>alert('x')</script> great!"
        review = Review(product=self.product, user=self.user, text=text)
        review.full_clean()
        review.save()
        self.assertEqual(Review.objects.get().text, text)

    def test_blank_review_rejected(self):
        with self.assertRaises(ValidationError):
            Review(product=self.product, user=self.user, text="   ").full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Review.objects.create(product=self.product, user=self.user, text="   ")
        self.assertEqual(Review.objects.count(), 0)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class SeedProductsTests(TestCase):
    def test_seed_is_repeatable_and_creates_ten_products_with_images(self):
        call_command("seed_products", stdout=io.StringIO())
        call_command("seed_products", stdout=io.StringIO())
        self.assertGreaterEqual(Product.objects.count(), 10)
        self.assertEqual(Product.objects.values("name").distinct().count(), Product.objects.count())
        for product in Product.objects.all():
            self.assertTrue(product.image.storage.exists(product.image.name))

    def test_seed_does_not_overwrite_admin_changes(self):
        call_command("seed_products", stdout=io.StringIO())
        product = Product.objects.first()
        Product.objects.filter(pk=product.pk).update(price=Decimal("1.00"), stock=0)
        call_command("seed_products", stdout=io.StringIO())
        product.refresh_from_db()
        self.assertEqual((product.price, product.stock), (Decimal("1.00"), 0))

    def test_seed_creates_one_demo_coupon_without_hardcoded_code(self):
        out = io.StringIO()
        call_command("seed_products", stdout=out)
        call_command("seed_products", stdout=io.StringIO())
        coupon = Coupon.objects.get()
        self.assertEqual((coupon.discount_percent, coupon.active), (10, True))
        self.assertRegex(coupon.code, r"^DEMO-[0-9A-F]{6}$")
        self.assertIn(coupon.code, out.getvalue())

    @override_settings(SEED_COUPON_CODE="welcome10")
    def test_seed_coupon_code_from_settings(self):
        call_command("seed_products", stdout=io.StringIO())
        self.assertEqual(Coupon.objects.get().code, "WELCOME10")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class PublishReviewTests(TestCase):
    """One review per user and product: no review bombing (FaradAI #13, #14)."""

    def setUp(self):
        self.product = make_product()
        self.user = get_user_model().objects.create_user(email="r@example.com", password="x")

    def test_publishes_trimmed_text(self):
        review = publish_review(self.user, self.product, "  Muy bueno  ")
        self.assertEqual((review.product, review.user, review.text), (self.product, self.user, "Muy bueno"))

    def test_second_review_on_same_product_is_rejected(self):
        publish_review(self.user, self.product, "Primera")
        with self.assertRaises(ValidationError) as ctx:
            publish_review(self.user, self.product, "Segunda")
        self.assertEqual(ctx.exception.code, "duplicate_review")
        self.assertEqual(list(Review.objects.values_list("text", flat=True)), ["Primera"])

    def test_other_product_or_other_user_is_allowed(self):
        publish_review(self.user, self.product, "Primera")
        publish_review(self.user, make_product(name="Termo"), "Otra")
        other = get_user_model().objects.create_user(email="o@example.com", password="x")
        publish_review(other, self.product, "De otro")
        self.assertEqual(Review.objects.count(), 3)

    def test_invalid_text_is_rejected(self):
        for text in ("", "   ", None, 123, "x" * 2001, "hola\x00mundo"):
            with self.subTest(text=repr(text)[:20]):
                with self.assertRaises(ValidationError) as ctx:
                    publish_review(self.user, self.product, text)
                self.assertEqual(ctx.exception.code, "invalid_review")
        self.assertEqual(Review.objects.count(), 0)

    def test_inactive_user_is_rejected(self):
        self.user.is_active = False
        self.user.save()
        with self.assertRaises(PermissionDenied):
            publish_review(self.user, self.product, "Hola")
        self.assertEqual(Review.objects.count(), 0)

    def test_anonymous_user_is_rejected(self):
        with self.assertRaises(PermissionDenied):
            publish_review(AnonymousUser(), self.product, "Hola")
        self.assertEqual(Review.objects.count(), 0)


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class ProductAdminStockTests(TestCase):
    """An admin edit never overwrites stock sold while the form was open (CWE-362)."""

    def setUp(self):
        self.product = make_product(stock=5)
        admin_user = get_user_model().objects.create_superuser(email="root@example.com", password="x")
        self.client.force_login(admin_user)
        self.url = f"/admin/catalog/product/{self.product.pk}/change/"

    def edit(self, stock, seen=5, price="150.00"):
        return self.client.post(
            self.url, {"name": "Mate", "price": price, "stock": str(stock), "stock_seen": str(seen)}
        )

    def sell(self, units):
        Product.objects.filter(pk=self.product.pk).update(stock=F("stock") - units)

    def stock(self):
        self.product.refresh_from_db()
        return self.product.stock

    def test_form_remembers_the_stock_it_showed(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'name="stock_seen"')
        self.assertContains(response, 'value="5"')

    def test_price_edit_keeps_units_sold_meanwhile(self):
        self.sell(3)
        self.assertEqual(self.edit(stock=5).status_code, 302)
        self.product.refresh_from_db()
        self.assertEqual((self.product.price, self.product.stock), (Decimal("150.00"), 2))

    def test_stock_edit_applies_the_difference(self):
        self.sell(3)
        self.edit(stock=8)
        self.assertEqual(self.stock(), 5)

    def test_stock_never_goes_negative(self):
        self.sell(4)
        self.edit(stock=0)
        self.assertEqual(self.stock(), 0)
