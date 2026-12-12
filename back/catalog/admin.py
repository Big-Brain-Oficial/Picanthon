from django.contrib import admin

from .models import Product, Review


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "price", "stock")
    search_fields = ("name",)
    ordering = ("name",)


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
