# Helpdesk de pedidos

Asistente de soporte (helpdesk) que atiende directamente a los **clientes** de una tienda de
venta de productos, no a usuarios internos. Con la API de Claude, el cliente consulta sus pedidos
y resuelve sus casos (reclamos, consultas de envío, devoluciones, etc.) conversando en un chat.

@docs/forma-de-trabajo.md

## Stack y ejecución

- Python 3.14. Dependencias en `requirements.txt` → `pip install -r requirements.txt`
- Crear o restaurar la base de datos: `python scripts/seed.py` (**borra** `andina.db` y la deja con los datos de prueba)
- Chat con Claude para probar las funciones: `python chat.py` (`/nuevo` reinicia, `/salir` termina)
- Agente con el Claude Agent SDK, por la puerta MCP: `python -m agente` (`/nuevo`, `/salir`). Usa la API (cuesta).
  Al arrancar comprueba, sin costo, que solo ve las 5 herramientas de `andina` (~15 s); si ve otras, no arranca.
  Antes de cada reembolso pregunta en la consola "¿Confirmas…? (s/n)": solo `s` lo deja seguir. La auditoría de
  herramientas queda en `registros/agente_auditoria.log` (JSON por línea; no va a git).
- Demo sin IA: `python main.py` (usa los datos en memoria, no la base)
- Pruebas automáticas: `python -m pytest` (no llaman a la API ni tocan `andina.db`: cada prueba usa una base temporal
  sembrada con `scripts/seed.py`). Correrlas después de cambiar herramientas, reglas, el servidor MCP, los resources o el hook.
- Evaluación de selección de herramientas: `python evals/seleccion_herramientas.py [--repeticiones N]`.
  ⚠️ **Llama a la API de Claude y cuesta** (necesita `ANTHROPIC_API_KEY`; ~45 llamadas a Haiku con 3 repeticiones).
  No corre con `pytest`. Meta: 90 % de aciertos. Correrla después de cambiar el prompt (`SISTEMA` en `asistente/prompt.py`) o las descripciones
  de las herramientas.
- Servidor MCP: `python -m mcp_server` (stdio; no necesita `ANTHROPIC_API_KEY`). No se usa a mano: lo arranca
  un cliente MCP. Está registrado en `.mcp.json` como `andina`; en Claude Code se revisa con `/mcp`.
  - **Qué Python usa:** `.mcp.json` ejecuta `${ANDINA_PYTHON:-python}`. Si la variable de entorno `ANDINA_PYTHON`
    no está definida, usa el `python` del `PATH` (como siempre). Si está definida, usa ese intérprete. Sirve cuando
    las dependencias (`requirements.txt`) están instaladas en un Python que no es el primero del `PATH`, por ejemplo
    un entorno virtual.
  - Ejemplo en Windows (PowerShell): `$env:ANDINA_PYTHON = "C:\ruta\al\proyecto\.venv\Scripts\python.exe"`
  - Ejemplo en Mac/Linux: `export ANDINA_PYTHON="/ruta/al/proyecto/.venv/bin/python"`
  - Debe definirse **antes de abrir Claude Code**, en la misma terminal (o de forma permanente en el sistema):
    Claude Code lee la variable al arrancar el servidor.
  - **Cómo reconocer el problema:** si `/mcp` muestra `andina` como fallido y el error dice `No module named mcp`
    (o `No module named ...` de otra dependencia), Claude Code está usando un Python sin las dependencias. Se arregla
    definiendo `ANDINA_PYTHON` con el Python correcto, o instalando `requirements.txt` en el Python del `PATH`.

## Estructura

