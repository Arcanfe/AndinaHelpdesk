# Helpdesk de pedidos

Asistente de soporte (helpdesk) que atiende directamente a los **clientes** de una tienda de
venta de productos, no a usuarios internos. Con la API de Claude, el cliente consulta sus pedidos
y resuelve sus casos (reclamos, consultas de envío, devoluciones, etc.) conversando en un chat.

## Forma de trabajo

- El proyecto se construye **por fases**. Implementar solo lo de la fase actual; no adelantar funcionalidades.
- **El usuario indica cuándo se cambia de fase y en qué consiste.** No dar por iniciada una fase nueva por cuenta propia.
- Ante dudas de negocio, **preguntar** antes de asumir. Registrar aquí las decisiones tomadas.
- Cada decisión de arquitectura, experimento o cosa que se rompa se registra en `bitacora.md`
  (qué se hizo, por qué, alternativas, qué se rompió y qué se aprendió). La bitácora es material de aprendizaje del usuario.
  Las entradas nuevas se agregan al final y al índice. **La sección "📝 Mis apuntes" es personal del usuario: no editarla ni borrarla.**
- Código, nombres y documentación en **español**.

## Stack y ejecución

- Python 3.14. Dependencias en `requirements.txt` → `pip install -r requirements.txt`
- Crear o restaurar la base de datos: `python scripts/seed.py` (**borra** `andina.db` y la deja con los datos de prueba)
- Chat con Claude para probar las funciones: `python chat.py` (`/nuevo` reinicia, `/salir` termina)
- Demo sin IA: `python main.py` (usa los datos en memoria, no la base)

## Estructura

```
.claude/rules/    # Reglas para Claude Code que se cargan según la carpeta
.claude/skills/   # Skills de Claude Code (ej. /nueva-herramienta)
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
  chat.py         # AsistenteHelpdesk: conversación + bucle de herramientas (independiente de la interfaz)
config.py         # Única fuente de configuración (lee .env)
chat.py           # Interfaz de chat en terminal
main.py           # Demo manual sin IA
bitacora.md       # Decisiones, experimentos y aprendizajes del proyecto
```

## Chat y herramientas de Claude

- Claude decide qué herramienta usar; la app la ejecuta y le devuelve el resultado.

## Reembolsos

- Solo pedidos en estado `entregado`.
- Nunca más del total del pedido, contando reembolsos previos.
- Más de 800.000 COP acumulados en el pedido requiere aprobación de un supervisor.

## Convenciones

- Las reglas por carpeta están en `.claude/rules/`: `datos.md` (`pedidos/`, `base_datos/`, `scripts/`) y `asistente.md` (`asistente/`).
  Se cargan solas al trabajar con esos archivos; no repetirlas aquí.
- El chat usa los repositorios SQL, que se eligen en `asistente/herramientas.py` (`_repo_pedidos`, `_repo_reembolsos`)
  y se pasan al servicio con `repositorio=`.
- **Dinero:** siempre en `Decimal`, nunca `float`.
- **Reglas de negocio:** siempre en código, nunca solo en el prompt.
- Los pedidos se identifican ante el cliente por `numero` (ej. `PED-0001`).
- **Identidad del cliente:** las herramientas usan el `cliente_id` de la sesión verificada, **nunca** uno enviado por Claude.
  - ⚠️ **Pendiente (Fase 3):** hoy no se cumple. `buscar_pedidos` puede devolver pedidos de cualquier cliente, y
    `obtener_detalle_pedido` y `procesar_reembolso` aceptan el número de pedido de cualquier cliente.

## Configuración y secretos

- La llave de Claude va en `.env` como `ANTHROPIC_API_KEY` (plantilla en `.env.example`).
- `.env` está en `.gitignore`: **nunca** subirlo ni escribir la llave en código.
- Se accede solo vía `config.py` (`config.requerir_api_key()`, `config.ANTHROPIC_MODEL`).

## Fases

**Fase actual: Fase 1.** Las siguientes fases las define el usuario cuando corresponda.

| Fase | Alcance | Estado |
|------|---------|--------|
| 0 | Base del proyecto: consulta de pedidos en memoria, configuración de la llave de Claude, chat en terminal con Claude (Haiku) usando herramientas, y `procesar_reembolso` con reglas de negocio en código | ✅ Terminada |
| 1 | Base de datos SQLite (`andina.db`) con tablas `clientes`, `productos`, `pedidos`, `items_pedido`, `reembolsos` y `tickets`; script `scripts/seed.py` con casos difíciles sembrados; `RepositorioPedidosSQL` y `RepositorioReembolsos` (en memoria y SQL) sin modificar `pedidos/servicio.py`; y configuración de Claude Code (`.claude/rules/` y skills `/nueva-herramienta` y `/revisar-herramienta`) | 🔄 En curso |
| 2+ | Por definir por el usuario | ⏳ |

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

## Preguntas abiertas

- Reembolsos: ¿Claude debe confirmar con el cliente antes de ejecutarlo? ¿Un reembolso total cambia el pedido a `devuelto`?

- Pendiente (Fase 3): mostrar `disponible_sin_supervisor` en el detalle del pedido, calculado
  con `_total_reembolsado`, para que Claude advierta el límite antes de intentar un reembolso.