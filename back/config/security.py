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


def _hit(scope, value):
    """Suma un intento y devuelve el total de la ventana. No guarda datos en claro."""
    digest = hashlib.sha256(value.encode()).hexdigest()
    key = f"login:{scope}:{digest}"
    if cache.add(key, 1, timeout=WINDOW_SECONDS):
        return 1
    try:
        return cache.incr(key)
    except ValueError:  # La ventana venció entre add e incr.
        cache.set(key, 1, timeout=WINDOW_SECONDS)
        return 1


def _too_many_requests(request):
    try:
        body = render_to_string("429.html", request=request)
        content_type = "text/html; charset=utf-8"
    except TemplateDoesNotExist:
        body = "Demasiados intentos. Esperá un minuto y volvé a probar."
        content_type = "text/plain; charset=utf-8"
    response = HttpResponse(body, status=429, content_type=content_type)
    response["Retry-After"] = str(WINDOW_SECONDS)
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
            if blocked:
                # Sin la cuenta: los logs no llevan datos de clientes.
                logger.warning("Login bloqueado por límite de intentos. IP %s", ip)
                return _too_many_requests(request)
        return view(request, *args, **kwargs)

    return wrapper
