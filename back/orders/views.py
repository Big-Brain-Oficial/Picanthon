from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from config.security import client_ip, rate_limit
from orders import cart as session_cart
from orders.forms import CartItemForm, CartRemoveForm, CouponForm, PaymentForm
from orders.models import Order
from orders.services import confirm_payment, create_order_from_cart, quote_cart

ERROR_MESSAGES = {
    "invalid_cart": "El carrito tiene datos inválidos.",
    "invalid_quantity": "La cantidad por producto debe estar entre 1 y 10.",
    "unknown_product": "Algún producto ya no está disponible.",
    "invalid_coupon": "El cupón no es válido.",
    "empty_cart": "Tu carrito está vacío.",
    "missing_shipping_address": "Cargá tu dirección de envío en el perfil antes de comprar.",
    "insufficient_stock": "No hay stock suficiente para algún producto.",
    "too_many_pending_orders": "Tenés demasiados pedidos sin pagar. Pagalos antes de crear otro.",
    "too_many_pending_client_units": (
        "Hay demasiadas reservas sin pagar desde tu conexión. Pagá o esperá a que venzan."
    ),
    "payment_declined": "El pago fue rechazado. Usá la tarjeta de prueba.",
    "order_expired": "La reserva venció antes del pago y los productos volvieron al stock.",
}


def _message_for(error):
    return ERROR_MESSAGES.get(getattr(error, "code", None), "No se pudo completar la operación.")


def _quote(request):
    """Server-side quote of the session cart. Drops an invalid coupon."""
    cart = session_cart.get_cart(request)
    code = request.session.get(session_cart.COUPON_SESSION_KEY)
    try:
        return quote_cart(cart, code), code
    except ValidationError as error:
        if getattr(error, "code", None) == "invalid_coupon":
            request.session.pop(session_cart.COUPON_SESSION_KEY, None)
            return quote_cart(cart), None
        raise


@require_safe
def cart_detail(request):
    try:
        quote, coupon = _quote(request)
    except ValidationError as error:
        session_cart.clear_cart(request)
        messages.error(request, _message_for(error))
        return redirect("orders:cart")
    return render(request, "orders/cart.html", {"quote": quote, "coupon": coupon, "coupon_form": CouponForm()})


@require_POST
@rate_limit("cart")
def cart_add(request):
    form = CartItemForm(request.POST)
    if form.is_valid():
        try:
            session_cart.add_item(request, form.cleaned_data["product_id"], form.cleaned_data["quantity"])
            messages.success(request, "Producto agregado al carrito.")
        except ValidationError as error:
            messages.error(request, error.messages[0])
    else:
        messages.error(request, ERROR_MESSAGES["invalid_quantity"])
    return redirect("orders:cart")


@require_POST
@rate_limit("cart")
def cart_update(request):
    form = CartItemForm(request.POST)
    if form.is_valid():
        try:
            session_cart.update_item(request, form.cleaned_data["product_id"], form.cleaned_data["quantity"])
        except ValidationError as error:
            messages.error(request, error.messages[0])
    else:
        messages.error(request, ERROR_MESSAGES["invalid_quantity"])
    return redirect("orders:cart")


@require_POST
@rate_limit("cart")
def cart_remove(request):
    form = CartRemoveForm(request.POST)
    if form.is_valid():
        session_cart.remove_item(request, form.cleaned_data["product_id"])
    return redirect("orders:cart")


@require_POST
@rate_limit("coupon")
def cart_coupon(request):
    form = CouponForm(request.POST)
    code = form.cleaned_data["code"].strip() if form.is_valid() else None
    if not code:
        request.session.pop(session_cart.COUPON_SESSION_KEY, None)
        messages.info(request, "Cupón quitado.")
        return redirect("orders:cart")
    try:
        quote_cart(session_cart.get_cart(request), code)
    except ValidationError as error:
        request.session.pop(session_cart.COUPON_SESSION_KEY, None)
        messages.error(request, _message_for(error))
    else:
        request.session[session_cart.COUPON_SESSION_KEY] = code
        messages.success(request, "Cupón aplicado.")
    return redirect("orders:cart")


@login_required
@require_http_methods(["GET", "POST"])
@rate_limit("checkout")
def checkout(request):
    if request.method == "POST":
        try:
            order = create_order_from_cart(
                request.user,
                session_cart.get_cart(request),
                request.session.get(session_cart.COUPON_SESSION_KEY),
                client_key=client_ip(request),
            )
        except ValidationError as error:
            messages.error(request, _message_for(error))
            return redirect("orders:checkout")
        session_cart.clear_cart(request)
        messages.success(request, "Pedido creado. Completá el pago antes de que venza la reserva.")
        return redirect("orders:order_detail", pk=order.pk)
    try:
        quote, coupon = _quote(request)
    except ValidationError as error:
        messages.error(request, _message_for(error))
        return redirect("orders:cart")
    if not quote["items"]:
        messages.info(request, ERROR_MESSAGES["empty_cart"])
        return redirect("orders:cart")
    return render(request, "orders/checkout.html", {"quote": quote, "coupon": coupon})


@login_required
@require_safe
def order_list(request):
    orders = Order.objects.filter(user=request.user)
    return render(request, "orders/order_list.html", {"orders": orders})


@login_required
@require_safe
def order_detail(request, pk):
    order = get_object_or_404(Order.objects.prefetch_related("items"), pk=pk, user=request.user)
    can_pay = order.status == Order.Status.PENDING and order.expires_at > timezone.now()
    return render(
        request,
        "orders/order_detail.html",
        {"order": order, "can_pay": can_pay, "payment_form": PaymentForm()},
    )


@login_required
@require_POST
def order_pay(request, pk):
    order = get_object_or_404(Order, pk=pk, user=request.user)
    form = PaymentForm(request.POST)
    if not form.is_valid():
        messages.error(request, ERROR_MESSAGES["payment_declined"])
        return redirect("orders:order_detail", pk=order.pk)
    try:
        confirm_payment(order.pk, form.cleaned_data["card_number"], user=request.user)
    except Order.DoesNotExist:
        raise Http404
    except ValidationError as error:
        messages.error(request, _message_for(error))
    else:
        messages.success(request, "¡Pago aprobado!")
    return redirect("orders:order_detail", pk=order.pk)
