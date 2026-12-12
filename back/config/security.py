"""Controles compartidos: límites de intentos, login y cookie de dispositivo."""

import hashlib
import ipaddress
import logging
import threading
from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse
from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string

WINDOW_SECONDS = 60

logger = logging.getLogger(__name__)


def client_ip(request):
    """Clave de cliente para los límites: la IP real, con IPv6 agrupado por /64.

    Detrás del proxy de Railway se toma el último valor de X-Real-IP (el que agrega
    el proxy) y se valida. Si no es una IP, se usa REMOTE_ADDR. Una conexión IPv6
    recibe un /64 entero: contar por dirección dejaría rotar sin límite.
    """
    raw = ""
    if settings.BEHIND_PROXY:
        raw = request.META.get("HTTP_X_REAL_IP", "").split(",")[-1].strip()
    try:
        address = ipaddress.ip_address(raw)
    except ValueError:
        try:
            address = ipaddress.ip_address(request.META.get("REMOTE_ADDR", "").strip())
        except ValueError:
            return "unknown"
    if address.version == 6:
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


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


# --- Procesamiento de contraseñas ------------------------------------------
# PBKDF2 cuesta más de un segundo de CPU por intento. Un tope por proceso evita
# que una ráfaga de logins o registros deje sin hilos al resto del sitio.
_AUTH_SLOTS = threading.BoundedSemaphore(settings.AUTH_HASH_CONCURRENCY)


def limit_auth_concurrency(view):
    """Responde 429 al instante si ya hay demasiados POST procesando contraseñas."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.method != "POST":
            return view(request, *args, **kwargs)
        if not _AUTH_SLOTS.acquire(blocking=False):
            logger.warning("Autenticación saturada: POST rechazado")
            return _too_many_requests(request, retry_after=5)
        try:
            return view(request, *args, **kwargs)
        finally:
            _AUTH_SLOTS.release()

    return wrapper


# --- Cookie de dispositivo (OWASP: device cookies) -------------------------
# Tras un login correcto, el navegador recibe una cookie firmada con las cuentas
# que ya entraron desde ahí. Esos intentos no quedan bloqueados por fallos ajenos:
# conocer el email no alcanza para bloquear al admin. El resto sigue limitado.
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
    digests = [d for d in _trusted_digests(request) if d != _account_digest(account)]
    digests = [_account_digest(account)] + digests[: MAX_TRUSTED_ACCOUNTS - 1]
    response.set_signed_cookie(
        DEVICE_COOKIE,
        ",".join(digests),
        salt=DEVICE_SALT,
        max_age=DEVICE_MAX_AGE,
        secure=settings.SESSION_COOKIE_SECURE,
        httponly=True,
        samesite="Lax",
    )


def _submitted_accounts(request):
    accounts = []
    for field in ("username", "email"):
        account = request.POST.get(field, "").strip().lower()
        if account and account not in accounts:
            accounts.append(account)
    return accounts


def _key(scope, value, window=WINDOW_SECONDS):
    digest = hashlib.sha256(value.encode()).hexdigest()
    return f"rl:{scope}:{window}:{digest}"


def login_rate_limit_for(surface):
    """Límite de login para una superficie con nombre propio ("customer", "admin").

    Cada superficie tiene contadores propios: los intentos contra una no consumen
    el cupo de la otra (FaradAI #8-#12). Por IP y por IP+cuenta, se cuentan antes
    de ejecutar la vista y un login correcto descuenta su intento y limpia los
    fallos de esa cuenta. Al superar el límite responde 429 sin procesar la
    contraseña. Un navegador con cookie de dispositivo para esa cuenta no queda
    bloqueado por fallos de otros.
    """
    if not surface:
        raise ValueError("login_rate_limit_for requiere una superficie")

    def decorator(view):
        guarded = limit_auth_concurrency(view)

        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method != "POST":
                return view(request, *args, **kwargs)
            ip = client_ip(request)
            accounts = _submitted_accounts(request)
            trusted = set(_trusted_digests(request))
            if accounts and all(_account_digest(a) in trusted for a in accounts):
                response = guarded(request, *args, **kwargs)
                if _logged_in_as(request, response, accounts):
                    _remember_device(response, request, request.user.get_username().lower())
                return response

            ip_scope = f"login:{surface}:ip"
            account_scope = f"login:{surface}:account"
            blocked = _hit(ip_scope, ip) > settings.LOGIN_RATE_LIMIT_IP
            for account in accounts:
                hits = _hit(account_scope, f"{ip}|{account}")
                blocked = blocked or hits > settings.LOGIN_RATE_LIMIT_ACCOUNT
            if blocked:
                # Sin la cuenta: los logs no llevan datos de clientes.
                logger.warning("Login %s bloqueado por límite de intentos. IP %s", surface, ip)
                return _too_many_requests(request)

            response = guarded(request, *args, **kwargs)
            if _logged_in_as(request, response, accounts):
                for account in accounts:
                    cache.delete(_key(account_scope, f"{ip}|{account}"))
                try:
                    cache.decr(_key(ip_scope, ip))
                except ValueError:
                    pass
                _remember_device(response, request, request.user.get_username().lower())
            return response

        return wrapper

    return decorator


def _logged_in_as(request, response, accounts):
    """Éxito real: redirección y sesión iniciada con la cuenta enviada."""
    user = getattr(request, "user", None)
    return (
        response.status_code in (301, 302)
        and user is not None
        and user.is_authenticated
        and user.get_username().lower() in accounts
    )


# Las vistas de clientes usan este nombre; el admin usa login_rate_limit_for("admin").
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
