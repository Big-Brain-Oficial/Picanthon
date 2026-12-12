from django.contrib import admin
from django.urls import include, path

from config import views
from config.security import login_rate_limit

# El panel tiene su propio login: lleva el mismo límite que el de clientes.
admin.site.login = login_rate_limit(admin.site.login)

urlpatterns = [
    path("healthz", views.healthz, name="healthz"),
    path("media/<path:path>", views.media, name="media"),
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("", include("catalog.urls")),
    path("", include("orders.urls")),
]
