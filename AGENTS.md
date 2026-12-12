# Picanton | Instrucciones para agentes

## Alcance

- Leé docs/SPEC.md y la tarea asignada. Trabajá solo en F01–F10 para navegador. Sin extras, pantallas de diagnóstico públicas ni rutas de prueba desplegadas.
- Una tarea por rama y PR. Indicá ID, rutas de escritura y prueba de aceptación antes de editar. Respetá cambios ajenos. Si necesitás salir del alcance, coordiná con el responsable.
- Usá $build para implementar, $verify para comprobar y $debug para corregir con una regresión. Leé solo el contexto pertinente.

## Reparto inicial del equipo

Cada responsable implementa interfaz, lógica y pruebas de su dominio. Las rutas son propuestas hasta elegir el stack. Acordar equivalencias antes de programar.

| Responsable | Funciones | Escritura propuesta |
|---|---|---|
| A | F01 sesión, F08 perfil, F07 Mis pedidos | src/customer/ y tests/customer/ |
| B | F02 catálogo, F03 detalle, F09 reseñas, F10 admin | src/catalog/ y tests/catalog/ |
| C | F04 carrito, F05 cupón, F06 checkout y persistencia de pedidos | src/checkout/ y tests/checkout/ |

- A integra arranque, rutas comunes y CI. Acordá con el equipo cualquier cambio compartido de contratos, dependencias o migraciones. Los límites son instrucciones de trabajo, no permisos técnicos.
- Antes del primer PR, fijá los datos compartidos. A aporta identidad, rol y dirección. B aporta producto, precio y stock. C aporta el pedido con propietario, dirección al comprar, total y estado para las vistas de A y B.
- C confirma de inmediato la pasarela requerida. Mientras tanto A y B conectan sesión y catálogo. Primer recorrido integrado: entrar, abrir producto y agregarlo al carrito.

## Controles de implementación

- A: usá autenticación del framework, contraseñas con hash adecuado y cierre efectivo de sesión. El registro público crea clientes. Obtené identidad y permisos de la sesión validada en servidor.
- B: exigí rol admin en cada operación administrativa y sesión para publicar reseñas. Mostrá texto libre como texto. Validá imágenes en servidor si hay carga de archivos.
- C: validá cantidades, stock y cupón. Recalculá importes en servidor con precios persistidos. Asociá la orden al cliente autenticado y conservá la dirección de compra.
- C: verificá con la pasarela la confirmación, orden, importe y moneda en servidor. El retorno del navegador no acredita pago. Procesá confirmaciones repetidas sin duplicar efectos.
- A y C: restringí listados y lectura individual al propietario, salvo acceso administrativo autorizado. Mantené secretos, datos personales e informes privados fuera de Git y logs.

## Verificación y reparación

- Ejecutá pruebas HTTP con servidor y datos aislados. Cubrí el éxito y el rechazo relevante, comprobando que el rechazo no produzca cambios indebidos. Verificá en navegador el recorrido afectado.
- Informá ID, comando o pasos, resultado y pendientes. Distinguí simulaciones de servicios reales. No vuelques el DOM ni logs completos al agente.
- Antes de entregar, recorré los diez casos de docs/SPEC.md. El CI inicial solo verifica estructura. En la hora de reparación, reproducí el fallo, agregá una regresión, corregí y repetí los casos relacionados. No desactives controles ni pruebas.

## Obligatorio en cada cambio

1. Antes de subir, revisá el diff y ejecutá las comprobaciones de .github/workflows/ci.yml y las pruebas del cambio. Si falla algo, corregí y repetí.
2. Con las pruebas en verde, hacé commit solo de tu trabajo y push a tu rama sin esperar otro pedido. Abrí o actualizá el PR. No fuerces el push.
3. Esperá el resultado de GitHub Actions para ese commit. Si falla, corregí y volvé a subir. No integres ni despliegues con controles pendientes o fallidos.
4. Informá el commit, enlace al CI y pruebas omitidas. Si hay despliegue configurado, verificá su resultado y el recorrido afectado. Si falta acceso, informá el bloqueo.
