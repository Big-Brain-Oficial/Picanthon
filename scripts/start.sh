#!/bin/sh
# Arranque en Railway. El volumen no existe en pre-deploy: lo que toca imágenes va acá.
set -eu

cd "$(dirname "$0")/../back"

export HOME=/tmp
export MEDIA_ROOT="${MEDIA_ROOT:-/data/media}"
mkdir -p "$MEDIA_ROOT"
chown -R app:app "$MEDIA_ROOT"

as_app="setpriv --reuid=app --regid=app --init-groups --no-new-privs"

if [ "${BOOTSTRAP_DATA:-0}" = "1" ]; then
    $as_app python manage.py seed_products
    # Falla si el admin ya existe. Se informa y se sigue arrancando.
    $as_app python manage.py createsuperuser --noinput \
        || echo "createsuperuser no creó un admin: revisar el mensaje anterior."
fi

# Las credenciales iniciales no deben quedar en el entorno del servidor web.
unset DJANGO_SUPERUSER_EMAIL DJANGO_SUPERUSER_PASSWORD

exec $as_app gunicorn config.wsgi:application
