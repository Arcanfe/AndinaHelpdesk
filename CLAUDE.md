# Helpdesk de pedidos

Sistema de ayuda (helpdesk) para una empresa de venta de productos. Permite a los
usuarios del sistema trabajar sobre los pedidos que los clientes le han hecho a la
tienda y resolver sus casos (reclamos, consultas de envío, devoluciones, etc.).
Más adelante se usará la API de Claude para ayudar a analizar y desarrollar los casos.

## Forma de trabajo

- El proyecto se construye **por fases**. Implementar solo lo de la fase actual; no adelantar funcionalidades.
- Ante dudas de negocio, **preguntar** antes de asumir. Registrar aquí las decisiones tomadas.
- Código, nombres y documentación en **español**.

## Stack y ejecución

- Python 3.14. Dependencias en `requirements.txt` → `pip install -r requirements.txt`
- Chat con Claude para probar las funciones: `python chat.py` (`/nuevo` reinicia, `/salir` termina)
- Demo sin IA: `python main.py`

## Estructura

```
pedidos/
  modelos.py      # Cliente, Pedido, ItemPedido, EstadoPedido
  repositorio.py  # RepositorioPedidos (interfaz) + implementación en memoria con datos de ejemplo
  servicio.py     # obtener_pedido(numero), consultar_pedidos(texto, estado, desde, hasta)
asistente/
  herramientas.py # Funciones de la app expuestas a Claude como herramientas (tools)
  chat.py         # AsistenteHelpdesk: conversación + bucle de herramientas (independiente de la interfaz)
config.py         # Única fuente de configuración (lee .env)
chat.py           # Interfaz de chat en terminal
main.py           # Demo manual sin IA
```

## Chat y herramientas de Claude

- Claude (vía API) decide qué herramienta usar según lo que escribe el agente; la app ejecuta la función y le devuelve el resultado en JSON.
- **Cada función nueva que deba poder usarse desde el chat** se registra en `asistente/herramientas.py`:
  definición en `DEFINICIONES` (nombre, descripción, `input_schema`) + ejecutor en `_EJECUTORES`.
- Errores esperados (pedido inexistente, fecha mal escrita) se lanzan como `ErrorHerramienta` y se le devuelven a Claude con `is_error`.
- Bucle de herramientas manual con `client.messages.create`; el historial guarda `response.content` completo.
- El prompt de sistema está en `asistente/chat.py` (`SISTEMA`): no inventar datos, responder en español, montos en COP.
- **Reglas de negocio siempre en código, nunca solo en el prompt.** Se lanzan como `ReglaBloqueada`
  (subclase de `ErrorHerramienta`); el asistente avisa a la interfaz con `al_bloquear_regla` y la terminal muestra `[regla] BLOQUEADO`.

## Reembolsos (`procesar_reembolso(numero, monto, motivo)`)

Reglas (en `_validar_reglas_reembolso`, `asistente/herramientas.py`), en este orden:
1. Solo pedidos en estado `entregado`.
2. El monto no puede superar el total del pedido, **contando reembolsos previos** del mismo pedido.
3. Más de 800.000 COP (`LIMITE_REEMBOLSO_SIN_SUPERVISOR`) → bloqueado: requiere aprobación de un supervisor.

Además se valida: pedido existente, monto > 0 y motivo no vacío. Los reembolsos se guardan en
`herramientas.REEMBOLSOS` (en memoria; se pierden al cerrar). Registrar un reembolso **no** cambia el estado del pedido.

## Convenciones

- **Patrón repositorio:** la lógica (`servicio.py`) nunca accede a los datos directamente; usa un `RepositorioPedidos`.
  Para pasar a base de datos se crea otra implementación (p. ej. `RepositorioPedidosSQL`) sin tocar el servicio.
- Modelos como `@dataclass(frozen=True)`. Dinero siempre en `Decimal`, nunca `float`.
- Los pedidos se identifican ante el cliente por `numero` (ej. `PED-0001`).
- Búsqueda por `texto`: el agente escribe el dato que le dio el cliente (número, nombre, email o teléfono).

## Configuración y secretos

- La llave de Claude va en `.env` como `ANTHROPIC_API_KEY` (plantilla en `.env.example`).
- `.env` está en `.gitignore`: **nunca** subirlo ni escribir la llave en código.
- Se accede solo vía `config.py` (`config.requerir_api_key()`, `config.ANTHROPIC_MODEL`).

## Fases

| Fase | Alcance | Estado |
|------|---------|--------|
| 1 | Consulta de pedidos (datos en memoria) y espacio para la llave de Claude | ✅ Hecha |
| 2 | Chat en terminal con Claude (Haiku) que usa las funciones de pedidos como herramientas | ✅ Hecha |
| 3 | Herramienta `procesar_reembolso` con reglas de negocio en código | ✅ Hecha |
| 4+ | Por definir con el usuario (candidatas: casos/tickets, aprobación de supervisor, base de datos, interfaz web) | ⏳ |

## Decisiones tomadas

- Datos en memoria mientras no exista conexión a base de datos.
- La interfaz para probar es un chat en terminal (elegido por el usuario); la lógica del chat vive en `asistente/` para reutilizarla en una web después.
- `effort: "low"` en el chat: las consultas son simples y así responde más rápido y barato.
- Modelo de Claude: **Haiku** (`claude-haiku-5-5`), elegido por el usuario por ser el más óptimo en costo/velocidad
  para las necesidades del helpdesk. No usar Opus. Se puede cambiar con `ANTHROPIC_MODEL` en `.env`.

## Preguntas abiertas

- ¿Quiénes son los "usuarios" del sistema: agentes de soporte internos, los propios clientes, o ambos?
- ¿Qué es un "caso"? (tipos, estados, prioridad, quién lo crea, relación con uno o varios pedidos)
- ¿Qué base de datos se usará y existe ya un esquema de pedidos?
- ¿Cómo se usará el sistema en producción: API web, interfaz web, consola? (para pruebas: chat en terminal)
- ¿Qué debe hacer Claude con los casos: resumir, clasificar, sugerir respuesta al cliente, proponer acciones?
- ¿Moneda y país de operación? (los datos de ejemplo asumen pesos colombianos)
- Reembolsos: ¿Claude debe confirmar con el agente antes de ejecutarlo? ¿Un reembolso total cambia el pedido a `devuelto`?
  ¿Cómo se aprueba uno que requiere supervisor (hoy solo se bloquea)?
