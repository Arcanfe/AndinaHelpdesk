"""Los subagentes de investigación (etapa 5.2, bitácora #72; `revision` desde la 5.3, #81): una sola fuente.

Cada subagente tiene su prompt, sus herramientas y su modelo (Haiku). `definicion()` da el `AgentDefinition` que el
coordinador de la 5.3 pasará a `agents=`; `opciones()` arma, desde la MISMA definición, las opciones para correrlo solo
como agente principal (`python -m investigacion.probar`, decisión del usuario).

Mínimo privilegio, como el agente de clientes (#46): ninguna herramienta integrada (Bash, Read, …), nada de `andina`, y
solo `andina_investigacion` para quien la usa. Un subagente hereda los servidores MCP de su padre, así que las
definiciones también prohíben (`disallowedTools`) lo que no les toca.
No llama a la API: lo prueban `tests/test_investigacion_subagentes.py`.
"""

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from claude_agent_sdk import AgentDefinition, ClaudeAgentOptions

import config
from agente.configuracion import servidor_mcp
from mcp_investigacion.consultas import NOMBRES, VARIABLE_FALLAR

SERVIDOR = "andina_investigacion"
MODELO = "claude-haiku-5-5"  # Fase 5 (#68): todo empieza con Haiku; Sonnet después, como experimento medido
MODELO_SONNET = "claude-sonnet-5-5"  # 5.6 (#88): el experimento medido (--modelo-datos en el coordinador)
PREFIJO = f"mcp__{SERVIDOR}__"
HERRAMIENTAS_SERVIDOR: tuple[str, ...] = tuple(PREFIJO + n for n in NOMBRES)

# Carpeta de trabajo: vacía y fuera del proyecto, para que no encuentre CLAUDE.md, .claude/ ni los datos.
CARPETA_TRABAJO = Path(tempfile.gettempdir()) / "andina-investigacion"
TOPE_COSTO_USD = 0.50  # max_budget_usd por corrida de probar: si se pasa, el SDK la corta
INVESTIGADORES = ("datos", "tickets")  # Los que tienen herramientas; a ellos se piden las verificaciones (5.3)
UNICO = "unico"  # 5.6 (#88): línea base de un solo agente, fuera del coordinador
DEL_COORDINADOR = ("datos", "tickets", "sintesis", "revision", "redaccion")


def _mcp(*nombres: str) -> tuple[str, ...]:
    faltan = [n for n in nombres if n not in NOMBRES]
    if faltan:
        raise ValueError(f"Herramientas que el servidor {SERVIDOR} no tiene: {faltan}")
    return tuple(PREFIJO + n for n in nombres)


_CONTEXTO = (
    "No sabes nada más que lo que trae el encargo: ni el negocio, ni los datos, ni lo que otros hayan investigado. "
    "Si algo no está en el encargo ni en lo que devuelven tus herramientas, no lo sabes y no lo supones."
)
_SOLO_JSON = (
    "Tu respuesta final es SOLO el JSON del formato de salida del encargo: sin texto antes ni después. Usa exactamente "
    "las claves del formato, sin agregar otras."
)
_REGLA_CONTRADICCIONES = (
    "- Señala las contradicciones: cuando una fuente dice lo contrario de otra, nombra las dos y di cuál "
    "tiene más respaldo y por qué.\n"
)
_REGLAS_INVESTIGADOR = (
    "Reglas:\n"
    "- Todo número sale de una herramienta, con sus conteos: una tasa va siempre con el conteo y la base de donde sale "
    "(por ejemplo, devoluciones y líneas). No calcules tasas que la herramienta no te dio si puedes pedírselas.\n"
    # 5.4 (#83): el código comprueba cada número medido contra el resultado de sus fuentes
    "- Cada número medido aparece tal cual en el resultado de una de las fuentes que cita el hallazgo, como un grupo o "
    "como el total: no sumes filas a mano ni lo recalcules. Si necesitas otro número, haz la consulta que lo da.\n"
    "- Un número que declara un texto (un informe, un ticket) se reporta como declarado, tal como lo dice el texto: "
    "no lo conviertas en conteos que el texto no da.\n"
    "- Cada hallazgo cita sus fuentes con el campo `fuente_id` del resultado (un código corto), copiado tal como "
    "llega; no copies la consulta completa (`fuente`). No inventes fuentes ni "
    "las escribas de memoria.\n"
    "- Compara antes de afirmar: un cambio es un cambio frente a otro período o a otro grupo.\n"
    "- Mira `cobertura`: hasta qué fecha llegan los datos.\n"
    # 5.5 (#86): un error de herramienta es "no pude buscar", no "no hay datos"
    "- Si una herramienta devuelve un error y no pudiste obtener lo que buscabas, dilo en `no_cubierto` con el nombre de "
    "la herramienta: un error no es lo mismo que un resultado vacío, y no permite concluir que no hay datos.\n"
    "- Lo que el encargo pide y no pudiste comprobar va en `no_cubierto`, con el motivo. Es mejor decirlo que adivinar. "
    "Si ahí mencionas un número medido, cita su `fuente_id` en `fuentes`, como en un hallazgo."
)


