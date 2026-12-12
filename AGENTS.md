# Picanthon | Acuerdo de trabajo

Solo web, Django y PostgreSQL. docs/SPEC.md define los diez recorridos F01–F10. Sin extras. Horas de Buenos Aires. Los límites de edición son obligatorios para el equipo. Cada agente indica rol, ID, rama y archivos antes de escribir. Si falta una ruta, acordarla con el dueño. No sobrescribir cambios ajenos.

El proyecto Django vive en back/ y la interfaz en front/ (front/templates/ y front/static/, que Django lee desde ahí). Las rutas de apps, config/, manage.py, requirements.txt y gunicorn.conf.py citadas en este documento son relativas a back/. Dockerfile, scripts/, docs/ y .github/ están en la raíz. Los comandos de manage.py se ejecutan dentro de back/.

## Dueños y entregas

| Rol y rama sugerida | Escritura exclusiva | Entrega |
|---|---|---|
| R1 datos y negocio · feat/data | accounts, catalog y orders: models.py, migrations/, admin.py, services.py y management/commands/ | Identidad, dirección, productos, reseñas, cupón, pedidos, inventario, pagos y Django Admin |
| R2 web · feat/web | En las tres apps: views.py, forms.py y urls.py. También orders/cart.py, front/templates/ y front/static/ | Todos los recorridos de cliente, integración del admin y errores 404/429/500 |
| R3 integración · chore/platform | config/, manage.py, esqueleto inicial, dependencias, Dockerfile, gunicorn.conf.py, scripts/, CI, documentación y tests.py de cada app | Entorno, seguridad común, pruebas, merges, Railway y demo |

R3 crea los archivos vacíos una vez y cede la edición a sus dueños. R1 es el único que genera migraciones. R1 y R2 pueden agregar pruebas propias en test_services.py y test_views.py respectivamente. No crear otro repo.

## Orden de ejecución

- 11:00–11:20. R3 publica startproject, tres apps, includes, settings, versiones fijas, configuración de despliegue y primer CI. R1 y R2 acuerdan interfaces desde el minuto cero. R2 arranca base.html, Pico.css local, navegación, mensajes, registro y login. Sin reset ni paginación extra. R1 prepara modelos en paralelo. Definir AUTH_USER_MODEL antes de migrar.
- Antes de 11:40. R1 publica primero modelos y migraciones en PR separado. R3 prueba migración desde cero y mergea en verde. R2 y R3 actualizan sus ramas desde main. No esperar a que estén listos los servicios.
- 11:30–12:30. R3 prepara Railway, PostgreSQL, Redis para límites compartidos, variables privadas, dominio, Gunicorn y cabeceras. Primer deploy objetivo 12:30. Verificar requisitos cuanto antes.
- Desde 12:30. Revisión cruzada defensiva sobre datos sintéticos aislados. R1 revisa permisos, CSRF y cantidades de R2. R2 revisa precios, concurrencia, pagos repetidos y stock de R1. R3 integra regresiones y verifica despliegue.
- Antes de 14:00. Ejecutar la planilla completa de SPEC en navegador y registrar SHA estable. 14:00–17:00 observar logs sin datos sensibles, respetar reglas de fase. Desde 17:00 R3 clasifica incidencias, asigna por archivo y prepara demo. Durante Fix aplicar el mismo ciclo por incidencia.

## Contrato 1 · Identidad, catálogo y carrito

- F01/F08. R1 define accounts.User con email único como identificador de acceso y dirección editable. R3 configura el modelo antes de la primera migración. R2 usa formularios de Django para email y contraseña, sin exigir username ni permitir campos de privilegios. Logout por POST. R3 aporta límite compartido y R2 lo aplica al login por IP y cuenta.
- F02/F03/F09/F10. R1 expone Product(id, name, price, stock, image), precio Decimal positivo y stock no negativo con restricciones en DB. seed_products repetible deja al menos diez productos con imágenes disponibles. R1 registra productos con imagen y pedidos en Django Admin, restringido al personal autorizado. R2 implementa búsqueda, ficha y publicación autenticada de Review(product, user, text), visible para otros como texto.
- F04/F05. R2 guarda en sesión cart como diccionario de ID de producto en texto a cantidad entera 1–10. Sin importes. Limpia entradas inválidas. R1 expone orders.services.quote_cart(cart, coupon_code=None) y devuelve un diccionario con subtotal, discount y total en Decimal. Cupón inválido genera ValidationError sin aplicar descuento. R2 muestra el resultado del servidor.

