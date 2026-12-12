# Picanthon | Arquitectura y seguridad

Monolito Django organizado por dominio y por capas, con renderizado en el servidor y PostgreSQL. La regla que ordena todo: **el servidor es la única fuente de verdad**. Ningún importe, propietario, rol ni estado llega desde el navegador. Cada regla crítica se aplica en más de una capa, así que si una falla, la siguiente la frena.

Contratos y dueños: [AGENTS.md](../AGENTS.md). Recorridos: [SPEC.md](SPEC.md). Deploy: [DEPLOY.md](DEPLOY.md).

## En una mirada

| Pregunta | Respuesta |
|---|---|
| Tipo | Monolito modular (una app Django por dominio) con *service layer* |
| Dominios | `accounts` identidad y perfil · `catalog` productos y reseñas · `orders` carrito, cupón, pedidos y pago |
| Interfaz | Plantillas de Django en `front/`, sin JavaScript propio ni recursos externos (CSP `'self'`) |
| Datos | PostgreSQL 18. Las invariantes de negocio son `CHECK` y `UNIQUE` en la base |
| Pago | Pasarela simulada propia (F06). No hay terceros ni secretos de pago |
| Despliegue | Una réplica en Railway, Gunicorn detrás del proxy TLS, volumen para imágenes |

## Capas y regla de dependencias

```
Navegador ──HTTP──► Presentación  views.py · forms.py · urls.py · cart.py · front/   (R2)
                        │  solo llama a services y lee modelos del usuario de la sesión
                        ▼
                    Servicios     services.py: precios, cupón, checkout, pago          (R1)
                        │  no conoce HTTP ni request; lanza ValidationError
                        ▼
                    Modelo        models.py + migraciones: CHECK / UNIQUE / FK          (R1)
                        │
                        ▼
                    PostgreSQL

Plataforma transversal: config/ (settings, security, cabeceras, rate limit), Dockerfile, CI   (R3)
```

Reglas:

1. Las vistas **no calculan dinero ni cambian estados**: llaman a `orders.services`.
2. Los servicios **no reciben `request`**: reciben el usuario autenticado y datos ya parseados, y los vuelven a validar.
3. Los modelos **no importan servicios**. Las restricciones de la base cubren lo que el código podría olvidar.
4. `config/` es la única capa que lee variables de entorno. El resto usa `django.conf.settings`.

## Estructura

```
back/
  config/      settings.py, security.py (rate limit, IP), urls.py, views.py (healthz, media)
  accounts/    User (email como login), perfil con dirección
  catalog/     Product, Review, admin, seed_products
  orders/      Coupon, Order (UUID), OrderItem, cart.py (sesión), services.py
  */test_services.py   pruebas de R1 · */test_views.py pruebas de R2 · */tests.py pruebas de R3
front/         templates/ y static/ (Pico.css local)
scripts/       start.sh (arranque como usuario sin privilegios), check.sh
```

## Principios de seguridad

| Principio | Cómo se aplica |
|---|---|
| Servidor como fuente de verdad | El carrito solo guarda `{id: cantidad}`. Precio, descuento y total salen de la base en `quote_cart` y `create_order_from_cart` |
| Defensa en profundidad | Formulario → servicio → `CHECK` en PostgreSQL. Ejemplo: cantidad 1–10 en las tres capas |
| Denegar por defecto | `login_required`, consultas filtradas por `user=request.user`, admin solo para staff, pedidos de solo lectura en el admin |
| Fallar cerrado | Cualquier rechazo de negocio lanza `ValidationError` dentro de `transaction.atomic`, sin cambios a medias |
| Mínimo privilegio | `create_user` nunca da staff. Gunicorn corre como `app`. El admin no edita pagos |
| Sin secretos en Git | Claves solo en Railway. El cupón de demo se genera al azar o sale de settings |
| Errores sin detalle | `DEBUG` apagado en producción, mensajes genéricos, logs sin email, dirección ni tarjeta |

## Controles por funcionalidad

Referencias: OWASP Top 10 2021 (A01–A10), capítulos de OWASP ASVS 4.0.3 (V2–V14) y CWE.