```
.claude/rules/    # Reglas para Claude Code que se cargan según la carpeta
.claude/skills/   # Skills de Claude Code (ej. /nueva-herramienta)
.claude/hooks/
  proteger_andina.py # Hook PreToolUse (Bash y PowerShell): bloquea escrituras en andina.db; pide permiso para el seed
.claude/settings.json # Permisos (allow / ask / deny) y registro de hooks; compartido en git
pedidos/
  modelos.py      # Cliente, Pedido, ItemPedido, EstadoPedido
  repositorio.py  # RepositorioPedidos (interfaz) + implementación en memoria con datos de ejemplo
  repositorio_sql.py # RepositorioPedidosSQL: misma interfaz, sobre SQLite
  reembolsos.py   # Reembolso + RepositorioReembolsos (interfaz, en memoria y SQL)
  servicio.py     # obtener_pedido(numero), consultar_pedidos(texto, estado, desde, hasta)
base_datos/
  esquema.sql     # Tablas de andina.db
  conexion.py     # conectar(ruta), verificar(ruta), a_pesos(monto)
scripts/
  seed.py         # Crea andina.db con datos de prueba y casos difíciles
asistente/
  herramientas.py # Funciones de la app expuestas a Claude como herramientas (tools)
  sesion.py       # Sesion: cliente verificado e intentos fallidos (una por conversación o por proceso MCP)
  prompt.py       # SISTEMA y prompt_sistema(): el prompt, una sola fuente para el chat y el agente
  chat.py         # AsistenteHelpdesk: conversación + bucle de herramientas (independiente de la interfaz);
                  # pedir_respuesta(): la única definición de la llamada a Claude (la usan el chat y evals/)
agente/           # Agente con el Claude Agent SDK (python -m agente); se conecta al MCP andina
  configuracion.py # crear_opciones(): mínimo privilegio y hooks; comprobar_herramientas() e inspeccionar() al arrancar
  hooks.py        # PreToolUse: confirmación del reembolso en la consola; PostToolUse(Failure): auditoría (lista blanca)
  consola.py      # Chat de consola del agente
mcp_server/
  __main__.py     # Entrada: python -m mcp_server
  servidor.py     # Servidor MCP (stdio): publica herramientas de DEFINICIONES y ejecuta con herramientas.ejecutar();
                  # publica los resources de RECURSOS (solo lectura)
  recursos/       # Textos de los resources (text/markdown):
    politica_reembolsos.md # andina://politica-reembolsos (solo reglas que el código aplica hoy)
    faqs.md       # andina://faqs (preguntas frecuentes; no prometer nada que el sistema no haga)
tests/
  conftest.py     # Base temporal sembrada por prueba; reemplaza _repo_pedidos/_repo_reembolsos; vigila andina.db
  test_reglas_reembolso.py # Reglas de reembolso (bordes del límite, total, motivo, no entregado)
  test_tipos_error.py      # validacion, no_encontrado, regla_negocio, transitorio, interno; vacío no es error
  test_servidor_mcp.py     # Cliente MCP por stdio: herramientas, resources y URI desconocida
  test_politica_codigo.py  # El .md de la política coincide con el código; descripciones sin cifras
  test_nombres_herramientas.py # Nombres alineados: DEFINICIONES, _EJECUTORES, HERRAMIENTAS_EXPUESTAS, settings.json
  test_hook_andina.py      # Hook proteger_andina: deny / ask / pasa, con el JSON de Claude Code; deny y hook en settings
  test_identidad.py        # Verificación, mensajes sin pistas, bloqueo, las dos Ana Gómez, identidad_requerida
  test_datos_de_prueba.py  # docs/datos-de-prueba.md coincide con el seed
  test_agente_configuracion.py # Agente: solo las 5 de andina, sin configuraciones, modelo, prompt de una sola fuente
  test_agente_hooks.py     # Confirmación (s ejecuta; n, vacío u otra bloquean; las demás no preguntan) y auditoría
pytest.ini        # testpaths = tests, pythonpath = .
evals/
  seleccion_herramientas.py # 15 casos: ¿Claude elige la herramienta correcta? Usa la API (cuesta); no es pytest
.mcp.json         # Registro del servidor MCP "andina" para Claude Code (sin secretos)
config.py         # Única fuente de configuración (lee .env)
chat.py           # Interfaz de chat en terminal
main.py           # Demo manual sin IA
bitacora.md       # Decisiones, experimentos y aprendizajes del proyecto
docs/
  forma-de-trabajo.md # Forma de trabajo con Claude Code (importada en CLAUDE.md con @)
  datos-de-prueba.md  # Email y pedidos de cada cliente del seed, para verificar a mano (no se importa aquí)
```

## Chat y herramientas de Claude

- Claude decide qué herramienta usar; la app la ejecuta y le devuelve el resultado.

## Reembolsos

