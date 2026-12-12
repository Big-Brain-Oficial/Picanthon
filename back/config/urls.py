from django.contrib import admin
from django.urls import include, path

from config import views
from config.security import login_rate_limit_for

# El panel tiene su propio login y contadores propios: los intentos contra el
# login de clientes no consumen su cupo (FaradAI #8-#12).
admin.site.login = login_rate_limit_for("admin")(admin.site.login)

urlpatterns = [
    path("healthz", views.healthz, name="healthz"),
    path("media/<path:path>", views.media, name="media"),
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("", include("catalog.urls")),
    path("", include("orders.urls")),
]
