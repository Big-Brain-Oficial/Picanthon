from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from django.views.static import serve


@never_cache
@require_safe
def healthz(request):
    return JsonResponse({"status": "ok", "version": settings.APP_VERSION})


@require_safe
def media(request, path):
    """Sirve imágenes subidas desde el volumen. Sin listado de directorios."""
    return serve(request, path, document_root=settings.MEDIA_ROOT)
