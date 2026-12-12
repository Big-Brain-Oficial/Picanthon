# Picanthon | Seguridad

Controles según OWASP Top 10:2025 y quién responde por cada uno. Lo marcado **pendiente** lo implementa el rol indicado y R3 lo prueba antes de integrar.

| Riesgo | Hecho en la plataforma (R3) | Pendiente en la aplicación |
|---|---|---|
| A01 Control de acceso | Admin solo para personal, CSRF activo, `/media/` sin listado | R2: filtrar pedidos por `user=request.user` y responder 404. R1: `is_staff` falso por defecto |
| A02 Configuración | `DEBUG` apagado por defecto, hosts explícitos, HTTPS, HSTS, CSP sin inline, `check --deploy` en CI | — |
| A03 Cadena de suministro | Versiones fijas y `pip-audit` en CI | Pedir dependencias a R3. Sin CDN |
| A04 Criptografía | TLS hacia la base, cookies Secure, claves fuera de Git | R1: contraseñas solo con `set_password` o `create_user` |
| A05 Inyección | Prueba que rechaza SQL crudo, HTML sin escapar y scripts inline. Rol de base con permisos mínimos | R1 y R2: solo ORM y formularios de Django |
| A06 Diseño | Límites de tiempo en consultas y bloqueos | R1: precios, stock y cupón releídos en el servidor dentro de la transacción |
| A07 Autenticación | Límite de intentos también en `/admin/`, validadores de contraseña | R2: `@login_rate_limit` en el login y mensajes de error genéricos |
| A08 Integridad | CI de solo lectura, sin `pickle` | R2: formularios con lista explícita de campos, nunca `__all__` |
| A09 Registro | Errores y bloqueos de login en logs, sin la cuenta | R1 y R2: no registrar emails, direcciones ni tarjetas |
| A10 Errores | Sin trazas públicas | R1: ante un rechazo, sin cambios parciales. R2: plantillas 404, 429 y 500 |

## Inyección SQL

El ORM envía los valores por separado de la consulta. Por eso el buscador se escribe `Product.objects.filter(name__icontains=q)`. No armar consultas con f-strings ni `%`, y no pasar texto del usuario como nombre de campo en `filter(**datos)` u `order_by(valor)`: usar una lista fija de opciones. El CI rechaza `raw`, `extra`, `RawSQL` y `cursor`.

## Base de datos

- Django usa el rol `picanthon_app`: sin acceso a otros esquemas, sin crear roles ni bases, y sin saltear RLS.
- Un disparador activa RLS en cada tabla nueva de `public`. No hay políticas a propósito: `anon` y `authenticated` no ven ninguna fila ni tienen permisos.
- RLS no separa a un cliente de otro. Django entra con un único rol, que es dueño de las tablas y no queda sujeto a RLS. El aislamiento entre clientes (F07) depende del filtro por usuario en las vistas y de sus pruebas.
- Consultas cortadas a los 15 segundos y transacciones inactivas a los 30.