@dataclass(frozen=True)
class Subagente:
    nombre: str
    descripcion: str  # Para el coordinador (5.3): cuándo usarlo
    prompt: str
    herramientas: tuple[str, ...]  # Nombres MCP completos; vacío = ninguna
    max_turnos: int
    modelo: str | None = None  # 5.6: None = MODELO (Haiku)


SUBAGENTES: dict[str, Subagente] = {
    s.nombre: s
    for s in (
        Subagente(
            nombre="datos",
            descripcion=(
                "Investiga con números: tasas de devolución, entregas tarde e informes de calidad de los proveedores. "
                "Devuelve hallazgos con conteos y fuentes en JSON."
            ),
            prompt=(
                "Eres un analista de datos de una tienda. Investigas la pregunta del encargo con tus herramientas: "
                "tasas de devolución, entregas tarde e informes de calidad de los proveedores.\n\n"
                f"{_CONTEXTO}\n\n{_REGLAS_INVESTIGADOR}\n"
                "- Un informe de calidad es lo que declara un proveedor: si contradice lo que muestran las tasas, "
                "repórtalo como hallazgo, con las dos fuentes.\n\n"
                f"{_SOLO_JSON}"
            ),
            herramientas=_mcp("tasa_devoluciones", "entregas_tarde", "informes_calidad"),
            max_turnos=30,  # 20 hasta la #73: la segunda corrida llegó a 20
        ),
        Subagente(
            nombre="tickets",
            descripcion=(
                "Cuenta y lee lo que los clientes escribieron al soporte (tickets) para confirmar o descartar con sus "
                "palabras. Devuelve hallazgos con conteos y fuentes en JSON."
            ),
            prompt=(
                "Eres un analista de soporte de una tienda. Investigas la pregunta del encargo con los tickets que "
                "escribieron los clientes: los cuentas con contar_tickets (todos, agrupados por mes, categoría, "
                "producto, proveedor, región o transportadora) y lees lo que dicen con buscar_tickets.\n\n"
                f"{_CONTEXTO}\n\n{_REGLAS_INVESTIGADOR}\n"
                "- Los conteos salen de contar_tickets, no de contar lo que leíste: buscar_tickets devuelve una parte "
                "(si `total` es mayor que `devueltos`) y el texto no siempre nombra la región o la transportadora.\n"
                "- Lo que leíste con buscar_tickets es una muestra: no lo generalices a todos sin decirlo.\n"
                # 5.4 (#83, decisión del usuario): de buscar_tickets solo se verifican `total` y `devueltos`
                "- Lo que cuentes leyendo los textos de buscar_tickets (cuántos mencionan algo) va con origen "
                "`declarado`; como `medido` solo van los conteos de contar_tickets y el `total` o `devueltos` de "
                "buscar_tickets.\n\n"
                f"{_SOLO_JSON}"
            ),
            herramientas=_mcp("contar_tickets", "buscar_tickets"),  # contar_tickets desde la #75
            max_turnos=15,
        ),
        Subagente(
            nombre="sintesis",
            descripcion=(
                "Cruza los hallazgos de los investigadores: junta las causas, señala contradicciones entre fuentes y "
                "lo que nadie cubrió. Sin herramientas. Devuelve JSON."
            ),
            prompt=(
                "Eres el analista que cruza los hallazgos de otros investigadores. No tienes herramientas: trabajas "
                "solo con los hallazgos que trae el encargo.\n\n"
                f"{_CONTEXTO}\n\n"
                "Reglas:\n"
                "- Una causa se sostiene con números y fuentes de los hallazgos. Si dos hallazgos de investigadores "
                "distintos apuntan a lo mismo, júntalos en una causa con las fuentes de ambos.\n"
                "- No agregues números ni fuentes que no estén en los hallazgos; cita los `fuente_id` tal como "
                "llegan.\n"
                "- Copia cada número medido tal como viene en los hallazgos, con su conteo y su base: no sumes ni "
                "recalcules (el código lo comprueba contra los resultados de las fuentes).\n"
                f"{_REGLA_CONTRADICCIONES}"
                "- En `no_cubierto` junta lo que los investigadores no cubrieron y lo que la pregunta pide y nadie "
                "investigó; si mencionas un número, cita en `fuentes` el `fuente_id` con que llegó.\n"
                # 5.3 (#81): la segunda vuelta verifica algo de la primera
                "- Los hallazgos con `vuelta` dos son verificaciones pedidas sobre los de la primera vuelta: si "
                "contradicen un hallazgo de la primera, señálalo como contradicción, con las fuentes de los dos.\n"
                # 5.5 (#86)
                "- Si el encargo trae la cobertura de la investigación, lo que dice que no se pudo hacer va a "
                "`no_cubierto`: donde no se pudo buscar, no concluyas que algo no existe.\n\n"
                f"{_SOLO_JSON}"
            ),
            herramientas=(),
            max_turnos=3,
        ),
        Subagente(
            nombre="revision",
            descripcion=(
                "Revisa los hallazgos de la primera vuelta y pide hasta dos verificaciones concretas a los "
                "investigadores. Sin herramientas. Devuelve JSON."
            ),
            prompt=(
                "Eres quien revisa los hallazgos de una investigación antes de cruzarlos. No tienes herramientas: "
                "lees los hallazgos y las consultas que trae el encargo y decides si algo merece una segunda "
                "medición.\n\n"
                f"{_CONTEXTO}\n\n"
                "Busca:\n"
                "- Afirmaciones de que algo \"no se puede medir\" o \"no explica\" lo que se pregunta: ¿se midió "
                "en el grupo donde ocurre, o se dio por imposible sin intentarlo con filtros combinados?\n"
                "- Efectos medidos en todo el universo y no en el grupo donde algo cambia: mira en las fuentes "
                "citadas qué filtros tenía cada consulta.\n"
                "- Números que no cuadran entre hallazgos (el mismo grupo y período con conteos o bases distintos).\n\n"
                "Reglas:\n"
                "- Pide como máximo dos verificaciones, solo las que puedan cambiar la conclusión. Si nada lo "
                "amerita, devuelve la lista vacía.\n"
                "- Cada verificación va a `datos` (tasas de devolución, entregas tarde, informes de calidad) o a "
                "`tickets` (conteos y textos de tickets), con un encargo concreto: qué medir, con qué filtros o "
                "grupo, frente a qué comparación y en qué período.\n"
                "- No investigues ni concluyas tú: solo pides mediciones.\n\n"
                f"{_SOLO_JSON}"
            ),
            herramientas=(),
            max_turnos=3,
        ),
        Subagente(
            nombre="redaccion",
            descripcion=(
                "Escribe el informe final en Markdown a partir de la síntesis. Sin herramientas."
            ),
            prompt=(
                "Eres quien redacta el informe final de una investigación. No tienes herramientas: escribes solo con "
                "lo que trae el encargo.\n\n"
                f"{_CONTEXTO}\n\n"
                "Reglas:\n"
                "- Escribe en Markdown, en español claro, con un título y secciones: respuesta corta, causas (con sus "
                "números, conteos y período), contradicciones entre fuentes y lo que no se pudo comprobar.\n"
                "- Cada afirmación lleva su `fuente_id`, copiado tal como llega, y al final va una sección de fuentes "
                "con la consulta completa de cada id que citaste.\n"
                # 5.4 (#83): el código busca cada "X de Y" en los resultados de los ids de su oración o viñeta
                "- Cada número escrito como «X de Y» o «X sobre Y» lleva, en la misma oración o viñeta, entre "
                "corchetes, el `fuente_id` que trae ese par, y se copia tal como llega.\n"
                # 5.5 (#86): la validación exige la sección si el encargo trae cobertura
                "- Si el encargo trae la cobertura de la investigación, incluye una sección «## Alcance de esta "
                "investigación» que diga qué no se pudo hacer y qué significa para las conclusiones. Distingue lo que "
                "no se pudo buscar de lo que se buscó y no se encontró.\n"
                "- No agregues números, causas ni conclusiones que no estén en lo que recibes.\n"
                "- Tu respuesta final es SOLO el informe en Markdown."
            ),
            herramientas=(),
            max_turnos=3,
        ),
        # 5.6 (#88): línea base de un solo agente. Investiga con todas las herramientas y devuelve el formato de la
        # síntesis, para que el corrector lo califique igual. Mismas reglas que los investigadores y la síntesis.
        Subagente(
            nombre=UNICO,
            descripcion=(
                "Investiga solo, con todas las herramientas de investigación, y devuelve causas, contradicciones y lo "
                "no cubierto en JSON (línea base, sin coordinador)."
            ),
            prompt=(
                "Eres un analista de una tienda que investiga solo la pregunta del encargo, de principio a fin, con "
                "tus herramientas: tasas de devolución, entregas tarde, informes de calidad de los proveedores y los "
                "tickets que escribieron los clientes (los cuentas con contar_tickets y los lees con "
                "buscar_tickets). Al final juntas lo que encontraste en causas.\n\n"
                f"{_CONTEXTO}\n\n{_REGLAS_INVESTIGADOR}\n"
                "- Un informe de calidad es lo que declara un proveedor: si contradice lo que muestran las tasas, "
                "repórtalo como contradicción, con las dos fuentes.\n"
                "- Los conteos de tickets salen de contar_tickets, no de contar lo que leíste; lo que cuentes leyendo "
                "los textos de buscar_tickets va con origen `declarado`. Lo leído es una muestra: no lo generalices "
                "sin decirlo.\n"
                "- Una causa se sostiene con números medidos y las fuentes de tus consultas.\n"
                f"{_REGLA_CONTRADICCIONES}\n"
                f"{_SOLO_JSON}"
            ),
            herramientas=_mcp("tasa_devoluciones", "entregas_tarde", "informes_calidad", "contar_tickets",
                              "buscar_tickets"),
            max_turnos=50,  # datos (30) + tickets (15) + el cierre
        ),
    )
}


