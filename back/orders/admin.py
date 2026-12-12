from django.contrib import admin, messages

from .models import Coupon, Order, OrderItem
from .services import cancel_pending_orders


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    can_delete = False
    fields = ("product_name", "quantity", "unit_price")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    """Orders are read-only in the admin: totals and payment state come from services."""

    list_display = ("id", "user", "status", "total", "created_at", "expires_at")
    list_filter = ("status",)
    list_select_related = ("user",)
    search_fields = ("id", "user__email")
    inlines = [OrderItemInline]
    actions = ["cancel_selected_pending_orders"]

    def has_add_permission(self, request):
        return False

    def has_cancel_permission(self, request):
        # Orders stay read-only; cancelling only goes through the service.
        return request.user.has_perm("orders.change_order")

    @admin.action(description="Cancelar pedidos pendientes y devolver stock", permissions=["cancel"])
    def cancel_selected_pending_orders(self, request, queryset):
        cancelled = cancel_pending_orders(queryset.values_list("pk", flat=True))
        self.message_user(
            request,
            f"Pedidos cancelados: {cancelled}. Los pagados o ya cancelados no cambian.",
            messages.SUCCESS,
        )

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Coupon)
class CouponAdmin(admin.ModelAdmin):
    list_display = ("code", "discount_percent", "active")
    list_filter = ("active",)
    search_fields = ("code",)
