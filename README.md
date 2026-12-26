# Andina: helpdesk de pedidos con Claude

Un asistente de soporte que atiende a los **clientes** de una tienda inventada (Andina, Colombia, pesos COP):
- consulta sus pedidos;
- verifica su identidad;
- procesa reembolsos y cancelaciones dentro de reglas que están en código;
- escala a una persona lo que no puede resolver.

Alrededor del helpdesk se construyeron un pipeline de extracción de documentos, una investigación con subagentes y un
revisor de código en CI.

El proyecto se hizo **por fases (0 a 6)**, como práctica del examen *Claude Certified Architect – Foundations*:
- [`bitacora.md`](bitacora.md) registra cada decisión, experimento y error, con su número de entrada (#N);
- [`CLAUDE.md`](CLAUDE.md) tiene los comandos completos, la estructura y las decisiones de cada fase.

Todo es inventado: clientes, proveedores, pedidos y documentos. Los correos son de `example.com` o `correo.test`.

## Resumen del proyecto

Los dominios del examen se nombran como en la bitácora (#52):
- **Agéntica**: arquitectura agéntica y orquestación;
- **Herramientas y MCP**: diseño de herramientas e integración MCP;
- **Claude Code**: configuración y flujos de Claude Code;
- **Prompts y salida**: prompts y salida estructurada;
- **Contexto y confiabilidad**: manejo del contexto y confiabilidad.

| Fase | Qué se construyó | Dominios del examen | La lección más importante |
|---|---|---|---|
| 0 | Consulta de pedidos en memoria, la llave en `.env`, un chat en terminal con Haiku y herramientas en un bucle escrito a mano, y `procesar_reembolso` con sus reglas | Agéntica; Herramientas y MCP | **El prompt guía, el código garantiza:** lo que no debe pasar nunca va en código, donde se ejecuta la acción (#9). |
| 1 | SQLite (`andina.db`) detrás de la misma interfaz de repositorio, datos sembrados con casos difíciles, reglas de Claude Code por carpeta y skills | Claude Code; Herramientas y MCP | **Los datos "bonitos" solo prueban que todo va bien:** los casos difíciles muestran dónde se rompe (#13). Una buena separación se nota cuando algo cambia (#12). |
| 2 | Servidor MCP (stdio) como **segunda puerta** a las mismas herramientas, resources de solo lectura, errores estructurados, permisos `allow` / `ask`, pruebas sin API y evaluación de selección de herramientas | Herramientas y MCP; Claude Code; Prompts y salida | **Otra puerta, no otra copia:** el MCP llama a las mismas funciones, y ninguna puerta se salta las reglas. Tools para hacer, resources para leer (#41). |
| 3 | Agente con el **Claude Agent SDK**: identidad verificada en código, hooks de confirmación y auditoría, escalado con handoff, sesiones y evaluación de 20 conversaciones con un cliente simulado | Agéntica; Contexto y confiabilidad; Claude Code | **La garantía la da el código, no el prompt:** la confirmación del reembolso va en un hook que el modelo no puede saltarse, y se reanuda la memoria, no la identidad (#48, #50, #52). |
| 4 | Fechas relativas a hoy, resources para el agente, contador de intentos por email, cancelaciones en una transacción y un **pipeline de extracción** (`tool_use` forzado, few-shot, validación y reintento, Message Batches API) | Prompts y salida; Contexto y confiabilidad | **La validación arregla incoherencias, no datos verosímiles:** un total que no cuadra se corrige en el reintento; un nombre mal leído pasa (#65, #67). Una corrida no basta para comparar variantes (#64). |
| 5 | Investigación con **subagentes**: datos con causas plantadas, un MCP de solo lectura, un coordinador híbrido en paralelo, números verificados contra sus fuentes, fallas y cobertura, y un corrector por procedencia | Agéntica; Herramientas y MCP; Contexto y confiabilidad | **Lo que tiene que cumplirse va en código; lo que hay que juzgar, a un modelo con su salida validada.** "No sumes" en el prompt no bastó; la verificación en código sí (#85, #91). |
| 6 | **Claude Code en CI**: un revisor con `claude -p` validado en código, casos plantados con la verdad por construcción, criterios de severidad, contexto del repo, PRs grandes, revisión incremental, un GitHub Action con separación de privilegios y la autorrevisión | Claude Code; Prompts y salida; Contexto y confiabilidad | **Una medida en el techo no distingue versiones, y acertar la línea no es acertar la razón:** el revisor se mide con casos que puedan fallar y leyendo las razones a mano (#95, #96, #103). |

Las lecciones de cada fase, con sus entradas, están en sus cierres:
- Fase 2: #41;
- Fase 3: #52;
- Fase 4: #67;
- Fase 5: #91;
- Fase 6: #103.

## Estado de la suite

**Pruebas automáticas:** 1511, todas en verde (`python -m pytest`, de 2 a 4 minutos):
- no llaman a la API ni a GitHub;
- no tocan `andina.db`: cada prueba usa una base temporal sembrada con `scripts/seed.py`.

**Evaluaciones** (llaman a la API y cuestan; ninguna corre con `pytest`):

| Evaluación | Comando | Último resultado | Costo aproximado |
|---|---|---|---|
| Selección de herramientas (fase 2) | `python evals/seleccion_herramientas.py` | 84 de 84 (meta 90 %) (#59, #60) | 84 llamadas a Haiku |
| Conversaciones completas del agente (fases 3 y 4) | `python evals/conversaciones.py` | 23 de 23 (meta 80 %) (#67) | unos 0,06 USD |
| Extracción de 50 documentos (fase 4) | `python -m extraccion.extraer` | 99,6-99,7 % por campo en 3 corridas; 3 documentos mal sumados a revisión humana (#65) | unos 0,025 USD (0,0125 por lotes) |
| Investigación con subagentes (fase 5) | `python -m evals.investigacion --config coordinador --corridas 5` | Coordinador 7,2 de 8; un solo agente 6,0 de 8 (#90) | unos 0,09-0,11 USD por investigación |
| Revisor de código (fase 6) | `python -m evals.revision --corridas 5` | Regresión 100 % y difícil 100 %, con 0 falsas alarmas; severidad 90 % y 72-78 % (#102) | unos 0,1-0,3 USD por lote; tope de 1 USD |

Cada comando muestra el costo estimado y pide confirmación (`s`) antes de gastar.

## Instalación

Requisitos:
- Python 3.14;
- para el revisor de código, además, la CLI de Claude Code (`claude`) en el `PATH`.

```bash
pip install -r requirements.txt
cp .env.example .env          # y completa ANTHROPIC_API_KEY y ANDINA_CLAVE_INTENTOS
python scripts/seed.py        # crea la base de datos de prueba
python -m pytest              # sin API
```

`ANDINA_CLAVE_INTENTOS` se genera con `python -c "import secrets; print(secrets.token_hex(32))"`.

## El revisor de código (Fase 6)

### 1. En local

```bash
python -m revision.revisar revision/casos/ejemplo.diff     # o: git diff | python -m revision.revisar - --si
```

- Revisa un diff con `claude -p --bare` y Haiku, sin herramientas, con el diff por stdin.
- Valida la salida en código.
- Guarda todo en `registros/revision/<fecha-hora>/`.
- **Costo:** unos 0,001 USD por diff (0,0008 a 0,003 USD, según su tamaño), con un tope de 0,10 USD por revisión.
- Muestra el costo estimado y pide confirmación.
- `--variante con_repo` le deja leer el repo en una copia limpia, a unas 1,6 veces el costo.

### 2. Su evaluación

```bash
python -m evals.revision --corridas 5 --conjunto regresion            # 60 revisiones, unos 0,04 USD
python -m evals.revision --corridas 5 --conjunto regresion,dificil    # 115 revisiones, unos 0,1 USD
python -m evals.revision --calificar "registros/revision/lote-*"      # recalifica sin API
```

- Corre los casos plantados (regresión R01-R12, difícil D01-D11; también `grandes` e `incremental`).
- Los califica en código: archivo y línea ±3, falsas alarmas y severidad.
- Escribe un reporte en `registros/revision/evaluacion-<fecha-hora>.md`.
- **Tope:** 1 USD por lote.
- `--variantes ejemplos,autorrevision` repite la comparación de la 6.7a: 230 revisiones, 0,28 USD.

### 3. En cada PR (GitHub Actions)

`.github/workflows/revision.yml`:
- revisa cada PR;
- deja un solo comentario con los hallazgos;
- al revisar un commit nuevo, reporta solo lo nuevo.

**Costo:** unos 0,0015 a 0,003 USD por revisión (medido en un PR real, #101).

Necesita una clave **exclusiva para CI** con límite de gasto, guardada como secret `ANTHROPIC_API_KEY`. Cómo crearla,
qué hace cada job y qué pasa con los forks: [`docs/ci.md`](docs/ci.md).

## Otros comandos

El detalle y el costo de cada uno están en `CLAUDE.md`, sección "Stack y ejecución":

| Qué | Comando |
|---|---|
| Chat de prueba con las herramientas | `python chat.py` |
| Agente del helpdesk (Agent SDK, por MCP) | `python -m agente` |
| Servidor MCP (lo arranca un cliente MCP) | `python -m mcp_server` |
| Demo sin IA | `python main.py` |
| Datos de la investigación | `python scripts/generar_analitica.py` |
| Investigación con el coordinador | `python -m investigacion.coordinador` |
| Extracción por lotes | `python -m extraccion.lote` |

## Seguridad

- **Archivos fuera de git** (`.gitignore`):
  - `.env`, con las llaves;
  - `registros/`, con las salidas de las corridas y las sesiones;
  - las bases SQLite.
- **Ninguna clave real en el repo:** las que aparecen en las pruebas son de prueba.
- **En CI**, la clave es un secret de GitHub que solo existe en el paso que revisa. Ese job no puede escribir; el que
  comenta escribe, pero no tiene la clave.
- **La base de clientes** no se escribe desde la terminal: un permiso `deny` y un hook de Claude Code lo impiden
  (`.claude/hooks/proteger_andina.py`, bitácora #35).
