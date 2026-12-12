# Picanthon | Backlog para la fase de Fix

Rama `fix/next-phase`. El informe de los jueces llegó: hallazgos, prioridades y reparto por rol en `docs/SCAN_FARADAI.md`. Cada corrección trae su prueba de regresión. Suite: `python manage.py test` (98 pruebas) y recorrido completo con `python scripts/e2e.py <url>`.

## Listo en la rama (subir cuando se habilite)

| Commit | Qué corrige | Hallazgo / CWE |
|---|---|---|
| `test(e2e)` | `scripts/e2e.py`: recorre F01–F10 por HTTP con dos cuentas sintéticas y admin opcional | Verificación |
| `fix(catalog)` | Las imágenes subidas se vuelven a codificar con Pillow: se eliminan los payloads pegados (políglotas) y el EXIF/GPS | CWE-434, CWE-359 |
| `fix(security)` | Límite de intentos por IP y por usuario en registro (10/h), cupón (10/10 min), reseñas (5/10 min) y checkout (10/10 min), con 429 | CWE-770, CWE-307, CWE-799 |
| `fix(security)` | ~~Login también limitado por cuenta sin importar la IP (20/15 min)~~. Retirado en `fix/scan-r3`: permitía bloquear una cuenta desde cualquier IP | CWE-307 |
| `fix(security)` | Las reseñas muestran "Cliente X." en lugar del email | CWE-359 |
| `fix(security)` | La ficha muestra como máximo 50 reseñas. El catálogo libera reservas vencidas como mucho cada 30 s | CWE-400 |
| `fix(web)` | Sin 500 por un registro concurrente con el mismo email, que además dejaba el email en los logs. Sin 500 por un byte nulo en el buscador (`/?q=%00`). Ambos reportados por los jueces | CWE-209, CWE-532, CWE-20 |
| `feat(web)` | Tema visual local (sin recursos externos ni estilos inline), imágenes de semilla con degradado, `seed_products --refresh-images` | Estética |

## Pendiente: decisiones o verificaciones

| # | Tema | Acción | Dueño |
|---|---|---|---|
| 1 | **Contraseña del admin de producción expuesta** en una captura y en el chat | Cambiarla apenas se pueda tocar producción | R3 |
| 2 | Datos de prueba en producción (cuentas `e2e-…`, reseñas "Reseña e2e…") | Borrarlos desde el admin | R3 |
| 3 | `X-Real-IP`: el límite de login confía en ese encabezado detrás del proxy | Valor validado en `fix/scan-r3`. Railway afirma en su foro que lo reemplaza, sin garantía en la documentación oficial. Falta comprobarlo. Detalle en `docs/DEPLOY.md` | R3 |
| 4 | Sesiones en la base sin limpieza, con duración de 2 semanas | Programar `clearsessions` o pasar a sesiones en Redis, y bajar `SESSION_COOKIE_AGE` | R3 |
| 5 | `/healthz` expone el SHA del commit | ✅ Resuelto en `fix/scan-r3`: ya no lo informa | R3 |
| 6 | `/media/` se sirve con `django.views.static.serve`, sin `Cache-Control` | Agregar cabeceras o servirlo desde otro lado. El traversal ya está bloqueado | R3 |
| 7 | Reseñas sin límite por producto | Opcional: una reseña por usuario y producto (necesita migración) | R1 |
| 8 | **Stock retenido sin pagar** (reportado por los jueces: producto 8 sin stock por un pedido impago) | Mitigado: vencimiento de 15 min, tope por cuenta y límite de registro. **Decisión pendiente del equipo**: descontar el stock al pagar en vez de al crear el pedido. La concurrencia la sigue resolviendo `select_for_update` sobre la fila del producto: con dos pagos simultáneos por la última unidad, uno compra y el otro recibe "sin stock". El cambio es de experiencia de usuario y de contrato | R1 |

## Al desplegar esta rama

1. Correr las pruebas en local y `scripts/e2e.py` contra un servidor local.
2. Push, PR, CI en verde y merge.
3. Opcional: `python manage.py seed_products --refresh-images` para regenerar las imágenes de demo. No toca precios ni stock.
4. Comprobar el commit activo en Railway, `sh scripts/check.sh <url>` y la planilla F01–F10 en el navegador.

## Durante la hora de Fix (por cada incidencia del informe)

1. Reproducir en local con datos sintéticos (nunca contra producción).
2. Usar `fp-check` para descartar falsos positivos.
3. Escribir la regresión que falla, corregir lo mínimo y repetir la suite y el E2E.
4. Registrar la incidencia en esta tabla.