## Contrato 2 · Pedido y pago

- F06/F07/F08. R2 llama a orders.services.create_order_from_cart(user, cart, coupon_code=None) con usuario de sesión. R1 devuelve Order con id UUID, user, shipping_address copiada del perfil, total y status pending. Ante rechazo de negocio lanza ValidationError sin cambios parciales. R2 conserva carrito ante error y lo vacía después de crear la orden.
- R1 usa transaction.atomic, select_for_update en orden estable, relee precios, valida cantidades, existencias y cupón, descuenta stock con F() y guarda OrderItem con precio histórico y restricción cantidad >= 1. Revalidar bajo lock cualquier cupón de uso limitado. No mantener locks durante llamadas externas.
- El pago es una pasarela simulada propia, sin integración externa. R2 muestra en el detalle de la orden pendiente un formulario con card_number y lo envía por POST a /orders/<uuid:pk>/pay/. La vista comprueba que la orden sea del usuario y llama a orders.services.confirm_payment(order_id, card_number). R1 verifica la tarjeta de prueba en el servidor, devuelve la Order pagada y lanza ValidationError si se rechaza, sin cambiar la orden. Bloquea la orden antes de pasar de pending a paid una sola vez. Repetir confirmación no vuelve a descontar stock. El importe sale siempre de la orden guardada. El navegador nunca envía importe ni estado, y abrir una página por GET nunca acredita el pago.
- R2 restringe listas y detalle al dueño en servidor. Usar login_required y get_object_or_404 con user=request.user para pedidos del cliente. Cambios de usuario por POST con CSRF. Autoescape activo, sin |safe, onclick ni scripts inline. R3 mantiene secretos fuera de Git y errores sin trazas públicas.

## Límites y aceptación por rol

Solo se puede editar lo expresamente asignado. Leer únicamente la tarea, los requisitos afectados y las interfaces necesarias. No modificar otro módulo, dependencias, contratos ni pruebas ajenas. Ante un bloqueo, avisar al dueño con ID y dato faltante. Las revisiones cruzadas no autorizan editar archivos ajenos. Las ramas sugeridas son independientes y nacen desde main actualizado.

### R1 · Datos y negocio

- En accounts, catalog y orders, los campos id son BigAutoField salvo Order.id. User.email único normalizado, password gestionado por Django, shipping_address de texto, is_staff falso por defecto. R1 entrega User y su migración inicial en coordinación con R3 antes de que se ejecute migrate por primera vez. Si falta User, no activar su referencia ni migrar el esquema de autenticación por defecto.
- Product.name de 150 caracteres, price Decimal(12,2), stock entero, image obligatoria validada por formato y tamaño. Review.text es texto plano no vacío. Coupon(code único de hasta 32 caracteres, discount_percent entero de 1 a 100, active booleano). La semilla incluye un cupón válido para el ensayo. No publicar credenciales.
- Order incluye subtotal, discount, total en Decimal(12,2), payment_reference única y nula hasta confirmación. Descuento redondeado a centavos con ROUND_HALF_UP, entre cero y subtotal. Total = subtotal - discount. OrderItem guarda order, product anulable al borrar, product_name, quantity de 1 a 10 y unit_price histórico. El admin puede gestionar productos y consultar pedidos, sin editar pagos. El borrado del producto no destruye el historial.
- Aceptación: migración limpia, segunda siembra sin duplicados, rechazo sin cambios parciales, stock consistente en concurrencia y pago repetido sin doble efecto. OWASP ASVS, CWE-20, CWE-362, CWE-434 y CWE-682.

### R2 · Vistas y formularios

| App | GET y POST | Solo GET | Solo POST |
|---|---|---|---|
| accounts | /accounts/register/, /accounts/login/, /accounts/profile/ | — | /accounts/logout/ |
| catalog | — | /?q=, /products/<int:pk>/ | /products/<int:pk>/review/ |
| orders | /checkout/ | /cart/, /orders/, /orders/<uuid:pk>/ | /cart/add/, /cart/update/, /cart/remove/, /cart/coupon/, /orders/<uuid:pk>/pay/ |

