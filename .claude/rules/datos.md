---
paths:
  - "pedidos/**"
  - "base_datos/**"
---

# Reglas de datos

- **Patrón repositorio:** `pedidos/servicio.py` nunca accede a los datos directamente; recibe un repositorio.
  Para usar otra fuente de datos se crea otro repositorio con la misma interfaz, sin modificar el servicio.
- **Dinero:** `Decimal` en Python e `INTEGER` (pesos enteros) en SQLite. Nunca `float`.
- **Cambios de esquema:** van en `base_datos/esquema.sql` y también en `scripts/seed.py`, para que la base
  se pueda regenerar con datos de prueba válidos.
