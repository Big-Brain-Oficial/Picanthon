from django import forms
from django.contrib import admin, messages
from django.db import transaction

from .models import Product, Review


class ProductAdminForm(forms.ModelForm):
    # Stock shown when the form was opened: the edit applies a difference, so
    # units sold by checkouts meanwhile are never overwritten (CWE-362).
    stock_seen = forms.IntegerField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = Product
        fields = ("name", "price", "stock", "image")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["stock_seen"].initial = self.instance.stock


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    form = ProductAdminForm
    list_display = ("name", "price", "stock")
    search_fields = ("name",)
    ordering = ("name",)

    def save_model(self, request, obj, form, change):
        seen = form.cleaned_data.get("stock_seen")
        if not change or seen is None:
            return super().save_model(request, obj, form, change)
        with transaction.atomic():
            # Same row lock checkout takes: no sale can slip in between.
            current = Product.objects.select_for_update().get(pk=obj.pk)
            target = current.stock + (form.cleaned_data["stock"] - seen)
            obj.stock = max(target, 0)
            obj.save()
        if current.stock != seen:
            self.message_user(
                request,
                f"El stock cambió mientras editabas ({seen} → {current.stock}). "
                f"Se aplicó tu diferencia: queda en {obj.stock}.",
                messages.WARNING,
            )


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    """Staff can read and remove reviews, never author or rewrite them."""

    list_display = ("product", "user", "created_at")
    list_select_related = ("product", "user")
    readonly_fields = ("product", "user", "text", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
