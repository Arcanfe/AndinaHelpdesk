---
paths:
  - "asistente/**"
---

# Reglas del asistente

## Chat y herramientas

- Claude (vía API) decide qué herramienta usar según lo que escribe el cliente; la app ejecuta la función
  y le devuelve el resultado en JSON.
- Bucle de herramientas manual con `client.messages.create`; el historial guarda `response.content` completo.
- El prompt de sistema está en `asistente/prompt.py` (`SISTEMA`, `prompt_sistema()`): una sola fuente para el chat y el
  agente (`agente/`). No copiarlo en otro archivo (lo revisa `tests/test_agente_configuracion.py`). Incluye: no inventar
  datos, responder en español, montos en COP, verificar identidad y confirmar el reembolso antes de procesarlo.
  En el agente, la confirmación del reembolso y de la cancelación (4.3a) la **garantiza el hook** `PreToolUse` de
  `agente/hooks.py`; el prompt es solo la capa de texto. No quitar el hook confiando en el prompt.
- **Herramientas:** cada una tiene su definición en `DEFINICIONES` (nombre, descripción, `input_schema`)
  y su ejecutor en `_EJECUTORES`, ambos en `asistente/herramientas.py`.
- **Nombres de herramientas:** solo letras (sin tildes ni ñ), números, guion (`-`) y guion bajo (`_`).
  El nombre de la definición y la clave en `_EJECUTORES` deben ser iguales.

## Errores

- Un error de herramienta se lanza como `ErrorHerramienta` o una de sus subclases. La clase define el tipo:

  | Clase | `tipo` | `reintentable` | Cuándo |
  |---|---|---|---|
  | `ErrorHerramienta` | `validacion` | no | Dato mal escrito o faltante, argumento desconocido, herramienta inexistente |
  | `PedidoNoEncontrado` | `no_encontrado` | no | El pedido no existe **o es de otro cliente** (mismo mensaje) |
  | `IdentidadRequerida` | `identidad_requerida` | no | La sesión no tiene cliente verificado; el mensaje dice qué datos pedir |
  | `VerificacionFallida` | `verificacion_fallida` | no | `verificar_identidad`: datos que no coinciden, el fallo que bloquea y todo intento ya bloqueado (un solo tipo) |
  | `ReglaBloqueada` | `regla_negocio` | no | Una regla de negocio impide la operación |
  | `ErrorTransitorio` | `transitorio` | **sí** | La base de datos no está disponible |
  | `ErrorInterno` | `interno` | no | Cualquier otra excepción: un error de programación de la app |

- El chat y el MCP devuelven **el mismo JSON**, siempre con `is_error` / `isError`:
  `{"error": {"tipo": ..., "reintentable": ..., "mensaje": ...}}`. Se arma solo con `e.a_json()`; no armarlo a mano
  ni agregarle prefijos al mensaje.
- El tipo se decide al lanzar el error en `asistente/herramientas.py`, nunca en la puerta (chat o MCP).
- Antes de ejecutar, `ejecutar()` revisa la entrada contra el `input_schema` de `DEFINICIONES` (`_validar_datos`):
  datos desconocidos, obligatorios faltantes, tipo (`string` / `number`) y valores de `enum`. El mensaje, en
  español, dice cómo corregir. Un opcional en `null` cuenta como no enviado. Los mensajes de error **nunca**
  muestran nombres internos (como `_buscar_pedidos`) ni texto de Python.
- **Solo se atrapan los errores esperados.** Un dato mal enviado se detecta *antes* de ejecutar, no atrapando
  `TypeError` / `ValueError` después: esas excepciones también salen de errores de programación.
- `ejecutar()` convierte los errores de SQLite en `ErrorTransitorio`. Cualquier otra excepción que no sea
  `ErrorHerramienta` es `ErrorInterno`: a quien llama le llega un mensaje genérico y el detalle, con traceback,
  va al registro (`log.exception`, por stderr).
- **Un resultado vacío no es error:** 0 pedidos se devuelve como resultado normal (`{"cantidad": 0, ...}`).
- Con `ReglaBloqueada`, el asistente avisa a la interfaz con `al_bloquear_regla` y la terminal muestra `[regla] BLOQUEADO`.

## Identidad y sesión

- `ejecutar(nombre, entrada, sesion)`: la sesión (`asistente/sesion.py`) es **obligatoria** y la crea la puerta
  (chat: una por conversación; MCP: una por proceso). Nunca hay sesión global en `herramientas.py`.
- Los ejecutores reciben la sesión como primer argumento: `def _mi_herramienta(sesion, ...)`.
- **Toda herramienta exige un cliente verificado**, salvo las de `_SIN_IDENTIDAD` (`verificar_identidad` y
  `escalar_a_humano`). La comprobación es central, en `ejecutar()`: una herramienta nueva queda protegida sin hacer nada.
- `escalar_a_humano` sin identidad: quien no puede verificarse también necesita una salida. Por eso, sin sesión
  verificada **no consulta la base** (ni para comprobar que un pedido existe), exige un `contacto` declarado y lo
  limita `MAX_ESCALADOS_POR_SESION`. Agregar otra herramienta a `_SIN_IDENTIDAD` exige el mismo cuidado.
