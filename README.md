# Picanton

Build it, Break it, Fix it · 3 integrantes · 3 h de construcción y 1 h final.

Django en `back/`, interfaz en `front/`. Puesta en marcha y deploy en [DEPLOY](docs/DEPLOY.md), reparto y contratos en [AGENTS](AGENTS.md).

## Primeros 10 minutos

1. Leer el reglamento. Registrar en [SPEC](docs/SPEC.md) criterios, restricciones y entrega.
2. Elegir un recorrido puntuable y acordar entrada, respuesta y efecto persistido.
3. Acordar responsables y ejecutar una prueba de éxito y otra de rechazo en un entorno propio.

Objetivo al minuto 25 — recorrido mínimo conectado. Antes del cierre guardar el commit probado.
En la hora final, reproducir cada incidencia autorizada, agregar una regresión y verificar la corrección.

El CI comprueba la estructura, las migraciones, las pruebas de Django con PostgreSQL y Redis y la imagen de deploy.
