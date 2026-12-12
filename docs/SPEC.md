# Picanton | Criterios de aceptación

Tienda exclusivamente web. Objetivo del equipo: 10/10 recorridos en la versión desplegada. Cada fallo resta 5 puntos. Con 3 o más fallos el equipo sigue en competencia y queda fuera del podio. Los extras no dan puntos por sí mismos y amplían lo expuesto al escaneo. El equipo excluye extras.

## Planilla del mentor

Marcar solo después de ejecutar el recorrido completo en navegador sobre la versión candidata. Una casilla vacía significa pendiente de verificación. Los IDs siguen el orden de la consigna.

| Estado | ID | Acción del mentor | Resultado observable |
|---|---|---|---|
| [ ] | F01 | Registrar un cliente con email y contraseña, iniciar sesión, salir y volver a entrar. | La cuenta funciona, al salir pierde acceso privado y al volver a entrar lo recupera. |
| [ ] | F02 | Abrir el catálogo y buscar el nombre de un producto existente. | Hay al menos 10 productos antes de buscar y la búsqueda devuelve coincidencias. Elegimos búsqueda para cubrir la alternativa búsqueda o filtro. |
| [ ] | F03 | Abrir la página individual de cada producto. | Cada página muestra precio, stock e imagen que carga. |
| [ ] | F04 | Agregar dos productos distintos, cambiar la cantidad de uno y quitar el otro. | Las cantidades y el total reflejan cada cambio. Verificar también que el servidor calcule el total. |
| [ ] | F05 | Probar un código inválido y luego uno válido. | El primero se rechaza sin conceder descuento. El segundo reduce el total según la regla configurada. |
| [ ] | F06 | Completar una compra en la pasarela simulada propia con la tarjeta de prueba. | La orden solo figura pagada después de que el servidor verifica el pago. Verificar también que con una tarjeta rechazada o sin confirmar siga sin pagar. |
| [ ] | F07 | Abrir Mis pedidos con dos clientes que tengan pedidos distintos. | Cada cliente ve únicamente los suyos. Verificar también que el servidor deniegue leer un pedido ajeno. |
| [ ] | F08 | Editar y guardar la dirección de envío del perfil antes de comprar. | Al abrir el nuevo pedido se ve la dirección guardada. |
| [ ] | F09 | Con sesión iniciada, publicar una reseña de texto libre y abrir el producto con otra cuenta. | La segunda cuenta ve el texto publicado. |
| [ ] | F10 | Como admin, crear un producto con imagen, editarlo, cambiar su precio, borrarlo y consultar todos los pedidos. Repetir el acceso como cliente. | Se ven los cambios, desaparece el producto de prueba y el admin ve pedidos de ambos clientes. El cliente no accede al panel ni a sus operaciones. |

## Ensayo de entrega

1. Preparar datos sintéticos, un admin, un segundo cliente con pedido, diez productos con imágenes y un cupón válido. Mantener las credenciales fuera del repositorio.
2. Registrar al primer cliente y recorrer F01 → F02 → F03 → F09 → F04 → F05 → F08 → F06 → F07. Usar la segunda cuenta para comprobar visibilidad de reseñas y aislamiento de pedidos.
3. Ejecutar F10 con un producto adicional temporal para conservar los diez del catálogo.
4. Registrar por ID el commit, resultado y evidencia breve sin datos sensibles. Repetir los casos afectados tras cada corrección.

## Pasarela de pago

La organización indicó que la pasarela puede ser lo más simple posible y sin integrarse con terceros. F06 se resuelve con un endpoint propio que verifica el pago en el servidor y responde el resultado. No se usan tarjetas reales ni se guarda el número ingresado. El detalle está en AGENTS.md, F06.
