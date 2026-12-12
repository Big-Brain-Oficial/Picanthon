"""Configuración única. Todo valor que cambia por entorno sale de variables."""

import os
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP

BASE_DIR = Path(__file__).resolve().parent.parent


def env_list(name, default=""):
    return [v.strip() for v in os.environ.get(name, default).split(",") if v.strip()]


# Apagado salvo pedido explícito. Solo el desarrollo local admite valores por defecto.
DEBUG = os.environ.get("DEBUG", "").strip().lower() in {"1", "true", "yes"}


def env_required(name, dev_default):
    value = os.environ.get(name, "").strip()
    if value:
        return value
    if DEBUG:
        return dev_default
    raise ImproperlyConfigured(f"Falta la variable de entorno {name}.")


SECRET_KEY = env_required("SECRET_KEY", "solo-para-desarrollo-local")
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1" if DEBUG else "")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")
SITE_URL = env_required("SITE_URL", "http://localhost:8000").rstrip("/")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts",
    "catalog",
    "orders",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --- Datos -----------------------------------------------------------------

DATABASES = {
    "default": dj_database_url.parse(
        env_required(
            "DATABASE_URL",
            "postgres://postgres:postgres@localhost:5432/picanthon",
        ),
        conn_max_age=60,
        conn_health_checks=True,
    )
}

REDIS_URL = env_required("REDIS_URL", "")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
        }
    }
else:
    CACHES = {
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
    }

# --- Identidad -------------------------------------------------------------

# PENDIENTE: activar junto con la primera migración de accounts.User (PR de R1).
# No ejecutar migrate antes de eso.
# AUTH_USER_MODEL = "accounts.User"

LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{name}"}
    for name in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]

# Intentos de login por minuto. Ver config.security.login_rate_limit.
LOGIN_RATE_LIMIT_ACCOUNT = 5
LOGIN_RATE_LIMIT_IP = 30

# --- Idioma y hora ---------------------------------------------------------

LANGUAGE_CODE = "es-ar"
TIME_ZONE = "America/Argentina/Buenos_Aires"
USE_I18N = True
USE_TZ = True

# --- Archivos --------------------------------------------------------------

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
WHITENOISE_ALLOW_ALL_ORIGINS = False

MEDIA_URL = "/media/"
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT") or BASE_DIR / "media")

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        )
    },
}

# --- Pagos (los consume orders.services) -----------------------------------

PAYMENT_API_KEY = os.environ.get("PAYMENT_API_KEY", "")
PAYMENT_SANDBOX_URL = os.environ.get(
    "PAYMENT_SANDBOX_URL", "https://api.stripe.com"
).rstrip("/")
PAYMENT_CURRENCY = os.environ.get("PAYMENT_CURRENCY", "ars").lower()
# Origen de la página de pago: el navegador es redirigido ahí tras un POST.
PAYMENT_CHECKOUT_ORIGIN = os.environ.get(
    "PAYMENT_CHECKOUT_ORIGIN", "https://checkout.stripe.com"
).rstrip("/")

# --- Seguridad HTTP --------------------------------------------------------

# Railway termina TLS y fija X-Forwarded-Proto y X-Real-IP en cada solicitud.
BEHIND_PROXY = not DEBUG
if BEHIND_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

SECURE_SSL_REDIRECT = not DEBUG
# El healthcheck interno llega por HTTP y necesita un 200 directo.
SECURE_REDIRECT_EXEMPT = [r"^healthz$"]
SECURE_HSTS_SECONDS = 0 if DEBUG else 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

SESSION_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
# Lax: la vuelta desde la pasarela es una navegación GET y conserva la sesión.
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SAMESITE = "Lax"

SECURE_CSP = {
    "default-src": [CSP.SELF],
    # data: hace falta para los íconos que Pico.css trae embebidos.
    "img-src": [CSP.SELF, "data:"],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
    # Chrome aplica form-action también a la redirección posterior al POST.
    "form-action": [CSP.SELF, PAYMENT_CHECKOUT_ORIGIN],
}

# --- Versión y logs --------------------------------------------------------

APP_VERSION = os.environ.get("RAILWAY_GIT_COMMIT_SHA", "local")[:12]

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "simple"}
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        # Sin esto, con DEBUG apagado los errores 500 no llegan a la consola.
        "django": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}
