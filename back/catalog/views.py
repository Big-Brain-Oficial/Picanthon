from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_safe

from catalog.forms import ReviewForm
from catalog.models import Product
from orders.forms import CartItemForm
from config.security import rate_limit
from orders.services import release_expired_orders_throttled

MAX_QUERY_LENGTH = 100
MAX_REVIEWS_SHOWN = 50


@require_safe
def product_list(request):
    release_expired_orders_throttled()
    query = request.GET.get("q", "").strip()[:MAX_QUERY_LENGTH]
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
    if form.is_valid():
        review = form.save(commit=False)
        review.product = product
        review.user = request.user
        review.save()
        messages.success(request, "Reseña publicada.")
    else:
        messages.error(request, "La reseña no puede estar vacía ni superar el máximo de caracteres.")
    return redirect("catalog:product_detail", pk=product.pk)