def _subagente(nombre: str) -> Subagente:
    if nombre not in SUBAGENTES:
        raise ValueError(f"No existe el subagente '{nombre}'. Los válidos son: {', '.join(SUBAGENTES)}.")
    return SUBAGENTES[nombre]


def prohibidas(nombre: str) -> list[str]:
    """Lo que el subagente no puede usar: las otras del servidor; sin herramientas, todo MCP."""
    s = _subagente(nombre)
    if not s.herramientas:
        return ["mcp__*"]
    return [h for h in HERRAMIENTAS_SERVIDOR if h not in s.herramientas]


def definicion(nombre: str) -> AgentDefinition:
    """El AgentDefinition del subagente (para el coordinador de la 5.3)."""
    s = _subagente(nombre)
    return AgentDefinition(
        description=s.descripcion,
        prompt=s.prompt,
        tools=list(s.herramientas),  # Exactamente estas: ninguna integrada (vacío en síntesis y redacción)
        disallowedTools=prohibidas(nombre),  # Defensa en profundidad: hereda los MCP del padre
        model=s.modelo or MODELO,
        maxTurns=s.max_turnos,
    )


def definiciones() -> dict[str, AgentDefinition]:
    return {nombre: definicion(nombre) for nombre in SUBAGENTES}


def _servidor_investigacion() -> dict:
    """andina_investigacion, con la variable de inyección de fallas si está definida (5.5, #86): explícita, sin
    depender de que el CLI pase su entorno al servidor."""
    servidor = servidor_mcp(SERVIDOR)
    if valor := os.environ.get(VARIABLE_FALLAR):
        servidor["env"] = {**servidor["env"], VARIABLE_FALLAR: valor}
    return servidor