- Solo pedidos en estado `entregado`.
- Solo dentro de los 30 días siguientes a `fecha_entrega` (el día 30 se permite, el 31 no; `PLAZO_REEMBOLSO_DIAS`).
- Nunca más del total del pedido, contando reembolsos previos.
- Nunca más del valor de los productos retornables del pedido, contando reembolsos previos.
- Más de 800.000 COP acumulados en el pedido requiere aprobación de un supervisor.
- El detalle del pedido muestra `estado_reembolso` (`ninguno` / `parcial` / `total`), `disponible_para_reembolso`,
  `motivo_no_disponible` (null si hay disponible; si es 0, la regla que lo impide) y `reembolsable_hasta` (último día
  del plazo; null sin fecha de entrega), calculados con las mismas reglas; no se guardan en la base (bitácora #47).
- "Hoy" para el plazo es `_hoy()` en `asistente/herramientas.py`; las pruebas lo fijan en `HOY_PRUEBAS` (`tests/conftest.py`),
  también en el servidor MCP que arrancan en otro proceso (`ARRANQUE_CON_HOY_FIJO` en `tests/test_servidor_mcp.py`).
  Ninguna prueba debe depender de la fecha real.

## Convenciones

- Las reglas por carpeta están en `.claude/rules/`: `datos.md` (`pedidos/`, `base_datos/`, `scripts/`) y `asistente.md` (`asistente/`).
  Se cargan solas al trabajar con esos archivos; no repetirlas aquí.
- El chat usa los repositorios SQL, que se eligen en `asistente/herramientas.py` (`_repo_pedidos`, `_repo_reembolsos`)
  y se pasan al servicio con `repositorio=`.
- **Dinero:** siempre en `Decimal`, nunca `float`.
- **Reglas de negocio:** siempre en código, nunca solo en el prompt.
  - **Tercera puerta (cerrada en la etapa 3.1, bitácora #35 y #43):** no se escribe en `andina.db` desde la terminal;
    los cambios pasan por las herramientas (MCP o chat). Lo hacen cumplir los `deny` de `.claude/settings.json`
    (`sqlite3`, `Edit`/`Write` sobre `andina.db`) y el hook `.claude/hooks/proteger_andina.py` (Bash y PowerShell:
    bloquea escrituras, pide permiso para `scripts/seed.py`). El hook solo ve el texto del comando: no reemplaza la
    protección de fondo, que estaría en la base de datos.
- Los pedidos se identifican ante el cliente por `numero` (ej. `PED-0001`).
- **Identidad del cliente (etapa 3.3, bitácora #45):** las herramientas usan el `cliente_id` de la sesión verificada,
  **nunca** uno enviado por Claude.
  - `verificar_identidad(email, numero_pedido)` guarda el cliente en la `Sesion` (chat: una por conversación; MCP:
    una por proceso). Si no coincide: "Los datos no coinciden", sin decir cuál falló. 3 intentos fallidos bloquean la
    verificación en esa sesión.
  - Sin verificación, las demás herramientas responden `identidad_requerida`. Un pedido de otro cliente responde
    `no_encontrado`, igual que uno inexistente. `buscar_pedidos` y `contar_pedidos_por_estado` solo ven al cliente
    verificado (ya no reciben `texto`).
  - Datos para probar a mano: `docs/datos-de-prueba.md`.

## Configuración y secretos

- La llave de Claude va en `.env` como `ANTHROPIC_API_KEY` (plantilla en `.env.example`).
- `.env` está en `.gitignore`: **nunca** subirlo ni escribir la llave en código.
- Se accede solo vía `config.py` (`config.requerir_api_key()`, `config.ANTHROPIC_MODEL`).

## Fases

**Fase actual: Fase 3 en curso.** Etapas 3.1 a 3.4b terminadas; la 3.5 empieza cuando el usuario lo indique. Las fases
siguientes las define el usuario cuando corresponda.

| Fase | Alcance | Estado |
|------|---------|--------|
| 0 | Base del proyecto: consulta de pedidos en memoria, configuración de la llave de Claude, chat en terminal con Claude (Haiku) usando herramientas, y `procesar_reembolso` con reglas de negocio en código | ✅ Terminada |
| 1 | Base de datos SQLite (`andina.db`) con tablas `clientes`, `productos`, `pedidos`, `items_pedido`, `reembolsos` y `tickets`; script `scripts/seed.py` con casos difíciles sembrados; `RepositorioPedidosSQL` y `RepositorioReembolsos` (en memoria y SQL) sin modificar `pedidos/servicio.py`; y configuración de Claude Code (`.claude/rules/` y skills `/nueva-herramienta` y `/revisar-herramienta`) | ✅ Terminada |
| 2 | Servidor MCP local (carpeta `mcp_server/`) que expone las herramientas actuales (`buscar_pedidos`, `obtener_detalle_pedido`, `procesar_reembolso`, `contar_pedidos_por_estado`) reutilizando la lógica de `asistente/herramientas.py`, sin duplicarla; resources de solo lectura con la política de reembolsos y devoluciones y las preguntas frecuentes; errores estructurados para el cliente MCP (`isError`, tipo de error, si se puede reintentar y mensaje claro); registro del servidor en `.mcp.json` del proyecto, sin secretos escritos (variables con `${VAR}`); y pruebas de las herramientas y de que Claude elige la herramienta correcta | ✅ Terminada |
| 3 | Agente del helpdesk con el Claude Agent SDK sobre el servidor MCP `andina`, con identidad del cliente, devoluciones, escalado y sesiones. Por etapas (ver abajo) | 🔄 En curso |
| 4+ | Por definir por el usuario | ⏳ |

**Fuera del alcance de la Fase 2:** autenticación real, servidor por HTTP o en la nube, y prompts de MCP.

### Etapas de la Fase 3

Se implementa **una etapa a la vez**, y solo cuando el usuario la inicia.

| Etapa | Alcance | Estado |
|-------|---------|--------|
| 3.1 | Tercera puerta: permiso `deny` y hook en Claude Code para que no se escriba en `andina.db` desde la terminal (hook también para PowerShell) | ✅ Terminada |
| 3.2 | Devoluciones en código (30 días desde la entrega, productos no retornables) y en el resource de política; `disponible_para_reembolso` (antes `disponible_sin_supervisor`, #47), su motivo y `estado_reembolso` calculados en el detalle del pedido | ✅ Terminada |
| 3.3 | Identidad del cliente: `verificar_identidad`, `cliente_id` de la sesión verificada (nunca enviado por Claude) y manejo de nombres repetidos | ✅ Terminada |
| 3.4a | Agente básico con el Claude Agent SDK que se conecta al servidor MCP `andina` por stdio, con mínimo privilegio (solo sus 5 herramientas, sin configuraciones del proyecto ni del usuario), sin hooks | ✅ Terminada |
| 3.4b | Hooks `PreToolUse` (confirmación del reembolso en la consola) y `PostToolUse` (auditoría) en el agente | ✅ Terminada |
| 3.5 | Escalado y handoff en JSON | ⏳ |
| 3.6 | Sesiones | ⏳ |
| 3.7 | Evaluación de 20 casos (meta: 80 % resueltos en el primer contacto) | ⏳ |
| 3.8 | Cierre de la fase | ⏳ |

**Fuera del alcance de la Fase 3:** interfaz web, canales reales (correo, WhatsApp, etc.) y varios agentes.

**Nota de cierre de la Fase 2:** el resource de política cubría solo **reembolsos**. Las reglas de devolución (30 días,
productos no retornables) se agregaron en la etapa 3.2, primero en código y después en el texto.

## Decisiones tomadas

- El asistente atiende a los **clientes** directamente, no a agentes internos.
- Un **caso** es un **ticket**: categoría, estado (`abierto` / `escalado` / `resuelto`) y pedido asociado.
- Claude resuelve casos, procesa reembolsos dentro de las reglas y **escala el resto**.
- Moneda: **COP**. Operación en Colombia.
- Base de datos: **SQLite** (`andina.db`). No se sube a git: se regenera con `scripts/seed.py`.
- En la Fase 1, `tickets` es solo una tabla con datos de prueba: Claude **no** puede crear ni modificar tickets.
- Interfaz: chat en terminal; la lógica del chat vive en `asistente/` para reutilizarla en una web después.
- `effort: "low"` en el chat: las consultas son simples y así responde más rápido y barato.
- Modelo de Claude: **Haiku** (`claude-haiku-5-5`), elegido por el usuario por ser el más óptimo en costo/velocidad
  para las necesidades del helpdesk. No usar Opus. Se puede cambiar con `ANTHROPIC_MODEL` en `.env`.
- El chat de la terminal sigue llamando a las herramientas directamente. El servidor MCP es una segunda puerta a la
  misma lógica, para que la usen clientes MCP como Claude Code.
- MCP: SDK oficial de MCP para Python; transporte local por stdio.
- MCP: lo que el servidor *hace* (herramientas) va como **tools**; lo que es contenido de consulta (políticas, FAQs)
  va como **resources**.
- MCP: los textos de la política de reembolsos y devoluciones y de las preguntas frecuentes viven como archivos
  `.md` en `mcp_server/recursos/` (`politica_reembolsos.md`, `faqs.md`). El servidor los expone como resources.
  No van en la base de datos.
- MCP: el servidor aplica las mismas reglas de reembolso que el chat, porque llama a las mismas funciones de
  `asistente/herramientas.py`. Ninguna puerta de entrada se salta las reglas.
- MCP: los resources son `andina://politica-reembolsos` y `andina://faqs` (`text/markdown`). Si una regla de
  reembolso cambia en el código, se actualiza también `politica_reembolsos.md`: el texto describe, el código decide.
- Fase 3: el agente nuevo se construye con el **Claude Agent SDK** y se conecta al servidor MCP `andina`.
  `chat.py` (y `asistente/chat.py`) se **conserva como referencia**: no se borra ni se reemplaza.
- Reembolsos: Claude **debe confirmar con el cliente** antes de procesar un reembolso: resume pedido, monto y motivo
  y espera una confirmación explícita. En el **agente, la garantía la da el código** (3.4b, bitácora #48): un hook
  `PreToolUse` sobre `procesar_reembolso` le pregunta al cliente en la consola; solo `s` deja seguir, y la respuesta
  no pasa por el modelo. La instrucción del prompt se mantiene como capa de texto. `chat.py` (referencia) sigue solo
  con el prompt.
- Agente (3.4b): la confirmación usa un **hook `PreToolUse`**, no el callback de permisos (`can_use_tool`): el hook
  corre antes que las reglas de permisos y su `deny` gana siempre; el callback no se llama para herramientas de
  `allowed_tools`. Falla cerrado (`on_failure="block"`; 5 minutos para responder).
- Agente (3.4b): **auditoría** con hooks `PostToolUse` y `PostToolUseFailure`: herramienta, entrada filtrada por una
  **lista blanca** (email enmascarado) y si fue error. Nunca guarda la respuesta de la herramienta. Va a un archivo,
  nunca a stdout.
- Reembolsos: un reembolso **no cambia el estado del pedido**. `estado_reembolso` (`ninguno`, `parcial`, `total`)
  se **calcula** a partir de la tabla `reembolsos` y **no se guarda** en la base.
  `estado_reembolso` compara lo reembolsado con el **total del pedido**, no con el máximo reembolsable.
- Reembolsos (simplificación, etapa 3.2): un producto **no retornable** no se reembolsa por este canal, **aunque
  llegue defectuoso**. El caso real (reparar o reembolsar un personalizado dañado) se deberá escalar (etapa 3.5).
- Reembolsos: un pedido `entregado` sin `fecha_entrega` se bloquea, porque no se puede verificar el plazo.
- Agente (3.4a): **mínimo privilegio**. Solo el servidor MCP `andina` (`strict_mcp_config`) y sus 5 herramientas
  (`tools=[]`, ninguna integrada); sin configuraciones de archivos (`setting_sources=[]`, sin skills, subagentes ni
  memoria automática); trabaja en una carpeta temporal fuera del proyecto; modelo desde `config`. Si al arrancar ve
  otras herramientas, no atiende (`ConfiguracionInsegura`).
- Prompt: **una sola fuente**, `asistente/prompt.py`, para el chat y el agente.
- Identidad: se verifica con **email + número de uno de sus pedidos**; nunca solo con el nombre (hay homónimos).
- Identidad: **sin modo administrador ni token de superacceso** en las herramientas. El acceso del personal, si
  algún día se necesita, irá en herramientas separadas.
- Identidad (límite aceptado): email + pedido es un dato que se conoce, no autenticación real; y el contador de
  intentos vive en la sesión, así que `/nuevo` o reiniciar el servidor MCP lo reinicia.

## Preguntas abiertas

- Pendiente: las fechas del seed son **fijas**. Con la regla de 30 días, los pedidos sembrados van saliendo del plazo
  en el chat real (PED-0008, desde el 2026-12-20). Las pruebas no se afectan (usan `HOY_PRUEBAS`). Decidido en la
  etapa 3.2: no cambiar el seed por ahora.