from django.contrib import admin
from django.urls import include, path

from config import views
from config.security import login_rate_limit_for

# Mismo límite que el login de clientes, con contadores propios: los intentos
# contra la tienda no pueden dejar al personal fuera del panel.
admin.site.login = login_rate_limit_for("admin")(admin.site.login)

urlpatterns = [
    path("healthz", views.healthz, name="healthz"),
    path("media/<path:path>", views.media, name="media"),
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("", include("catalog.urls")),
    path("", include("orders.urls")),
]
