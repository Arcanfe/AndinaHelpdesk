# Bitácora del proyecto: Helpdesk de pedidos

Registro de **decisiones de arquitectura**, **experimentos y cambios**, y **lo que se rompió y por qué**.
El objetivo es aprender: cada entrada explica el concepto detrás, no solo lo que se hizo.

**Cómo leer cada entrada**
- **Contexto:** qué problema había.
- **Decisión / Cambio:** qué se hizo.
- **Alternativas:** qué otras opciones había y por qué no se eligieron.
- **Qué se rompió / Qué se descubrió:** errores, sorpresas, casos no previstos.
- **Concepto para aprender:** la idea general que se puede llevar a otros proyectos.

Tipos de entrada: 🏛️ decisión de arquitectura · 🧪 experimento o cambio · 💥 algo se rompió · 💡 concepto aclarado

---

## 📝 Mis apuntes

<!-- Espacio personal del usuario. Claude no edita ni borra esta sección. -->

_Escribe aquí tus notas, dudas, ideas y lo que vas aprendiendo. Puedes referenciar entradas con su número (ej. "ver #6")._

-

---

## Índice

| # | Fecha | Fase | Tipo | Tema |
|---|-------|------|------|------|
| 1 | 2026-12-09 | 0 | 🏛️ | Datos en memoria detrás de un repositorio |
| 2 | 2026-12-09 | 0 | 💡 | ¿Una función de consulta es un MCP? |
| 3 | 2026-12-09 | 0 | 🧪 | Rediseño del modelo pensando en el helpdesk |
| 4 | 2026-12-09 | 0 | 🏛️ | Dónde vive la llave de la API |
| 5 | 2026-12-09 | 0 | 🏛️ | Elección del modelo: Haiku |
| 6 | 2026-12-09 | 0 | 🏛️ | Chat con herramientas: bucle manual |
| 7 | 2026-12-09 | 0 | 💡 | Comparación con un "mini agente" de referencia |
| 8 | 2026-12-09 | 0 | 🧪 | Revisión de secretos antes de subir a git |
| 9 | 2026-12-09 | 0 | 🏛️ | Reglas de negocio en código, no en el prompt |
| 10 | 2026-12-09 | 0 | 💥 | Huecos encontrados al probar los reembolsos |

---

## 1. 🏛️ Datos en memoria detrás de un repositorio

**Contexto:** se necesitaba consultar pedidos, pero aún no hay base de datos.

**Decisión:** los pedidos son objetos Python en memoria (`RepositorioPedidosEnMemoria`), pero la lógica
(`servicio.py`) no los toca directamente: los pide a un `RepositorioPedidos`, que es solo una "interfaz"
(un `Protocol` con el método `obtener_todos()`).

**Alternativas:**
- Una lista global usada directamente desde las funciones → más simple hoy, pero al llegar la base de datos
  habría que reescribir toda la lógica.
- Montar la base de datos desde el inicio → más trabajo antes de validar qué se necesita.

**Concepto para aprender — Patrón Repositorio:** separa *qué datos necesito* de *dónde están guardados*.
Cambiar memoria por SQL significa escribir otra clase con el mismo método, sin tocar la lógica.
Costo conocido: hoy los filtros se aplican en Python sobre *todos* los pedidos; con muchos datos habrá
que mover los filtros a la consulta SQL.

**Otras decisiones pequeñas:**
- `@dataclass(frozen=True)`: los pedidos no se pueden modificar por accidente.
- Dinero en `Decimal`, nunca `float`: `0.1 + 0.2` en `float` da `0.30000000000000004`; con dinero eso es inaceptable.

---

## 2. 💡 ¿Una función de consulta es un MCP?

**Pregunta:** ¿la función `consultar_pedidos` es un MCP?

**Respuesta:** no. Es lógica de negocio normal. **MCP (Model Context Protocol)** es un *protocolo*: un servidor
que publica funciones en un formato estándar para que cualquier cliente de IA (Claude Desktop, Claude Code, etc.)
las descubra y use.

**Concepto para aprender:** hay tres capas distintas que se suelen confundir:
1. **La función** (`consultar_pedidos`) → lógica de negocio.
2. **La herramienta (tool)** → la descripción de esa función que se le envía a Claude en la API
   (nombre, descripción, esquema de entrada). Es lo que hacemos hoy en `asistente/herramientas.py`.
3. **El servidor MCP** → envuelve funciones como herramientas en un protocolo estándar, para que
   *otras* aplicaciones de IA las usen sin que tú escribas el bucle.

La misma función puede exponerse por las tres vías sin cambiarla.

---

