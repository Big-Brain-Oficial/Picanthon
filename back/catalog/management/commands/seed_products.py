import io
import secrets
from decimal import Decimal

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from PIL import Image, ImageDraw, ImageFont

from catalog.models import Product
from orders.models import Coupon, normalize_coupon_code

DEMO_COUPON_PERCENT = 10

SEED_PRODUCTS = [
    ("Mate de calabaza", Decimal("8500.00"), 25, (139, 90, 43)),
    ("Bombilla de acero", Decimal("4200.00"), 40, (160, 160, 170)),
    ("Yerba mate 1 kg", Decimal("6300.00"), 60, (90, 140, 60)),
    ("Termo 1 litro", Decimal("32000.00"), 15, (40, 70, 120)),
    ("Alfajores x 12", Decimal("9800.00"), 30, (110, 60, 30)),
    ("Dulce de leche 400 g", Decimal("3900.00"), 50, (190, 130, 70)),
    ("Taza de ceramica", Decimal("7600.00"), 20, (220, 200, 180)),
    ("Canasta de picnic", Decimal("45000.00"), 8, (170, 120, 60)),
    ("Manta de lana", Decimal("38000.00"), 12, (150, 40, 50)),
    ("Set de cubiertos", Decimal("21000.00"), 18, (100, 100, 110)),
]


def _placeholder_png(name, color):
    """Product card art: diagonal gradient, soft circles and the product name."""
    size = 640
    dark = tuple(max(0, int(c * 0.55)) for c in color)
    light = tuple(min(255, int(c + (255 - c) * 0.35)) for c in color)
    image = Image.new("RGB", (size, size), color)
    pixels = image.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * size)
            pixels[x, y] = tuple(int(light[i] * (1 - t) + dark[i] * t) for i in range(3))
    overlay = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    shapes = ImageDraw.Draw(overlay)
    shapes.ellipse((size * 0.55, -size * 0.15, size * 1.25, size * 0.55), fill=(255, 255, 255, 38))
    shapes.ellipse((-size * 0.3, size * 0.6, size * 0.45, size * 1.35), fill=(255, 255, 255, 26))
    image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=52)
    words, lines = name.split(), [""]
    for word in words:
        candidate = f"{lines[-1]} {word}".strip()
        if draw.textlength(candidate, font=font) > size * 0.8 and lines[-1]:
            lines.append(word)
        else:
            lines[-1] = candidate
    y = size - 70 - len(lines) * 62
    for line in lines:
        draw.text((48, y), line, font=font, fill=(255, 255, 255))
        y += 62
    draw.rounded_rectangle((48, 48, 160, 64), radius=8, fill=(255, 255, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


class Command(BaseCommand):
    help = (
        "Create the demo catalog idempotently. Existing products keep their price and stock. "
        "Creates one 10% demo coupon if none exists; its random code is shown once and in the admin."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--refresh-images",
            action="store_true",
            help="Regenerate the artwork of the seeded products (price and stock untouched).",
        )

    def handle(self, *args, **options):
        created = 0
        with transaction.atomic():
            for name, price, stock, color in SEED_PRODUCTS:
                product = Product.objects.filter(name=name).order_by("pk").first()
                if product is None:
                    product = Product(name=name, price=price, stock=stock)
                    created += 1
                missing = not product.image or not product.image.storage.exists(product.image.name)
                if missing or options.get("refresh_images"):
                    product.image.save(f"{name}.png", ContentFile(_placeholder_png(name, color)), save=False)
                product.full_clean()
                product.save()
            self._seed_coupon()
        self.stdout.write(self.style.SUCCESS(f"Seed complete: {created} products created."))

    def _seed_coupon(self):
        if Coupon.objects.exists():
            return
        # The code is never hardcoded in the repository: optional setting or random.
        code = normalize_coupon_code(getattr(settings, "SEED_COUPON_CODE", "")) or (
            f"DEMO-{secrets.token_hex(3).upper()}"
        )
        Coupon.objects.create(code=code, discount_percent=DEMO_COUPON_PERCENT, active=True)
        self.stdout.write(f"Demo coupon created ({DEMO_COUPON_PERCENT}%): {code}")
