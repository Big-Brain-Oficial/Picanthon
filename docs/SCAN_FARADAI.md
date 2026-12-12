# Picanthon | Escaneo FaradAI: hallazgos, prioridades y reparto

Análisis del informe `Scan_Vuln_FaradAI.pdf` (raíz del repo, run `faradai-runner-f03cc567d211`, 2026-12-12 18:05 UTC, 20 rondas contra https://bigbrain-picanthon.up.railway.app). El informe lista 18 hallazgos (7 high, 6 medium, 1 low, 4 informational), pero varios están repetidos: corresponden a **6 problemas**. Este documento explica cada uno, indica qué ya quedó resuelto en la rama `fix/next-phase` y reparte el resto entre R1, R2 y R3 con contratos que no se pisan.

## Inicio rápido

1. Mergear el PR de `fix/next-phase` (trae las correcciones previas y este documento).
2. Cada rol crea su rama desde `main` actualizado: `fix/scan-r1`, `fix/scan-r2`, `fix/scan-r3`.
3. Cada agente lee **solo** su contrato (sección 5) y las reglas comunes (5.1). No edita archivos fuera de su lista.
4. Por cada tarea: prueba que falla, corrección mínima, `python manage.py test`, `python scripts/e2e.py http://127.0.0.1:8000` y un commit convencional.
5. Orden de merge: R3 y R1 en cualquier orden; R2 después de R1 (usa sus interfaces).

## 1. Mapa: 18 hallazgos, 6 problemas

| Problema | Hallazgos del informe | Severidad más alta | Estado tras este PR | Dueño |
|---|---|---|---|---|
| **A.** El login de clientes puede bloquear el login del admin | #8, #9, #10, #11, #12 y la mitad de #1/#2 | MEDIUM (HIGH en cadena) | ✅ Resuelto en `fix/scan-r3` (falta desplegar) | R3 |
| **B.** Acaparamiento de stock con pedidos sin pagar | #3, #4 y la mitad de #1/#2 | HIGH | 🟡 Mitigado parcialmente | R1 (+ R2 cablea) |
| **C.** Cadena A + B: producto agotado y admin bloqueado a la vez | #1, #2 | HIGH | 🟡 Mitad del login resuelta en `fix/scan-r3`. Se cierra con B y la verificación de la sección 6 | R3 + R1 |
| **D.** Carrera en el registro: 500 y saturación de workers | #5, #6, #7 (teórico) | HIGH | ✅ Resuelto (falta verificarlo en prod) | — |
| **E.** Reseñas repetidas sin límite (review bombing) | #13, #14 | MEDIUM | 🟡 Mitigado parcialmente | R1 (+ R2 cablea) |
| **F.** Informativos: cabecera, versión expuesta, reuso de credenciales | #15, #16, #17, #18 | INFO | 🟡 #15, #16 y #17 resueltos en `fix/scan-r3`. #18 pendiente: requiere producción | R3 |

**Base común: la IP del cliente.** Todos los límites por IP leen `X-Real-IP` sin validarlo (`back/config/security.py`, `client_ip`). Si el proxy deja pasar una cabecera enviada por el cliente, A, B y D se reabren con solo cambiar ese valor en cada request. Por eso es la tarea **P0** de R3 y va primero.

## 2. Explicación de cada problema

### A. El login de clientes puede bloquear el login del admin (#8–#12)

**Qué hicieron.** Enviaron 6 POST a `/accounts/login/` (la página pública de clientes) con `username=<email del admin>` y contraseñas falsas. Después intentaron entrar a `/admin/login/` con la contraseña **correcta** y recibieron `429 Demasiados intentos`. Una cuenta de control no afectada siguió entrando normal (#11). Con 30 POST de basura desde una IP también bloquearon el admin para esa IP (#8/#9).

**Causa raíz en el código.**
- `back/config/urls.py`: `admin.site.login = login_rate_limit(admin.site.login)`. El panel usa el mismo decorador que el login de clientes.
- `back/config/security.py`, `login_rate_limit`: las claves de caché son `ip|<ip>` y `username|<ip>|<cuenta>`, **sin indicar desde qué pantalla vino el intento**. Las dos pantallas comparten los mismos contadores.
- Se cuentan **todos** los POST, también los exitosos, y el bloqueo se decide antes de autenticar. Pasado el límite, ni la contraseña correcta entra.
- Agravante solo en esta rama: el contador global por cuenta (`account-global`, 20 cada 15 min, sin IP) que agregó el commit `fix(security)`. Permite bloquear la cuenta **desde cualquier IP**. Hay que sacarlo (P1).

**#10, el problema de diseño.** El decorador no exige indicar qué superficie protege, así que cualquier uso nuevo repite el acoplamiento. El arreglo debe hacer imposible compartir contadores por accidente.

**Impacto.** Quien conoce el email del admin le impide entrar al panel. Los emails del equipo son fáciles de conseguir: el repo es público y el historial muestra los autores.

**Riesgo que queda después del arreglo.** Alguien puede gastar sus propios intentos contra `/admin/login/` desde **su** IP. Eso no afecta al admin desde otra IP. La fuerza bruta distribuida en muchas IPs se cubre con una contraseña de admin fuerte y única (ver F).

### B. Acaparamiento de stock (#3, #4)

**Qué hicieron.** Con una cuenta gratis: dirección en el perfil, `POST /cart/add/` con todo el stock y `POST /checkout/` sin pagar. El producto 8 (7 unidades) pasó a "Sin stock" y una segunda cuenta recibió "No hay stock suficiente". Con 2 cuentas y 3 checkouts vaciaron el producto 5 (30 unidades). El stock volvió solo a los 15 min 43 s, lo que confirma que el vencimiento funciona, pero el ataque se repite indefinidamente.

**Causa raíz en el código.**
- `back/orders/services.py`, `create_order_from_cart`: el stock se descuenta al crear el pedido `pending`, con `F("stock") - quantity` bajo `select_for_update`. Es una decisión de diseño: garantiza que dos compras simultáneas nunca vendan la misma unidad (decisión del equipo, ver `docs/FIX_BACKLOG.md` ítem 8).
- Los topes son **por cuenta**: `MAX_PENDING_ORDERS_PER_USER = 5` y `MAX_PENDING_UNITS_PER_USER = 20`. Con varias cuentas se esquivan. Para todo el catálogo de la semilla (278 unidades) alcanzan unas 14 cuentas.
- `back/orders/models.py`: `ORDER_RESERVATION_MINUTES = 15` define cuánto dura cada ataque.
- El admin no tiene forma de cancelar un pedido pendiente: `OrderAdmin` es de solo lectura. Por eso el informe dice que el operador "no tiene recurso".

**Ya resuelto en esta rama.** Registro limitado a 10 por hora por IP y checkout a 10 cada 10 min por IP. Eso frena la creación masiva de cuentas **si la IP es confiable** (P0).

**Qué falta (contrato R1 y R2).**
1. Tope de unidades reservadas **por cliente (IP)**, además del tope por cuenta.
2. Reserva de 10 minutos en lugar de 15.
3. Acción del admin para cancelar pedidos pendientes y devolver el stock en el momento.

**Lo que no hacemos y por qué.**
- **Verificación por email**, que recomienda el informe: requiere un servicio de correo externo y la consigna es "sin extras".
- **Descontar el stock al pagar**: el equipo la descartó por ahora (ítem 8 del backlog). Con esta opción, dos compradores pueden llegar a pagar la misma última unidad.
- **Alertas automáticas** de stock en cero: no hay infraestructura de alertas. La acción del admin cubre la remediación.

### C. La cadena (#1, #2)

**Qué hicieron.** A y B en la misma ventana: el checkout reservó 10 de 12 unidades del producto 9 a las 16:57:15 UTC, y un segundo después el login real del admin devolvió 429. El dueño ve el producto agotado y no puede entrar a cancelar la reserva.

**Arreglo.** No tiene tarea propia. Se rompe al resolver A (el admin siempre puede entrar) y B (el admin puede cancelar la reserva y es más difícil acaparar).

**Verificación final.** Repetir la cadena en local: el admin entra con 302 aunque haya intentos falsos contra `/accounts/login/`, y cancela el pedido desde el admin.

### D. Carrera en el registro (#5, #6, #7)

**Qué hicieron.** 8 registros simultáneos con el mismo email: 6 devolvieron 500. Con 30 simultáneos, `GET /` pasó de 0,15 s a 1–1,8 s, con algún 502 de Railway (gunicorn tiene 2 workers × 4 threads). El #7 es **teórico** (conf: plausible): juntar esto con B a máxima intensidad podría tirar el sitio. No lo probaron.

**Causa raíz.** El formulario comprueba que el email no exista y después inserta. Entre las dos cosas otra request inserta primero. La restricción `UNIQUE(Lower(email))` de la base evita el duplicado, pero el `IntegrityError` no se capturaba y terminaba en 500.

**✅ Ya resuelto en esta rama** (commit `fix(web): no 500 on concurrent sign-up…`).
- `back/accounts/views.py`, `register`: `form.save()` dentro de `transaction.atomic()` y captura de `IntegrityError`. El perdedor recibe el formulario con "No se pudo crear la cuenta con ese email." (200), no un 500. Prueba: `JudgeReportRegressionTests` en `back/orders/test_views.py`.
- `@rate_limit("register")`: 10 por hora por IP. Cada request perdedora ahora es barata y la ráfaga está acotada.

**Pendiente.** Repetir el PoC de 8 concurrentes en local tras el merge (R2) y en prod tras el deploy (R3). El límite por IP depende de P0.

### E. Reseñas repetidas (#13, #14)

**Qué hicieron.** Una cuenta nueva sin compras publicó 6 reseñas seguidas en el producto 2, todas con 302. El informe confirma que **no hay XSS**: el texto se escapa bien.

**Causa raíz.** `back/catalog/views.py`, `add_review`, solo tenía `@login_required` y `@require_POST`. No hay unicidad por (producto, usuario) ni compra verificada.

**Ya resuelto en esta rama.** `@rate_limit("review")`: 5 cada 10 min por IP y por usuario. La ficha muestra como máximo 50 reseñas.

**Qué falta.** Una reseña por usuario y producto. Se valida en un servicio, con lock de la fila del usuario, para que dos POST simultáneos no creen dos reseñas.

**Por qué no hay restricción en la base.** Producción ya tiene reseñas duplicadas de los jueces, y una `UniqueConstraint` haría fallar la migración en el deploy salvo que antes se borren datos. Borrar datos de producción es una decisión aparte.

**Lo que no hacemos.** Exigir compra verificada: la planilla oficial publica la reseña (F09) **antes** de comprar (F06), y rompería el recorrido.

### F. Informativos (#15–#18)

| # | Qué es | Arreglo |
|---|---|---|
| #15 | Falta la cabecera `Permissions-Policy`. Sin impacto hoy: la app no usa APIs del navegador ni iframes | Enviar `Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()` en todas las respuestas. Usar un setting de Django si 6.1 trae uno; si no, un middleware chico en `config/` |
| #16, #17 | `GET /healthz` devuelve `{"status": "ok", "version": "<sha>"}` | Quitar `version` de la respuesta pública. Ajustar `scripts/check.sh`, que hoy compara ese campo, y verificar el SHA desplegado desde el panel de Railway. El riesgo real es bajo porque el repo es público |
| #18 | Teórico: la credencial de admin entregada para el escaneo podría reusarse en otros servicios | Cambiar la contraseña del admin de producción por una aleatoria y **única**, y no reusarla en Railway, GitHub ni otros servicios. Ya estaba pendiente (backlog ítem 1) |

## 3. Prioridades

Se sigue el orden de severidad del informe. Las tareas base van primero porque los arreglos de mayor prioridad dependen de ellas.

| Orden | Tarea | Cierra | Dueño |
|---|---|---|---|
| 1 | **P0** IP del cliente confiable | Base de A, B, D y E | R3 |
| 2 | **P1** Contadores de login separados por superficie | A, mitad de C (#1, #2, #8–#12) | R3 |
| 3 | **R1-a** Acción del admin para cancelar pedidos pendientes | Otra mitad de C, B (#1–#4) | R1 |
| 4 | **R1-b** Tope de unidades pendientes por cliente | B (#3, #4, #7) | R1 → R2 cablea (W1) |
| 5 | **R1-c** Reserva de 10 minutos | B (#3, #4) | R1 |
| 6 | **D** Verificar la carrera de registro en local y en prod | #5, #6, #7 | R2 / R3 |
| 7 | **R1-d** Una reseña por usuario y producto | E (#13, #14) | R1 → R2 cablea (W2) |
| 8 | **P2** `Permissions-Policy` | #15 | R3 |
| 9 | **P3** `/healthz` sin versión | #16, #17 | R3 |
| 10 | **P4** Rotar la credencial del admin en prod | #18 | R3 |

## 4. Qué ya trae este PR

Los siete commits previos de `fix/next-phase` (detalle en `docs/FIX_BACKLOG.md`):

- `test(e2e)`: `scripts/e2e.py` recorre F01–F10 por HTTP.
- `fix(catalog)`: las imágenes subidas se vuelven a codificar, lo que borra payloads políglotas y EXIF.
- `fix(security)`:
  - límites por IP y por usuario en registro, cupón, reseñas y checkout;
  - las reseñas muestran "Cliente X." en lugar del email;
  - como máximo 50 reseñas por ficha;
  - liberación de reservas vencidas desde el catálogo, como mucho cada 30 s.
  - **Ojo:** también trae el contador global por cuenta del login, que P1 debe sacar.
- `fix(web)`: sin 500 por registro concurrente (D) ni por byte nulo en el buscador.
- `feat(web)`: tema visual nuevo, sin recursos externos ni estilos inline.
- `docs`: backlog de la fase Fix y este documento.

Suite local: 98 pruebas en verde contra PostgreSQL 18.

## 5. Contratos de trabajo

### 5.1 Reglas comunes (obligatorias para los tres agentes)

- Base: `main` con este PR mergeado. Una rama por rol, sin force push.
- Cada agente indica rol, rama y archivos antes de escribir (como pide `AGENTS.md`).
- **Solo se editan los archivos de la lista del contrato.** Si falta uno, se avisa al dueño. No se edita "de paso".
- Nunca probar contra producción. PoCs y pruebas, con datos sintéticos en local. No dejar logs ni cuentas en prod.
- Ciclo por tarea:
  1. prueba que falla (RED);
  2. corrección mínima (GREEN);
  3. `python manage.py check`;
  4. `python manage.py makemigrations --check --dry-run`;
  5. `python manage.py test`;
  6. `python scripts/e2e.py http://127.0.0.1:8000`;
  7. commit convencional, sin atribución de IA.
- Cada prueba cubre el PoC del informe: misma secuencia de requests y resultado esperado después del arreglo.
- Las interfaces de 5.5 son el contrato entre roles. No cambiarlas sin acordarlo.
- Al terminar: push, PR a `main` con los hallazgos cerrados (por número), y avisar en el grupo.

### 5.2 Contrato R3 · integración y seguridad común (rama `fix/scan-r3`)

**Hallazgos:** A (#8–#12), mitad de C (#1, #2), F (#15–#18). Base P0 para todos.

**Archivos permitidos:** `back/config/security.py`, `back/config/urls.py`, `back/config/settings.py`, `back/config/views.py`, `back/config/middleware.py` (nuevo, si hace falta), `back/config/tests.py`, `scripts/check.sh`, `docs/DEPLOY.md`.

| Tarea | Qué hacer | Aceptación (pruebas en `back/config/tests.py`) |
|---|---|---|
| **P0** IP confiable | `client_ip(request)`: con `BEHIND_PROXY`, partir `X-Real-IP` por `,`, tomar el **último** valor, validarlo con `ipaddress.ip_address()` y, si falla, usar `REMOTE_ADDR`. La firma no cambia | `X-Real-IP: 1.1.1.1, 2.2.2.2` → `2.2.2.2`; `X-Real-IP: basura` → `REMOTE_ADDR`; sin cabecera → `REMOTE_ADDR`. Confirmar en `docs/DEPLOY.md` si Railway sobrescribe la cabecera |
| **P1** Login por superficie | (1) Cada clave de caché del login incluye la superficie (`customer` o `admin`): ninguna se comparte. (2) Sacar el contador `account-global`. (3) Un login exitoso no suma intentos y limpia el contador de esa IP+cuenta. (4) `login_rate_limit` sigue funcionando sin argumentos como decorador de clientes (`accounts/views.py` no cambia); el admin usa una variante explícita, por ejemplo `login_rate_limit_for("admin")`. Aplicarlo en `config/urls.py` | PoC #11: 6 POST fallidos a `/accounts/login/` con el email del admin → `POST /admin/login/` con la contraseña correcta → **302**. PoC #8: 31 POST a `/accounts/login/` desde una IP → el admin desde esa IP → 302. Login de clientes: el sexto intento fallido sigue dando 429. Sin contador global: 21 POST fallidos desde 21 IPs no bloquean la cuenta desde una IP nueva |
| **P2** `Permissions-Policy` | Cabecera en todas las respuestas (valor en la sección F) | `GET /` y un 404 traen la cabecera |
| **P3** `/healthz` | Responder solo `{"status": "ok"}`. Sacar la comparación de versión de `check.sh` y documentar en `DEPLOY.md` cómo verificar el SHA en Railway | `GET /healthz` no contiene `version`; `sh scripts/check.sh <url>` sigue pasando |
| **P4** Operación en prod (sin código) | Cuando el equipo lo autorice: rotar la contraseña del admin (aleatoria y única), borrar los datos de prueba (`e2e-…`, cuentas de los jueces si corresponde), deploy y `check.sh` | Evidencia en el PR, sin valores secretos |

### 5.3 Contrato R1 · datos y negocio (rama `fix/scan-r1`)

**Hallazgos:** B (#3, #4, #7), mitad de C (#1, #2), E (#13, #14), parte de modelo y servicio.

**Archivos permitidos:** `back/orders/services.py`, `back/orders/models.py`, `back/orders/admin.py`, `back/orders/test_services.py`, `back/catalog/services.py`, `back/catalog/test_services.py`, `back/orders/migrations/` y `back/catalog/migrations/` (solo si el cambio de modelo lo exige).

| Tarea | Qué hacer | Aceptación (pruebas en `test_services.py`) |
|---|---|---|
| **R1-a** Cancelar desde el admin | `orders.services.cancel_pending_orders(order_ids)` cancela los pedidos todavía `pending` (bajo lock, `skip_locked`), devuelve el stock una sola vez y retorna cuántos canceló. `OrderAdmin` suma la acción "Cancelar pedidos pendientes y devolver stock" solo para staff con permiso `orders.change_order`. El admin sigue sin poder editar pagos ni borrar pedidos | Pedido pendiente → cancelado, stock restituido. Pedido pagado o ya cancelado → sin cambios. Cancelar dos veces no devuelve el stock dos veces |
| **R1-b** Tope por cliente | Parámetro opcional `client_key` en `create_order_from_cart` (ver 5.5). Si viene, suma en caché las unidades reservadas por esa clave durante la ventana de reserva; si superan `MAX_PENDING_UNITS_PER_CLIENT = 30`, `ValidationError(code="too_many_pending_client_units")` sin cambios parciales. Sin `client_key`, comportamiento idéntico al actual | Dos cuentas con la misma clave no superan 30 unidades. Con otra clave sí pueden comprar. Si el pedido se rechaza por otro motivo, no suma al contador |
| **R1-c** Reserva más corta | `ORDER_RESERVATION_MINUTES = 10` | Las pruebas de vencimiento usan la constante. Las que esperaban 15 se ajustan |
| **R1-d** Una reseña por producto | `catalog.services.publish_review(user, product, text)` (ver 5.5): limpia el texto, lockea la fila del usuario, rechaza con `ValidationError(code="duplicate_review")` si ya existe una reseña suya en ese producto y si no la crea. Sin `UniqueConstraint` (ver E) | Segunda reseña del mismo usuario en el mismo producto → `duplicate_review`, sin fila nueva. Otro producto u otro usuario → se crea. Texto vacío o de más de 2000 caracteres → `invalid_review` |

### 5.4 Contrato R2 · vistas y formularios (rama `fix/scan-r2`, después de mergear R1)

**Hallazgos:** cableado de B y E en las vistas, y regresiones HTTP de los PoC del informe.

**Archivos permitidos:** `back/orders/views.py`, `back/catalog/views.py`, `back/orders/test_views.py`, `front/templates/` (solo si hace falta un mensaje).

| Tarea | Qué hacer | Aceptación (pruebas en `back/orders/test_views.py`) |
|---|---|---|
| **W1** Checkout con tope por cliente | En `checkout`, llamar `create_order_from_cart(request.user, cart, coupon, client_key=client_ip(request))`, con `client_ip` de `config.security`. Agregar `"too_many_pending_client_units": "Hay demasiadas reservas sin pagar desde tu conexión. Pagá o esperá a que venzan."` a `ERROR_MESSAGES`. El carrito se conserva ante el error. Nunca pasar una clave vacía: con `client_key=""` el tope no se aplica | PoC #4 por HTTP: dos cuentas desde la misma IP intentan reservar 31 unidades → la última recibe el mensaje y el stock no baja de más |
| **W2** Reseñas con servicio | `add_review` usa `catalog.services.publish_review`. Ante `duplicate_review`: "Ya publicaste una reseña de este producto." Ante `invalid_review`: el mensaje actual | PoC #13: 2 POST seguidos del mismo usuario al mismo producto → una sola reseña visible |
| **W3** Regresiones del informe | Una prueba por PoC no cubierto: #3/#4 (acaparamiento con varias cuentas), #13 (duplicado) y #5/#6 (8 registros concurrentes sin 500; ya existe `JudgeReportRegressionTests`, verificarla) | Las pruebas fallan en `main` antes de R1+W1/W2 y pasan después |

### 5.5 Interfaces entre roles

```python
# orders/services.py (R1). R2 la llama desde checkout.
def create_order_from_cart(user, cart, coupon_code=None, *, client_key=None) -> Order: ...
# Nuevo código de error: "too_many_pending_client_units".
# Sin client_key: comportamiento actual. Un código desconocido para la vista
# cae en el mensaje genérico, así que mergear R1 antes que R2 no rompe nada.

# orders/services.py (R1). Lo usa solo el admin.
def cancel_pending_orders(order_ids) -> int: ...

# catalog/services.py (R1). R2 la llama desde add_review.
def publish_review(user, product, text) -> Review: ...
# Códigos: "duplicate_review", "invalid_review".

# config/security.py (R3). Firma sin cambios; corrige cómo se lee la cabecera.
def client_ip(request) -> str: ...
```

### 5.6 Archivos que nadie toca en esta ronda

`back/accounts/` (salvo que P1 lo exija, coordinándolo con R2), `Dockerfile`, `gunicorn.conf.py`, `requirements.txt`, `.github/workflows/`. Si alguien cree que hace falta tocarlos, primero lo acuerda con R3.

## 6. Verificación final del equipo

1. `main` con los tres PR mergeados: `python manage.py test` y `scripts/e2e.py` en local.
2. Repetir en local los PoC de #1/#2, #4, #6, #11 y #13 y comprobar el resultado esperado de cada contrato.
3. Deploy (R3), `sh scripts/check.sh <url>` y la planilla F01–F10 en el navegador.
4. Actualizar la tabla de la sección 1 con el commit que cerró cada problema.

## 7. Estado de R3 (rama `fix/scan-r3`)

| Tarea | Hallazgos | Estado | Qué cambió |
|---|---|---|---|
| **P0** IP confiable | Base de A, B, D y E | ✅ Hecho | `client_ip` toma el último valor de `X-Real-IP` y lo valida como IP. Si no es válido usa `REMOTE_ADDR` |
| **P1** Login por superficie | #8, #9, #10, #11, #12 y la mitad de #1, #2 | ✅ Hecho | Contadores separados para clientes y admin, con nombre de superficie obligatorio. Sin contador global por cuenta. Un ingreso correcto no suma y limpia el contador de esa IP y cuenta |
| **P2** `Permissions-Policy` | #15 | ✅ Hecho | Cabecera en todas las respuestas, incluidos redirecciones y errores |
| **P3** `/healthz` | #16, #17 | ✅ Hecho | Responde solo `{"status": "ok"}`. El commit desplegado se verifica en Railway (`docs/DEPLOY.md`) |
| **P4** Operación en producción | #18 | ❌ Pendiente | Necesita autorización del equipo |

**Verificado en local**, con datos sintéticos y la imagen de producción:

- #11: seis intentos fallidos contra `/accounts/login/` con la cuenta del admin. El admin entra igual (302).
- #8: 31 intentos desde una IP, el último con 429. El admin entra igual desde esa IP (302).
- `/admin/login/` sigue limitado: de 20 intentos simultáneos pasan 5.
- #5, #6: ocho registros simultáneos con el mismo email crean una sola cuenta, sin errores 500.

**Falta**

1. Desplegar, ejecutar `sh scripts/check.sh <url>` y completar la planilla F01–F10 en el navegador.
2. P4: cambiar la contraseña del admin por una aleatoria y única, y borrar los datos de prueba.
3. Repetir en local la cadena completa de #1 y #2, con la cancelación desde el admin (sección 6).
4. Confirmar que Railway reemplaza `X-Real-IP`. Lo afirma en su foro, pero no está en la documentación oficial ni lo probamos. Detalle en `docs/DEPLOY.md`.

**Riesgos que quedan**

- Quien comparte IP con el admin todavía puede agotar el límite si ataca `/admin/login/` directamente.
- Sin contador global, la fuerza bruta repartida entre muchas IPs depende de que la contraseña del admin sea fuerte. Por eso P4 importa.
- **Para R1 (#3, #4):** el tope de 30 unidades por cliente usa ventanas fijas de reloj. Al cambiar de ventana el contador arranca de cero, así que se pueden reservar hasta 60 unidades alrededor de ese momento. Por lo mismo, `test_accounts_from_same_client_share_the_unit_cap` falla de forma intermitente si corre justo en el cambio.
