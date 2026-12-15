---
paths:
  - "pedidos/**"
  - "base_datos/**"
  - "scripts/**"
---

# Reglas de datos

- **Patrón repositorio:** `pedidos/servicio.py` nunca accede a los datos directamente; recibe un repositorio.
  Para usar otra fuente de datos se crea otro repositorio con la misma interfaz, sin modificar el servicio.
- **Dinero en SQLite:** columnas `INTEGER` (pesos enteros, sin centavos).
- **Conexión:** abrir siempre con `base_datos.conectar()`, que activa las claves foráneas y cierra la conexión.
- **Consultas SQL:** valores siempre con parámetros `?`, nunca armando el SQL con texto.
- **Modelos:** como `@dataclass(frozen=True)`.
- **Cambios de esquema:** van en `base_datos/esquema.sql` y también en `scripts/seed.py`, para que la base
  se pueda regenerar con datos de prueba válidos.