| ID | Amenaza principal | Control | Dónde | OWASP · ASVS · CWE |
|---|---|---|---|---|
| F01 | Fuerza bruta, cuentas duplicadas por mayúsculas, escalada en el registro | Rate limit por IP y cuenta con 429. Email normalizado y `UNIQUE(lower(email))`. `create_user` fuerza `is_staff=False`. Hash de Django y validadores. Logout por POST | config/security.py, accounts/models.py, vistas | A07 · V2, V3 · CWE-307, CWE-915, CWE-521 |
| F02 | Inyección en la búsqueda | ORM con parámetros (`icontains`), sin SQL crudo | catalog/views.py | A03 · V5 · CWE-89 |
| F03 | Imagen maliciosa (SVG con script, políglota, bomba de descompresión, path traversal) | Solo JPEG (incluido MPO de celulares), PNG o WEBP verificados con Pillow, 2 MB y 16 MP como máximo. Nombre aleatorio. `nosniff`. `serve` con `safe_join` | catalog/models.py, config/views.py | A04 · V12 · CWE-434, CWE-22, CWE-400 |
| F04 | Precio o cantidad manipulados, total calculado en el cliente | Carrito sin importes. Ids canónicos de hasta 19 dígitos y cantidades enteras 1–10, como máximo 50 líneas. Total con precios de la base | orders/cart.py, orders/services.py | A04 · V5, V11 · CWE-20, CWE-602, CWE-682 |
| F05 | Cupón falso, inactivo o descuento mayor al total | Búsqueda exacta de cupones activos. `ROUND_HALF_UP`. `0 ≤ descuento ≤ subtotal` en código y en la base | orders/services.py, orders/models.py | A04 · V11 · CWE-682, CWE-840 |
| F06 | Pago falso desde el navegador, doble pago, sobreventa en paralelo | `confirm_payment` con lock de la orden, solo la tarjeta de prueba, una única transición `pending → paid` y referencia `SIM-` del servidor. Stock reservado con `select_for_update` y `F()`. `paid ⇔ referencia` en la base | orders/services.py, orders/models.py | A04, A08 · V11 · CWE-362, CWE-367, CWE-345 |
| F07 | IDOR: leer o pagar el pedido de otro | `get_object_or_404(Order, pk=…, user=request.user)` y UUID no adivinable. `confirm_payment(..., user=...)` exige el usuario y repite el filtro | orders/views.py, orders/services.py | A01 · V4 · CWE-639 |
| F08 | Cambiar campos ajenos al perfil | Formulario con solo `shipping_address` (500 caracteres, `CHECK`). La dirección se copia al pedido al comprar | accounts/forms.py, orders/services.py | A01 · V4, V5 · CWE-915 |
| F09 | XSS almacenado, reseña anónima | Autoescape, sin `|safe` y CSP sin `unsafe-inline`. Reseña con sesión, no vacía y de 2000 caracteres como máximo | catalog/views.py, plantillas, catalog/models.py | A03 · V5 · CWE-79 |
| F10 | Cliente entrando al admin, CSRF en operaciones admin | Admin de Django: `is_staff` y permisos por modelo, CSRF. Pedidos sin alta, edición ni borrado | */admin.py | A01, A05 · V4 · CWE-284, CWE-352 |
| Todas | CSRF, clickjacking, cookies robadas, open redirect, trazas | `CsrfViewMiddleware`, `X-Frame-Options: DENY`, cookies `Secure`/`HttpOnly`/`SameSite=Lax`, HSTS, `url_has_allowed_host_and_scheme` | config/settings.py, vistas | A05 · V3, V14 · CWE-352, CWE-1021, CWE-614, CWE-1004, CWE-601, CWE-209 |

**CVE.** Un CVE es una vulnerabilidad publicada de un componente concreto (Django, Pillow, psycopg). Control: versiones fijadas en `back/requirements.txt` y revisión de los avisos de seguridad de cada dependencia antes de entregar. Solo R3 cambia dependencias (A06 · V14 · CWE-1104).

## Invariantes de negocio

Cada una tiene una prueba que intenta romperla con un `UPDATE` directo y espera `IntegrityError`.

