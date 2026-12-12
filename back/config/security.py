"""Controles compartidos. R2 aplica login_rate_limit a la vista de login."""

import hashlib
import logging
from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse
from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string

WINDOW_SECONDS = 60

logger = logging.getLogger(__name__)


def client_ip(request):
    """IP del cliente. X-Real-IP solo es confiable detrás del proxy de Railway."""
    if settings.BEHIND_PROXY:
        forwarded = request.META.get("HTTP_X_REAL_IP", "").strip()
        if forwarded:
            return forwarded
    return request.META.get("REMOTE_ADDR", "")


def _hit(scope, value, window=WINDOW_SECONDS):
    """Suma un intento y devuelve el total de la ventana. No guarda datos en claro."""
    digest = hashlib.sha256(value.encode()).hexdigest()
    key = f"rl:{scope}:{window}:{digest}"
    if cache.add(key, 1, timeout=window):
        return 1
    try:
        return cache.incr(key)
    except ValueError:  # La ventana venció entre add e incr.
        cache.set(key, 1, timeout=window)
        return 1


def _too_many_requests(request, retry_after=WINDOW_SECONDS):
    try:
        body = render_to_string("429.html", request=request)
        content_type = "text/html; charset=utf-8"
    except TemplateDoesNotExist:
        body = "Demasiados intentos. Esperá un minuto y volvé a probar."
        content_type = "text/plain; charset=utf-8"
    response = HttpResponse(body, status=429, content_type=content_type)
    response["Retry-After"] = str(retry_after)
    return response


def login_rate_limit(view):
    """Limita los POST de login por IP y por IP+cuenta. Responde 429 al superarlo.

    La cuenta se lee de `username` (AuthenticationForm) y de `email`. Se cuentan
    ambos campos para que agregar uno falso no esquive el límite.
    """

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.method == "POST":
            ip = client_ip(request)
            blocked = _hit("ip", ip) > settings.LOGIN_RATE_LIMIT_IP
            for field in ("username", "email"):
                account = request.POST.get(field, "").strip().lower()
                if account:
                    hits = _hit("account", f"{field}|{ip}|{account}")
                    blocked = blocked or hits > settings.LOGIN_RATE_LIMIT_ACCOUNT
                    # Sin IP: repartir intentos entre muchas IPs no esquiva el límite.
                    global_hits = _hit(
                        "account-global", f"{field}|{account}", settings.LOGIN_RATE_LIMIT_ACCOUNT_WINDOW
                    )
                    blocked = blocked or global_hits > settings.LOGIN_RATE_LIMIT_ACCOUNT_GLOBAL
            if blocked:
                # Sin la cuenta: los logs no llevan datos de clientes.
                logger.warning("Login bloqueado por límite de intentos. IP %s", ip)
                return _too_many_requests(request)
        return view(request, *args, **kwargs)

    return wrapper


def rate_limit(name):
    """Limita los POST de una acción por IP y, con sesión, por usuario.

    Los límites salen de settings.RATE_LIMITS[name] = (intentos, ventana en segundos).
    Responde 429 al superarlo, sin ejecutar la vista.
    """

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method == "POST":
                limit, window = settings.RATE_LIMITS[name]
                ip = client_ip(request)
                blocked = _hit(f"{name}:ip", ip, window) > limit
                user = getattr(request, "user", None)
                if user is not None and user.is_authenticated:
                    blocked = _hit(f"{name}:user", str(user.pk), window) > limit or blocked
                if blocked:
                    logger.warning("Acción %s bloqueada por límite de intentos. IP %s", name, ip)
                    return _too_many_requests(request, retry_after=window)
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
