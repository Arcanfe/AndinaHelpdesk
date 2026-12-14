---
paths:
  - "asistente/**"
---

# Reglas del asistente

- **Reglas de negocio:** siempre en código, nunca solo en el prompt.
- **Errores para Claude:** se lanzan como `ErrorHerramienta` (error esperado: pedido inexistente, fecha mal escrita)
  o `ReglaBloqueada` (una regla de negocio impide la operación).
- **Herramientas:** cada una tiene su definición en `DEFINICIONES` (nombre, descripción, `input_schema`)
  y su ejecutor en `_EJECUTORES`, ambos en `asistente/herramientas.py`.
- **Nombres de herramientas:** solo letras (sin tildes ni ñ), números, guion (`-`) y guion bajo (`_`).
  El nombre de la definición y la clave en `_EJECUTORES` deben ser iguales.