- `Sesion.escalados` guarda caso → ticket: repetir el mismo caso devuelve el ticket existente, sin crear otro.
- Ningún `input_schema` recibe `cliente_id`. Los pedidos se obtienen con `_pedidos_del_cliente` /
  `_pedido_del_cliente`, nunca con `consultar_pedidos` / `obtener_pedido` directo en un ejecutor.
- Los fallos de verificación cuentan para **toda la sesión**: una verificación correcta **no** reinicia
  `intentos_fallidos` (si lo hiciera, intercalar verificaciones propias permitiría fuerza bruta).
- Además, los fallos se cuentan **por email intentado, en la base** (tabla `intentos_verificacion`, etapa 4.2): exista
  o no el email. Con `MAX_FALLOS_POR_EMAIL` fallos en `VENTANA_FALLOS`, `verificar_identidad` rechaza ese email
  **antes de comparar** los datos, con `MENSAJE_EMAIL_BLOQUEADO` (genérico: no dice si el email existe). Los rechazos
  por bloqueo cuentan en la sesión, pero **no** se registran en la tabla.
- En esa tabla **nunca** va el email en texto ni el número de pedido: solo `hash_email()` (`pedidos/intentos.py`,
  HMAC-SHA256 del email normalizado con la llave `config.requerir_clave_intentos()`) y la fecha y hora. "Ahora" se
  obtiene con `_ahora()`, nunca con `datetime.now()` directo: las pruebas lo reemplazan.
- En el agente, una conversación reanudada o bifurcada empieza **sin verificar**, y `crear_hook_reverificacion`
  (`agente/hooks.py`) exige que el cliente escriba de nuevo su email y su pedido. No quitar el hook confiando en el
  prompt: el historial trae los datos viejos (bitácora #50).
- Sin modo administrador ni token de superacceso: el acceso del personal, si se necesita, irá en herramientas aparte.

## Reembolsos: `procesar_reembolso(numero, monto, motivo)`

- Las 5 reglas de negocio están en la sección "Reembolsos" de `CLAUDE.md`. Se implementan en
  `_validar_reglas_reembolso` (`asistente/herramientas.py`) y se validan en ese mismo orden: entregado, plazo, total,
  retornables, supervisor. Todas lanzan `ReglaBloqueada` con el motivo y, cuando aplica, cuánto queda disponible.
- Un pedido `cancelado` también se reembolsa si se pagó (4.3b, bitácora #59): "pagado" lo decide `_cancelado_pagado()`
  con el método de pago (`METODOS_SIN_PAGO_PREVIO`; sin método, no se puede saber y se bloquea). A un cancelado no se
  le aplican el plazo ni los retornables; sí el total y el límite. La rama de cancelado va en el mismo lugar en
  `_validar_reglas_reembolso` y en `_disponibilidad`, con motivos equivalentes.
- El límite de 800.000 COP es la constante `LIMITE_REEMBOLSO_SIN_SUPERVISOR`; el plazo es `PLAZO_REEMBOLSO_DIAS`.
  Si cambia una, se actualiza `mcp_server/recursos/politica_reembolsos.md` (lo revisa `tests/test_politica_codigo.py`).
- "Hoy" se obtiene **siempre** con `_hoy()`, nunca con `date.today()` directo: las pruebas lo reemplazan por una
  fecha fija.
- `_disponibilidad` (que da `disponible_para_reembolso` y `motivo_no_disponible` del detalle) y las reglas comparten
  `_valor_retornable`, `_dias_desde_entrega` y las constantes, y van en el mismo orden: si se agrega una regla, se
  agrega también ahí, con su motivo, para que el detalle nunca prometa algo que las reglas rechacen ni dé otro motivo.
- Un campo que Claude lee se nombra por **lo que es**, no por una de las reglas que lo calculan: Claude saca
  conclusiones del nombre (bitácora #47).
- Además se valida: pedido existente, monto > 0 y motivo no vacío. El monto va en pesos enteros, sin centavos.
- Los reembolsos se guardan en la tabla `reembolsos` mediante `RepositorioReembolsos`.
- Registrar un reembolso **no** cambia el estado del pedido.

## Cancelaciones: `cancelar_pedido(numero, motivo)` (etapa 4.3a, bitácora #58)

- Valida en este orden: pedido del cliente (`_pedido_del_cliente`), motivo no vacío, ya cancelado (`regla_negocio`,
  "ya está cancelado": cancelar dos veces no duplica nada), estado en `ESTADOS_CANCELABLES` (`pendiente`, `pagado`) y,
  si está pagado, `LIMITE_REEMBOLSO_SIN_SUPERVISOR` (si lo supera, no cambia nada y el mensaje pide escalar con
  `supera_autoridad`). **No** pasa por `_validar_reglas_reembolso`: a una cancelación no se le aplican el plazo ni los
  retornables.
- El monto lo calcula `monto_reembolso_cancelacion()`, que también usa el hook de confirmación del agente: una sola
  fuente para la cifra.
- El cambio de estado y el reembolso van en **una sola transacción** (`RepositorioCancelacionesSQL.cancelar`, con
  `UPDATE ... WHERE estado = ?`): o los dos, o ninguno. Nunca registrar el reembolso con `_repo_reembolsos` por
  separado.
- Si cambia una regla de cancelación, se actualiza la sección "Cancelaciones" de `politica_reembolsos.md` (lo revisa
  `tests/test_politica_codigo.py`).