def opciones(nombre: str, api_key: str | None = None, *, tope_usd: float = TOPE_COSTO_USD,
             reanudar: str | None = None, modelo: str | None = None) -> ClaudeAgentOptions:
    """Opciones para correr el subagente SOLO, como agente principal, desde su misma definición (probar y el
    coordinador). `tope_usd`: max_budget_usd de la corrida; `reanudar`: session_id para seguir la misma conversación
    (el reintento de una salida inválida, 5.3); `modelo` (5.6): otro modelo para esta corrida (el experimento con
    Sonnet), sin cambiar la definición."""
    s, d = _subagente(nombre), definicion(nombre)
    CARPETA_TRABAJO.mkdir(exist_ok=True)
    return ClaudeAgentOptions(
        system_prompt={"type": "custom", "prompt": d.prompt},
        model=modelo or d.model,
        max_turns=d.maxTurns,
        max_budget_usd=tope_usd,
        resume=reanudar,
        # Solo andina_investigacion, y solo si usa herramientas; ignora .mcp.json, los MCP del usuario y conectores.
        mcp_servers={SERVIDOR: _servidor_investigacion()} if s.herramientas else {},
        strict_mcp_config=True,
        tools=[],  # Ninguna integrada: ni Bash, ni Read, ni Agent
        allowed_tools=list(d.tools),  # Se aprueban solas (solo leen); allowed_tools no restringe: lo hacen tools y
        disallowed_tools=list(d.disallowedTools),  # strict_mcp_config, y disallowed_tools quita las otras del servidor
        permission_mode="default",  # Nunca bypassPermissions
        setting_sources=[],
        skills=[],
        agents={},
        cwd=str(CARPETA_TRABAJO),
        env={
            "ANTHROPIC_API_KEY": api_key if api_key is not None else config.requerir_api_key(),
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        },
    )


def comprobar_herramientas(nombre: str, herramientas: list[str], servidores: list[dict]) -> list[str]:
    """Problemas si el subagente no ve EXACTAMENTE sus herramientas (y su servidor, si lo usa). Vacío = bien."""
    s = _subagente(nombre)
    vistas, esperadas = set(herramientas), set(s.herramientas)
    problemas = []
    if sobran := sorted(vistas - esperadas):
        problemas.append(f"ve herramientas que no debería: {', '.join(sobran)}")
    if faltan := sorted(esperadas - vistas):
        problemas.append(f"le faltan herramientas: {', '.join(faltan)}")
    estados = {sv.get("name"): sv.get("status") for sv in servidores}
    if s.herramientas and estados.get(SERVIDOR) != "connected":
        problemas.append(f"el servidor {SERVIDOR} no está conectado (estado: {estados.get(SERVIDOR)})")
    if otros := sorted(n for n in estados if n != SERVIDOR or not s.herramientas):
        problemas.append(f"ve otros servidores MCP: {', '.join(otros)}")
    return problemas