## 3. 🧪 Rediseño del modelo pensando en el helpdesk

**Contexto:** la primera versión del pedido tenía `id` y `cliente` como texto. Al aclarar que el sistema es un
helpdesk (agentes de soporte resolviendo casos de clientes), el modelo se quedó corto.

**Cambio:**
- `id` interno → `numero` visible (`PED-0001`): es lo que el cliente le dice al agente.
- `cliente: str` → `Cliente` con nombre, email, teléfono: el cliente se identifica por cualquiera de ellos.
- Nuevos campos útiles para resolver casos: guía de envío, fecha de entrega estimada, dirección, método de pago.
- Búsqueda por `texto` libre que revisa número, nombre, email y teléfono a la vez.
- Se agregó un pedido de ejemplo con entrega vencida (PED-0002), porque es el caso típico de reclamo.

**Concepto para aprender:** el modelo de datos se diseña desde **quién lo usa y para qué**. El mismo "pedido"
se modela distinto para un sistema de facturación que para un helpdesk.

---

## 4. 🏛️ Dónde vive la llave de la API

**Decisión:** la llave va en un archivo `.env` (ignorado por git). Se publica una plantilla `.env.example` sin
valores, y solo `config.py` lee la configuración.

**Alternativas:**
- Escribir la llave en el código → se sube a git y queda expuesta para siempre en el historial.
- Variables de entorno del sistema → funciona, pero es más difícil de configurar para quien clona el proyecto.

**Concepto para aprender:**
- **Un solo punto de configuración** (`config.py`): si mañana la llave viene de un gestor de secretos, se cambia en un solo lugar.
- **Fallar con un mensaje claro** (`requerir_api_key()`) es mejor que un error críptico de la API.
- Si una llave se sube por error, **hay que revocarla**: borrarla del repositorio no basta, porque queda en el historial.

---

## 5. 🏛️ Elección del modelo: Haiku

**Contexto:** se propuso inicialmente Opus (el modelo más capaz de uso general).

**Decisión (del usuario):** usar **Haiku** (`claude-haiku-5-5`).

**Por qué:** las tareas del helpdesk (entender una pregunta, elegir una herramienta, resumir el resultado) son
simples. Haiku es mucho más barato y rápido. Como referencia: Haiku 5.5 cuesta $0,10 / $0,50 por millón de tokens
de entrada/salida, frente a $4 / $20 de Opus 5.5.

**Concepto para aprender:** elegir modelo es un balance entre **capacidad, costo y velocidad**. Se empieza con el más
pequeño que cumpla y se sube solo si las pruebas muestran que no alcanza. Por eso el modelo es configurable
(`ANTHROPIC_MODEL` en `.env`): se puede comparar sin tocar código.

---

## 6. 🏛️ Chat con herramientas: bucle manual

**Contexto:** el usuario quiere un chat para ir probando las funciones del sistema conversando.

**Decisión:** chat en terminal (elegido por el usuario) donde Claude usa las funciones como **herramientas**.

**Cómo funciona (el "bucle agéntico"):**
1. Se envía a Claude el mensaje + la lista de herramientas disponibles.
2. Si Claude responde con `stop_reason = "tool_use"`, pide ejecutar una herramienta.
3. **Nuestro código** la ejecuta y le devuelve el resultado (`tool_result`).
4. Se vuelve al paso 1 hasta que Claude responde con texto final.

**Alternativas:**
- **Tool Runner del SDK** (`client.beta.messages.tool_runner`): el SDK hace el bucle por ti. Se descartó por ahora
  porque está en beta y porque el bucle manual deja ver cada paso, lo que sirve para aprender.
- Interfaz web (Streamlit): más vistosa, pero más trabajo. Se dejó para después.

**Detalles importantes:**
- **La API no tiene memoria.** Claude "recuerda" la conversación solo porque reenviamos todo el historial en cada llamada.
- Se guarda `response.content` **completo** en el historial, no solo el texto: incluye los pedidos de herramientas
  y bloques internos que Claude necesita para mantener el contexto.
- Tope de 10 pasos por mensaje (`MAX_PASOS_POR_MENSAJE`) para evitar bucles infinitos.
- La lógica del chat (`asistente/`) no depende de la terminal (`chat.py`): una web futura reutiliza lo mismo.
- `effort: "low"`: le indica a Claude que piense poco; las consultas son simples.

**Concepto para aprender:** **Claude nunca ejecuta nada.** Solo *pide* ejecutar herramientas. Quien ejecuta
(y quien puede negarse) es tu código. Ese es el punto de control de todo el sistema (ver entrada 9).

---

