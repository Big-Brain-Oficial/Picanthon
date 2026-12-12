"""Session cart: {product_id (str): quantity (int)}. Never stores amounts."""
from django.core.exceptions import ValidationError

from catalog.models import Product
from orders.models import MAX_ITEM_QUANTITY, MIN_ITEM_QUANTITY
from orders.services import MAX_CART_LINES

CART_SESSION_KEY = "cart"
COUPON_SESSION_KEY = "coupon_code"


def _valid_quantity(quantity):
    return (
        isinstance(quantity, int)
        and not isinstance(quantity, bool)
        and MIN_ITEM_QUANTITY <= quantity <= MAX_ITEM_QUANTITY
    )


def get_cart(request):
    """Return a cleaned copy of the session cart, dropping invalid entries."""
    raw = request.session.get(CART_SESSION_KEY)
    if raw is None:
        # Reading an empty cart must not create a session row (CWE-400).
        return {}
    if not isinstance(raw, dict):
        _save(request, {})
        return {}
    cart = {
        key: quantity
        for key, quantity in raw.items()
        if isinstance(key, str) and key.isdigit() and _valid_quantity(quantity)
    }
    existing = {str(pk) for pk in Product.objects.filter(pk__in=[int(k) for k in cart]).values_list("pk", flat=True)}
    cart = {key: quantity for key, quantity in cart.items() if key in existing}
    if cart != raw:
        _save(request, cart)
    return cart


def _save(request, cart):
    request.session[CART_SESSION_KEY] = cart
    request.session.modified = True


def _product_key(product_id):
    if not Product.objects.filter(pk=product_id).exists():
        raise ValidationError("El producto no existe.", code="unknown_product")
    return str(product_id)


def add_item(request, product_id, quantity):
    cart = get_cart(request)
    key = _product_key(product_id)
    total = cart.get(key, 0) + quantity
    if not _valid_quantity(quantity) or not _valid_quantity(total):
        raise ValidationError(
            f"La cantidad por producto debe estar entre {MIN_ITEM_QUANTITY} y {MAX_ITEM_QUANTITY}.",
            code="invalid_quantity",
        )
    if key not in cart and len(cart) >= MAX_CART_LINES:
        raise ValidationError("El carrito está lleno.", code="invalid_cart")
    cart[key] = total
    _save(request, cart)


def update_item(request, product_id, quantity):
    cart = get_cart(request)
    key = str(product_id)
    if key not in cart:
        raise ValidationError("El producto no está en el carrito.", code="unknown_product")
    if not _valid_quantity(quantity):
        raise ValidationError(
            f"La cantidad debe estar entre {MIN_ITEM_QUANTITY} y {MAX_ITEM_QUANTITY}.",
            code="invalid_quantity",
        )
    cart[key] = quantity
    _save(request, cart)


def remove_item(request, product_id):
    cart = get_cart(request)
    if cart.pop(str(product_id), None) is not None:
        _save(request, cart)


def clear_cart(request):
    request.session.pop(CART_SESSION_KEY, None)
    request.session.pop(COUPON_SESSION_KEY, None)
    request.session.modified = True
