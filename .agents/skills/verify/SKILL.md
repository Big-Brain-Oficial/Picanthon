---
name: verify
description: Validar un PR o entrega de Picanton con pruebas reales y salida breve.
---

# Picanton · verify

1. Sin editar código, compará el diff con las rutas permitidas y el contrato. Identificá los comandos existentes de lint, tipos, build y pruebas. Ejecutá los pertinentes.
2. Usá servicios aislados de prueba. Priorizá HTTP contra servidor y base reales. Comprobá caso autorizado, rechazo de acceso indebido y ausencia de cambios persistidos tras el rechazo.
3. Para entrega o cambios de UI ejecutá un recorrido crítico en navegador headless. Evitá volcar DOM o logs completos. Ocultá secretos.
4. Reportá comando, PASS, FAIL o NO EJECUTADO y motivo. Identificá simulaciones. No declares éxito completo si faltan controles requeridos. No despliegues.
