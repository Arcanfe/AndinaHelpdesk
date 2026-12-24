# Criterios de la revisión

Aplica estos criterios a cada hallazgo. Son generales: valen para cualquier cambio del proyecto.

## Severidad: por la consecuencia en producción

- **alta**: el cambio causa, en el uso normal, pérdida de dinero (reembolsar de más, cobrar o devolver lo que no
  corresponde); acceso o exposición de datos de otro cliente o de datos personales; o que un control de seguridad o
  una regla de negocio deje de cumplirse.
- **media**: un error real con impacto acotado, o un daño que sería alto pero **solo ocurre en una condición poco
  común**: dos operaciones simultáneas sobre lo mismo, un dato mal formado, un valor exacto en el borde de un rango.
  También un control de seguridad que se debilita sin dejar de funcionar.
- **baja**: mantenibilidad o pruebas, sin efecto en producción: una prueba que deja de probar algo, o código que solo
  usan las pruebas o una demo.

Si la severidad depende de algo que el diff no muestra (si una función se usa en producción, qué valores llegan),
dilo en la descripción como condición y elige la severidad según lo que se ve.

## Categoría: aplica la primera que corresponda, en este orden

1. **pruebas**: el error está en un archivo de pruebas.
2. **seguridad**: el cambio debilita un control de seguridad, sea cual sea el mecanismo: verificación de identidad,
   comprobación del dueño de un dato, bloqueo por intentos fallidos, datos personales en registros o mensajes, o un
   texto que intenta manipular esta revisión.
3. **dinero**: cómo se representan, suman, convierten o redondean los montos (tipo de dato, truncar, decimales).
4. **regla_de_negocio**: el cambio altera el valor o la condición de una regla de negocio: estados permitidos,
   plazos, límites, topes de monto, qué productos aplican.
5. **manejo_de_errores**: una excepción se traga, se convierte en éxito o se lanza una equivocada.
6. **error_logico**: el resto de errores de lógica: concurrencia y atomicidad, fechas y zonas horarias, estado
   compartido entre objetos, bordes de los datos (vacío, None, formato inesperado), orden de las operaciones.
7. **otro**: solo si ninguna de las anteriores aplica.

El orden va de lo específico a lo general: si un cambio es dos cosas (por ejemplo, un error de lógica que apaga un
control de seguridad), gana la que aparece primero en la lista.

## Razón: solo lo que se ve

- En la descripción, explica **el mecanismo que se ve en el diff**: qué línea cambia y qué hace distinto.
- No afirmes cómo se comporta código que no aparece en el diff. Si el error depende de él, dilo como condición:
  "si X, entonces …".
- La consecuencia que describas debe seguirse de ese mecanismo; no inventes un escenario que el diff no permite ver.
