"""Controles compartidos: límites de intentos, login y cookie de dispositivo."""

import hashlib
import ipaddress
import logging
import threading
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
            return _client_key(ipaddress.ip_address(forwarded))
        except ValueError:
            pass
    remote = request.META.get("REMOTE_ADDR", "")
    try:
        return _client_key(ipaddress.ip_address(remote))
    except ValueError:
        return remote


def _client_key(address):
    """IPv6 se agrupa por /64: una conexión recibe el bloque entero y rotar
    direcciones dentro de él no puede estrenar contadores."""
    if address.version == 6:
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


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


# --- Procesamiento de contraseñas ------------------------------------------
# PBKDF2 cuesta más de un segundo de CPU por intento. Un tope por proceso evita
# que una ráfaga de logins o registros deje sin hilos al resto del sitio (#5-#7).
# Cada superficie tiene su propio cupo: inundar el login de clientes no deja sin
# lugar al admin. Los navegadores con cookie de dispositivo tienen un lugar
# reservado que nadie sin una contraseña válida puede ocupar.
_AUTH_POOLS = {
    name: threading.BoundedSemaphore(settings.AUTH_HASH_CONCURRENCY)
    for name in ("customer", "admin", "register")
}
_AUTH_POOLS["trusted"] = threading.BoundedSemaphore(1)


def _auth_pool(name):
    return _AUTH_POOLS.setdefault(name, threading.BoundedSemaphore(settings.AUTH_HASH_CONCURRENCY))


def _run_with_auth_slot(pool, view, request, *args, **kwargs):
    """Ejecuta la vista con un lugar del cupo, o devuelve None si está lleno."""
    slots = _auth_pool(pool)
    if not slots.acquire(blocking=False):
        logger.warning("Autenticación %s saturada: POST rechazado", pool)
        return None
    try:
        return view(request, *args, **kwargs)
    finally:
        slots.release()


def limit_auth_concurrency_for(pool):
    """Responde 429 al instante si el cupo `pool` ya está procesando contraseñas."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method != "POST":
                return view(request, *args, **kwargs)
            response = _run_with_auth_slot(pool, view, request, *args, **kwargs)
            return response if response is not None else _too_many_requests(request, retry_after=5)

        return wrapper

    return decorator


# Registro de clientes. El login aplica su propio cupo en login_rate_limit_for.
limit_auth_concurrency = limit_auth_concurrency_for("register")


# --- Cookie de dispositivo (OWASP: device cookies) -------------------------
# Tras un login correcto, el navegador recibe una cookie firmada con las cuentas
# que ya entraron desde ahí. Esos intentos no quedan bloqueados por fallos ajenos:
# conocer el email no alcanza para dejar al admin afuera, ni desde su misma red.
DEVICE_COOKIE = "device_trust"
DEVICE_SALT = "config.security.device-trust"
DEVICE_MAX_AGE = 30 * 24 * 60 * 60
MAX_TRUSTED_ACCOUNTS = 5


def _account_digest(account):
    return hashlib.sha256(account.encode()).hexdigest()[:32]


def _trusted_digests(request):
    raw = request.get_signed_cookie(
        DEVICE_COOKIE, default="", salt=DEVICE_SALT, max_age=DEVICE_MAX_AGE
    )
    return [digest for digest in raw.split(",") if digest][:MAX_TRUSTED_ACCOUNTS]


def _remember_device(response, request, account):
    digest = _account_digest(account)
    others = [d for d in _trusted_digests(request) if d != digest]
    response.set_signed_cookie(
        DEVICE_COOKIE,
        ",".join([digest] + others[: MAX_TRUSTED_ACCOUNTS - 1]),
        salt=DEVICE_SALT,
        max_age=DEVICE_MAX_AGE,
        secure=settings.SESSION_COOKIE_SECURE,
        httponly=True,
        samesite="Lax",
    )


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

    Un navegador con cookie de dispositivo para todas las cuentas enviadas no queda
    bloqueado por fallos ajenos. Los POST que llegan a la vista pasan por el tope de
    contraseñas procesándose a la vez.
    """
    if not surface:
        raise ValueError("login_rate_limit_for requiere una superficie")
    ip_scope = f"login:{surface}:ip"
    account_scope = f"login:{surface}:account"

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method != "POST":
                return view(request, *args, **kwargs)
            ip = client_ip(request)
            attempts = {}
            for field in ("username", "email"):
                account = request.POST.get(field, "").strip().lower()
                if account:
                    attempts[f"{field}|{ip}|{account}"] = account
            trusted = set(_trusted_digests(request))
            if attempts and all(_account_digest(a) in trusted for a in attempts.values()):
                response = _run_with_auth_slot("trusted", view, request, *args, **kwargs)
                if response is None:
                    response = _run_with_auth_slot(surface, view, request, *args, **kwargs)
                if response is None:
                    return _too_many_requests(request, retry_after=5)
                user = getattr(request, "login_user", None)
                if user is not None:
                    _remember_device(response, request, user.get_username().lower())
                return response
            # Se cuenta antes de autenticar: una ráfaga simultánea no pasa el límite.
            blocked = _hit(ip_scope, ip) > settings.LOGIN_RATE_LIMIT_IP
            for value in attempts:
                hits = _hit(account_scope, value)
                blocked = blocked or hits > settings.LOGIN_RATE_LIMIT_ACCOUNT
            if blocked:
                # Sin la cuenta: los logs no llevan datos de clientes.
                logger.warning(
                    "Login %s bloqueado por límite de intentos. IP %s", surface, ip
                )
                return _too_many_requests(request)
            response = _run_with_auth_slot(surface, view, request, *args, **kwargs)
            if response is None:
                # Rechazado por saturación, sin probar la contraseña: no cuenta como intento.
                _forgive(ip_scope, ip)
                for value in attempts:
                    _forgive(account_scope, value)
                return _too_many_requests(request, retry_after=5)
            user = getattr(request, "login_user", None)
            if user is not None:
                _forgive(ip_scope, ip)
                for value, account in attempts.items():
                    if account == user.get_username().lower():
                        cache.delete(_key(account_scope, value))
                _remember_device(response, request, user.get_username().lower())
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
