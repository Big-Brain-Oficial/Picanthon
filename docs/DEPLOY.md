# Picanthon | Deploy y requisitos del backend

Guía de R3. Qué necesita el código para funcionar desplegado y cómo está configurado Railway. Los contratos y dueños siguen en AGENTS.md.

```
back/    proyecto Django: manage.py, config/, accounts/, catalog/, orders/
front/   templates/ y static/, que Django lee desde ahí
scripts/ arranque y comprobaciones de deploy
```

## R1 · Qué incorporar (rama feat/data)

Python 3.12, Django 6.1 y PostgreSQL. En Django 6 `CheckConstraint` usa `condition=`, no `check=`. Las dependencias las agrega R3: pedirlas, no editar requirements.txt.

### PR 1 · Solo modelos y migraciones

1. `accounts.User` con email único normalizado, `USERNAME_FIELD = "email"`, `REQUIRED_FIELDS = []`, sin `username` y con `shipping_address` de texto. Incluir un manager propio con `create_user` y `create_superuser`: sin él falla la creación del admin en Railway.
2. `catalog` con `Product` y `Review`. `orders` con `Coupon`, `Order` (id UUID) y `OrderItem`. Campos y restricciones según AGENTS.md.
3. Las tres migraciones iniciales, generadas con `AUTH_USER_MODEL = "accounts.User"` activo. Nadie ejecuta `migrate` antes. Avisar a R3 cuando exista `User`: agrega esa línea de back/config/settings.py en la misma rama.
4. `Product.image` como `ImageField(upload_to="products/")`, con tamaño máximo y solo JPEG, PNG o WebP. Sin SVG.

### PR 2 · Servicios, admin y semilla

5. `seed_products` crea los productos que falten y no modifica los existentes. Las imágenes fuente van livianas en back/catalog/seed_images/ y se guardan con `product.image.save(...)`. Incluye un cupón del 10 %.
6. admin.py con productos editables y pedidos de solo lectura.
7. `quote_cart`, `create_order_from_cart` y `confirm_payment` con las firmas de AGENTS.md.

### Reglas para que funcione desplegado

- Leer configuración desde `django.conf.settings`. Nunca `os.environ`, rutas locales ni claves en el código.
- No consultar la base al importar módulos ni en `AppConfig.ready()`.
- Guardar archivos solo con el storage de Django. El disco del contenedor se borra en cada deploy; persiste únicamente `MEDIA_ROOT`.
- Registrar con `logging`, sin emails, direcciones ni claves.

## F06 · Pago simulado

Sin proveedor externo, claves ni webhook. `confirm_payment(order_id, card_number)`:

1. Dentro de `transaction.atomic`, trae la orden con `select_for_update`.
2. Si ya está `paid`, la devuelve sin cambios.
3. Si la tarjeta, sin espacios, no es `4242424242424242`, lanza `ValidationError` y la orden sigue `pending`.
4. Si es válida, guarda `status = paid` y `payment_reference = "SIM-" + uuid4().hex`, y devuelve la orden.

El número de tarjeta no se guarda ni se registra.

## R2 · Qué necesita de config

- Aplicar `@login_rate_limit` de `config.security` a la vista de login. Plantilla opcional: front/templates/429.html.
- La CSP solo admite recursos propios: sin CDN, estilos inline, `style=""` ni scripts inline.
- Las imágenes se muestran con `{{ product.image.url }}`.
- `{% static %}` con un archivo inexistente da error 500 en producción. Pico.css va en front/static/ sin la línea `sourceMappingURL` si no se sube el mapa.

## Desarrollo local

```
docker run -d --name picanthon-db -p 5432:5432 -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=picanthon postgres:17
python -m venv .venv
pip install -r back/requirements.txt
cd back
python manage.py check
```

Con `DEBUG=True` (PowerShell: `$env:DEBUG = "True"`) el resto de las variables toma valores locales. Lista completa en .env.example.

## Railway

Railway no admite railway.toml en servicios nuevos. La configuración vive en la plataforma:

| Ajuste | Valor |
|---|---|
| URL | https://bigbrain-picanthon.up.railway.app |
| Origen | rama main, con Wait for CI |
| Build | Dockerfile |
| Healthcheck | /healthz |
| Pre-deploy | `python back/manage.py migrate --noinput`, recién con accounts.User en main |
| Arranque | scripts/start.sh, definido en el Dockerfile |
| Volumen | /data, con `MEDIA_ROOT=/data/media` |
| Réplicas | 1, por el volumen |
| Suspensión automática | activa: el plan Free no permite apagarla. La primera visita tras un rato sin uso demora más |

Si cambia el dominio, actualizar también `ALLOWED_HOSTS` (conservando healthcheck.railway.app) y `CSRF_TRUSTED_ORIGINS`.

Redis se conecta por red privada con `${{Redis.REDIS_URL}}`. Claves solo en el panel de Railway.

### IP del cliente

Los límites de intentos identifican al cliente por `X-Real-IP` (`config.security.client_ip`). Se toma el último valor y se valida como IP. Si falta o no es válido se usa `REMOTE_ADDR`, que detrás del proxy es compartido por todos.

- La [documentación de Railway](https://docs.railway.com/networking/public-networking/specs-and-limits) indica que `X-Real-IP` identifica la IP del cliente, pero no aclara qué pasa si el cliente envía la suya.
- En el [foro de Railway](https://station.railway.com/questions/official-x-real-ip-trust-guarantees-for-baaf8ac9) (01/11/2026), la cuenta "Railway" respondió que el borde la reemplaza, sin conservar ni agregar el valor enviado. No es una garantía formal y no lo probamos en producción.
- Vale solo para el tráfico que entra por el dominio público. La red privada y un TCP Proxy no pasan por el borde: no crear un TCP Proxy hacia este servicio.

## Base de datos en Supabase

Proyecto `picanthon`, PostgreSQL 17, región us-west-1, plan gratuito. Supabase se usa solo como PostgreSQL: sin su Auth, Storage ni API.

- Django entra con el rol `picanthon_app`, nunca con `postgres`. `DATABASE_URL` es la cadena **Session pooler** (puerto 5432) del botón Connect, con usuario `picanthon_app.<ref del proyecto>` y terminada en `?sslmode=require`. La conexión directa usa IPv6 y el modo transacción (6543) no sirve con las conexiones persistentes de Django.
- El esquema lo crean solo las migraciones de Django. No crear tablas desde el panel.
- Toda tabla nueva de `public` nace con RLS activo. Detalle en SECURITY.md.
- La API REST pública no tiene permisos sobre las tablas de `public` que crea Django, y además se desactiva en Integrations, Data API. No volver a otorgar permisos a `anon` ni `authenticated`.
- El plan gratuito pausa el proyecto tras una semana con poca actividad. Se reanuda desde el panel.
- Las pruebas y el desarrollo usan PostgreSQL local. Nunca apuntar `manage.py test` a Supabase.

Primera carga de datos: definir `BOOTSTRAP_DATA=1` y las variables `DJANGO_SUPERUSER_*`, desplegar, comprobar los diez productos, volver a `0` y borrar las credenciales.

Comprobación posterior a cada deploy:

1. En Railway, abrir el servicio, pestaña Deployments, y comprobar que el commit del deployment activo sea el SHA esperado de `main`. `/healthz` ya no lo informa.
2. `sh scripts/check.sh https://bigbrain-picanthon.up.railway.app`