## 7. 💡 Comparación con un "mini agente" de referencia

**Contexto:** se comparó el proyecto con un ejemplo de "mini agente" de tres puntos: (1) llamar a Claude,
(2) bucle de herramientas, (3) una regla en código que bloquea reembolsos grandes.

**Resultado:** los puntos 1 y 2 ya estaban cubiertos con la misma lógica. Faltaba el punto 3: no había
ninguna herramienta que *hiciera* algo (solo consultas), ni reglas de negocio. Esto llevó a la entrada 9.

**Concepto para aprender:** hay dos tipos de herramientas con riesgos muy distintos:
- **De lectura** (consultar): si Claude se equivoca, el peor caso es una respuesta incorrecta.
- **De acción** (reembolsar, cambiar estados): si Claude se equivoca, hay consecuencias reales.
  Estas necesitan **controles en código**.

---

## 8. 🧪 Revisión de secretos antes de subir a git

**Qué se hizo:** antes del primer commit se revisó qué iba a subir git: `.env` estaba ignorado, `.env.example`
tenía la llave vacía y no había llaves en el código. Se reforzó `.gitignore` con:
- `.env.*` con excepción `!.env.example` (cubre variantes como `.env.local`).
- `.claude/settings.local.json` (permisos personales de Claude Code).
- Cachés de Python, carpetas de editores, archivos del sistema operativo, logs.

**Concepto para aprender:** `.gitignore` solo evita que se *agreguen* archivos nuevos; si un archivo ya fue subido
antes, ignorarlo no lo saca del repositorio. Por eso se revisa **antes** del primer commit.

---

## 9. 🏛️ Reglas de negocio en código, no en el prompt

**Contexto:** se agregó `procesar_reembolso(numero, monto, motivo)`, la primera herramienta que realiza una acción.

**Decisión:** las reglas se validan **en código** (`_validar_reglas_reembolso`) *antes* de registrar el reembolso:
1. Solo pedidos `entregado`.
2. El monto no puede superar el total del pedido.
3. Más de 800.000 COP → bloqueado: requiere aprobación de un supervisor.

Si una regla bloquea, se lanza `ReglaBloqueada`, la terminal muestra `[regla] BLOQUEADO ...` y Claude recibe
el motivo como error (`is_error`), para explicárselo al agente.

**Alternativa descartada:** escribir las reglas en el prompt de sistema ("no reembolses más de 800.000").
Un prompt es una *instrucción*, no una *garantía*: el modelo puede equivocarse, malinterpretar o ser convencido
por un usuario insistente.

**Concepto para aprender:** **el prompt guía, el código garantiza.** Todo lo que *no debe pasar nunca* va en código,
en el punto donde se ejecuta la acción. A este patrón de "revisar antes de ejecutar" se le suele llamar *guardrail* o *hook*.

**Detalle de diseño:** `asistente/` no imprime en pantalla; avisa a la interfaz con un *callback*
(`al_bloquear_regla`) y la interfaz decide cómo mostrarlo. Así la misma lógica sirve para terminal o web.

---

## 10. 💥 Huecos encontrados al probar los reembolsos

Al probar las reglas con casos simulados (sin llamar a la API) aparecieron tres problemas:

**a) No había cómo probar la regla de 800.000.**
Ningún pedido de ejemplo estaba `entregado` y costaba más de 800.000; la regla 1 o la 2 bloqueaban siempre antes.
→ Se agregó PED-0005 (entregado, 1.500.000 COP).
*Aprendizaje:* los datos de prueba deben diseñarse para que **cada regla se pueda activar por separado**.

**b) Reembolsos repetidos podían superar el total.**
Con la regla tal como estaba escrita ("el monto no puede superar el total"), un pedido de 410.000 aceptaba
un reembolso de 300.000 y luego otro de 300.000: 600.000 en total.
→ La regla ahora compara contra lo **disponible** (total − ya reembolsado).
*Aprendizaje:* una regla que parece obvia en una sola operación puede fallar al **repetirse**.
Hay que probar secuencias, no solo casos aislados.

**c) Ambigüedad en el límite exacto.**
¿800.000 justos pasan o se bloquean? Se interpretó "supera" como `> 800.000`, así que 800.000 pasa.
*Aprendizaje:* los límites exactos (`>` vs `>=`) son fuente clásica de errores; hay que probarlos explícitamente.

**Pendiente de decidir** (en `CLAUDE.md`): si Claude debe confirmar con el agente antes de reembolsar
(hoy ejecuta en cuanto se lo piden), si un reembolso total cambia el pedido a `devuelto`, y cómo se aprueba
un reembolso que requiere supervisor.