- Registro, login, catálogo y carrito públicos. Perfil, logout, reseñas, checkout y pedidos requieren sesión. Pedidos ajenos devuelven 404. GET de checkout solo muestra resumen. POST crea la orden. El pago se inicia por POST para una orden propia pendiente. No aceptar importes, propietario, rol ni estado desde formularios.
- orders/cart.py expone get_cart(request) → dict[str, int], add_item(request, product_id, quantity), update_item(request, product_id, quantity), remove_item(request, product_id) y clear_cart(request). Los mutadores devuelven None. Validar cantidad acumulada. Cupón en sesión bajo coupon_code, fuera de cart. Limpiar ambos al crear el pedido. Rechazos de negocio se muestran en el formulario sin perder el carrito.
- Aceptación: formularios internos con CSRF, métodos incorrectos rechazados, redirecciones locales verificadas, errores de acceso genéricos y reseñas visibles como texto. OWASP ASVS, CWE-352, CWE-639, CWE-79, CWE-601 y CWE-915.

### R3 · Integración y seguridad

- R3 registra /admin/, accounts.urls bajo /accounts/ y las otras dos apps desde la raíz sin rutas solapadas. Admin de Django con permisos explícitos. R3 mantiene .gitignore, .gitattributes, .env.example, Dockerfile, gunicorn.conf.py, requirements.txt y .github/workflows/. Solo R3 cambia dependencias. Railway no admite railway.toml en servicios nuevos: R3 configura el servicio en la plataforma y lo registra en docs/DEPLOY.md.
- Variables de entorno: SECRET_KEY, DEBUG, DATABASE_URL, REDIS_URL, ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS y MEDIA_ROOT. Lista completa en .env.example. Nunca compartir valores en Git. R3 asegura persistencia de imágenes entre despliegues.
- Despliegue con DEBUG desactivado, HTTPS, hosts y orígenes explícitos, cookies Secure y sesión HttpOnly, SameSite, protección de frames, CSP para recursos locales, validadores de contraseñas y proxy confiable. R3 expone config.security.login_rate_limit como decorador de la vista de login de R2 para los POST por IP y cuenta. Respuesta 429 al superar el límite.
- Aceptación: instalación reproducible, CI verde, versión desplegada identificable, errores sin trazas y planilla F01–F10 completa. OWASP ASVS, CWE-209, CWE-307, CWE-614, CWE-798 y CWE-1004.

Reglas por rol y controles OWASP Top 10 en docs/SECURITY.md. Son obligatorias para los tres roles.

### F06 · Pasarela simulada

La organización indicó que la pasarela puede ser lo más simple posible y sin integrarse con nada. Alcanza con un endpoint propio que verifique y devuelva que se pagó.

- Tarjeta aprobada: 4242 4242 4242 4242. Cualquier otro número se rechaza. Ignorar espacios. Mostrar en el formulario que es una simulación y cuál es la tarjeta de prueba.
- No guardar ni registrar en logs el número ingresado. payment_reference es un valor generado por el servidor con prefijo SIM-.
- Solo el dueño paga su orden, por POST con CSRF. Orden ajena devuelve 404. Orden ya pagada responde igual sin cambiar la referencia ni el stock.

## Obligatorio en cada cambio

1. $build implementa un incremento dentro de su alcance. Revisar diff y ejecutar la prueba focalizada. No publicar código sin verificar.
2. $verify ejecuta el mínimo local de CI y las pruebas afectadas. Sin app, comprobar documentos y skills según .github/workflows/ci.yml y git diff --check. Desde el primer manage.py, R3 debe incorporar al CI y ejecutar localmente en entorno aislado: python manage.py check, python manage.py makemigrations --check --dry-run, python manage.py migrate --noinput y python manage.py test con PostgreSQL. No contar cero pruebas como cobertura.
3. Si falla, $debug reproduce, agrega regresión cuando corresponda, corrige lo mínimo y vuelve a $verify. Si falta entorno, declarar BLOQUEADO. Nunca omitir controles para pasar.
4. Con verde local, el agente hace commit acotado y push a su rama sin esperar otro pedido. Abrir o actualizar PR. Esperar CI del SHA exacto. Si falla volver al paso 3. Solo R3 integra en main con CI verde. Sin force push.
5. R3 comprueba CI de main y, cuando exista deploy, verifica versión desplegada y ejecuta scripts/check.sh contra la URL publicada con comprobaciones de lectura. No declarar CD listo sin evidencia. Informar ID, SHA, PR, CI, resultado y pendientes sin secretos ni DOM completo.

R3 cubre en tests.py aislamiento entre clientes, roles y campos permitidos, CSRF, límites de login, destinos de redirección, escape de texto, totales del servidor, cantidades, concurrencia y pago idempotente. Para bloqueos usar TransactionTestCase con PostgreSQL. Probar recorridos afectados por HTTP y UI en navegador. Nunca subir informes privados.
