from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_safe

from catalog.forms import ReviewForm
from catalog.models import Product
from catalog.services import publish_review
from config.security import client_ip, rate_limit
from orders.forms import CartItemForm
from orders.services import release_expired_orders_throttled

MAX_QUERY_LENGTH = 100
MAX_REVIEWS_SHOWN = 50
INVALID_REVIEW = "La reseña no puede estar vacía ni superar el máximo de caracteres."
REVIEW_ERRORS = {
    "review_quota_reached": "Esta conexión ya alcanzó el límite de 5 reseñas para este producto.",
    "duplicate_review": "Ya publicaste una reseña de este producto.",
    "invalid_review": INVALID_REVIEW,
}


def clean_search_query(raw):
    """Keep printable characters only: PostgreSQL rejects NUL bytes (500 otherwise)."""
    printable = "".join(char for char in raw[: MAX_QUERY_LENGTH * 4] if char.isprintable())
    return printable.strip()[:MAX_QUERY_LENGTH]


@require_safe
def product_list(request):
    release_expired_orders_throttled()
    query = clean_search_query(request.GET.get("q", ""))
    products = Product.objects.all()
    if query:
        products = products.filter(name__icontains=query)
    return render(request, "catalog/product_list.html", {"products": products, "query": query})


@require_safe
def product_detail(request, pk):
    release_expired_orders_throttled()
    product = get_object_or_404(Product, pk=pk)
    context = {
        "product": product,
        "reviews": product.reviews.select_related("user")[:MAX_REVIEWS_SHOWN],
        "review_form": ReviewForm(),
        "cart_form": CartItemForm(initial={"product_id": product.pk, "quantity": 1}),
    }
    return render(request, "catalog/product_detail.html", context)


@login_required
@require_POST
@rate_limit("review")
def add_review(request, pk):
    product = get_object_or_404(Product, pk=pk)
    form = ReviewForm(request.POST)
    if not form.is_valid():
        messages.error(request, INVALID_REVIEW)
    else:
        try:
            publish_review(request.user, product, form.cleaned_data["text"], client_key=client_ip(request))
        except ValidationError as error:
            code = getattr(error, "code", None)
            messages.error(request, REVIEW_ERRORS.get(code, "No se pudo publicar la reseña."))
        else:
            messages.success(request, "Reseña publicada.")
    return redirect("catalog:product_detail", pk=product.pk)
