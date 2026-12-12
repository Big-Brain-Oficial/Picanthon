"""Controles compartidos. R2 aplica login_rate_limit a la vista de login."""

import hashlib
import ipaddress
import logging
from functools import wraps

from django.conf import settings
from django.contrib.auth.signals import user_logged_in
from django.core.cache import cache
from django.dispatch import receiver
from django.http import HttpResponse
from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string

WINDOW_SECONDS = 60

logger = logging.getLogger(__name__)


def client_ip(request):
    """IP del cliente. X-Real-IP solo es confiable detrás del proxy de Railway.

    Si llegan varios valores vale el último, que es el que agrega el proxy. Un valor
    que no es una IP se descarta: no puede usarse para estrenar contadores.
    """
    if settings.BEHIND_PROXY:
        forwarded = request.META.get("HTTP_X_REAL_IP", "").rpartition(",")[2].strip()
        try:
            return str(ipaddress.ip_address(forwarded))
        except ValueError:
            pass
    return request.META.get("REMOTE_ADDR", "")


def _key(scope, value, window=WINDOW_SECONDS):
    digest = hashlib.sha256(value.encode()).hexdigest()
    return f"rl:{scope}:{window}:{digest}"


def _hit(scope, value, window=WINDOW_SECONDS):
    """Suma un intento y devuelve el total de la ventana. No guarda datos en claro."""
    key = _key(scope, value, window)
    if cache.add(key, 1, timeout=window):
        return 1
    try:
        return cache.incr(key)
    except ValueError:  # La ventana venció entre add e incr.
        cache.set(key, 1, timeout=window)
        return 1


def _forgive(scope, value):
    """Resta un intento ya contado, sin mover el vencimiento de la ventana."""
    try:
        cache.decr(_key(scope, value))
    except ValueError:  # La ventana venció: no queda nada que restar.
        pass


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


@receiver(user_logged_in)
def _remember_login(sender, request, user, **kwargs):
    """Marca la solicitud que acertó la contraseña. Tener sesión abierta no alcanza."""
    if request is not None:
        request.login_user = user


def login_rate_limit_for(surface):
    """Limita los POST de un login por IP y por IP+cuenta. Responde 429 al superarlo.

    `surface` es obligatorio y forma parte de cada clave: dos pantallas de login
    nunca comparten contadores, y los intentos en una no bloquean la otra.

    La cuenta se lee de `username` (AuthenticationForm) y de `email`. Se cuentan
    ambos campos para que agregar uno falso no esquive el límite. Un ingreso correcto
    no suma a la IP y limpia el contador de esa IP+cuenta.
    """
    ip_scope = f"login:{surface}:ip"
    account_scope = f"login:{surface}:account"

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method != "POST":
                return view(request, *args, **kwargs)
            ip = client_ip(request)
            # Se cuenta antes de autenticar: una ráfaga simultánea no pasa el límite.
            blocked = _hit(ip_scope, ip) > settings.LOGIN_RATE_LIMIT_IP
            attempts = {}
            for field in ("username", "email"):
                account = request.POST.get(field, "").strip().lower()
                if account:
                    attempts[f"{field}|{ip}|{account}"] = account
            for value in attempts:
                hits = _hit(account_scope, value)
                blocked = blocked or hits > settings.LOGIN_RATE_LIMIT_ACCOUNT
            if blocked:
                # Sin la cuenta: los logs no llevan datos de clientes.
                logger.warning(
                    "Login %s bloqueado por límite de intentos. IP %s", surface, ip
                )
                return _too_many_requests(request)
            response = view(request, *args, **kwargs)
            user = getattr(request, "login_user", None)
            if user is not None:
                _forgive(ip_scope, ip)
                for value, account in attempts.items():
                    if account == user.get_username().lower():
                        cache.delete(_key(account_scope, value))
            return response

        return wrapper

    return decorator


# Login de clientes. Cualquier otra pantalla usa login_rate_limit_for con su nombre.
login_rate_limit = login_rate_limit_for("customer")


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
