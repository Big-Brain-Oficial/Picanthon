---
name: debug
description: Reparar un fallo reportado de Picanton durante la hora de correcciones.
---

# Picanton · debug

1. Identificá versión, responsable y resultado esperado. Priorizá permisos, integridad y flujo principal. Trabajá solo en las rutas asignadas.
2. Reproducí el fallo en entorno propio aislado con datos sintéticos. Preferí HTTP. Usá navegador si interviene la UI. Si falta evidencia, declaralo.
3. Incorporá una regresión que falle antes del arreglo. Aplicá el cambio mínimo sin debilitar controles ni modificar contratos compartidos.
4. Repetí la regresión y un caso válido relacionado. Reportá causa confirmada, antes y después, archivos y riesgo residual.