| Invariante | Código | Base de datos |
|---|---|---|
| `0 < price <= 1.000.000`, `stock >= 0` | validadores del modelo | `CHECK` |
| Cantidad de ítem entre 1 y 10 | `normalize_cart` | `CHECK` |
| `0 <= discount <= subtotal`, `total = subtotal - discount` | `_totals` | `CHECK` |
| `paid` si y solo si hay referencia y fecha de pago; `cancelled` solo con fecha de cancelación | `confirm_payment`, `release_expired_orders` | `CHECK` |
| Email único sin importar mayúsculas | `normalize_email_address` | `UNIQUE(lower(email))` |
| Código de cupón único sin importar mayúsculas | `normalize_coupon_code` | `UNIQUE(upper(code))` |
| Reseña no vacía | `Review.clean` | `CHECK(length(trim(text)) > 0)` |
| El historial sobrevive al borrado del producto | `product_name` y `unit_price` copiados | `ON DELETE SET NULL` |

## Flujo crítico: checkout y pago

```
POST /checkout/  (sesión + CSRF)
  └─ create_order_from_cart(request.user, cart, coupon_code)
       atomic:
         lock User → lock Product ORDER BY pk → lock Coupon     (orden estable, sin deadlocks)
         liberar reservas vencidas (cancelled + stock devuelto)
         validar dirección, pendientes (≤5 pedidos, ≤20 unidades), stock, cupón
         Order(pending) + OrderItem(precio histórico)
         UPDATE stock = stock - n WHERE stock >= n               (F(), doble control)
       error → ValidationError, rollback total, el carrito queda igual

POST /orders/<uuid>/pay/  (dueño + CSRF)
  └─ confirm_payment(order.pk, card_number, user=request.user)
       atomic:
         lock Order (filtrada por usuario)
         ya paid → devolver igual (idempotente)
         vencida → cancelled, stock devuelto, ValidationError order_expired
         tarjeta distinta de la de prueba → ValidationError, sigue pending
         paid + SIM-<uuid> + paid_at
```

El GET de la orden nunca cambia su estado. El número de tarjeta no se guarda ni se registra.

## Cómo verificamos

| Nivel | Qué prueba | Comando |
|---|---|---|
| Servicios y modelos (R1) | Éxito y rechazo **sin cambios persistidos**, carritos manipulados, cupones, redondeo, `CHECK`, imágenes maliciosas, idempotencia | `python manage.py test` |
| Concurrencia | `TransactionTestCase` con hilos en PostgreSQL: la última unidad se vende una vez y el pago se acredita una vez | incluido en `manage.py test` (se saltea en SQLite) |
| Vistas (R2) | CSRF, métodos, IDOR con 404, redirecciones, escape | `test_views.py` |
| Plataforma (R3) | Cabeceras, rate limit, media sin traversal | `config/tests.py` |
| Despliegue | Versión publicada y comprobaciones de solo lectura | `sh scripts/check.sh <url> <sha>` |
| Recorridos | F01–F10 en el navegador | planilla de SPEC.md |

## Checklist de seguridad por PR

- [ ] Ninguna vista acepta importe, propietario, rol ni estado desde el formulario.
- [ ] Todo acceso a pedidos filtra por `user=request.user`. Lo ajeno devuelve 404.
- [ ] Toda operación que cambia datos va por POST con CSRF.
- [ ] Toda regla nueva de dinero o stock vive en `services.py`, dentro de `atomic`, y su invariante está en la base.
- [ ] Cada rechazo tiene una prueba que comprueba que no quedó nada guardado.
- [ ] Sin `|safe`, `mark_safe`, SQL crudo, `os.environ` fuera de config ni secretos en el código.
- [ ] Los logs no tienen email, dirección, tarjeta ni contraseñas.

## Decisiones y riesgos conocidos

| Decisión | Motivo | Riesgo residual |
|---|---|---|
| El stock se reserva al crear la orden (contrato) | Evita vender algo que ya no hay al momento de pagar | Reserva de 15 minutos: luego la orden pasa a `cancelled` y el stock vuelve. Tope de 5 pedidos y 20 unidades pendientes por cuenta. Comprar todo el stock pagando es compraventa normal |
| Imagen con nombre aleatorio, no `upload_to="products/"` literal | Evita colisiones, sobrescritura y nombres maliciosos | Ninguno conocido |
| Cupón de demo con código aleatorio o desde settings | Que no aparezca en el repositorio | El equipo lo consulta en el admin |
| Pasarela simulada | La organización lo permitió | No representa un pago real: queda claro en la interfaz |
