from django.conf import settings


def permissions_policy(get_response):
    """Desactiva en el navegador las funciones que la tienda no usa."""

    def middleware(request):
        response = get_response(request)
        response["Permissions-Policy"] = settings.PERMISSIONS_POLICY
        return response

    return middleware
