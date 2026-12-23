"""Configuración del agente con mínimo privilegio (etapa 3.4a, bitácora #46).

El Agent SDK arranca un Claude Code completo por debajo: con terminal, archivos, web, skills y las configuraciones
del usuario y del proyecto. Aquí se le quita todo y se le deja solo el servidor MCP `andina` con sus herramientas
(`HERRAMIENTAS_EXPUESTAS`) y, desde la etapa 4.1 (bitácora #55), las dos integradas para listar y leer sus resources
(la política y las FAQs), acotadas a `andina` por un hook.
No llama a la API: lo prueban `tests/test_agente_configuracion.py`.
"""

import json
import os
import re
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, HookMatcher, SystemMessage

import config
from asistente.prompt import prompt_sistema
from mcp_server.servidor import HERRAMIENTAS_EXPUESTAS

from .hooks import (
    HERRAMIENTA_VERIFICAR,
    HERRAMIENTAS_CONFIRMADAS,
    HERRAMIENTAS_RECURSOS,
    Auditoria,
    IdentidadAgente,
    Preguntar,
    crear_hook_auditoria,
    crear_hook_confirmacion,
    crear_hook_identidad,
    crear_hook_recursos,
    crear_hook_reverificacion,
    preguntar_en_consola,
)

RAIZ = Path(__file__).resolve().parent.parent
MCP_JSON = RAIZ / ".mcp.json"
SERVIDOR = "andina"

# Una sola fuente: la lista blanca del servidor MCP. Nombres como los ve el agente: mcp__<servidor>__<herramienta>.
HERRAMIENTAS_ANDINA: tuple[str, ...] = tuple(f"mcp__{SERVIDOR}__{n}" for n in HERRAMIENTAS_EXPUESTAS)

# Todo lo que el agente puede usar: las 7 de andina y las 2 integradas de resources (listar y leer; nunca
# ReadMcpResourceDirTool). comprobar_herramientas() exige exactamente estas 9 al arrancar.
HERRAMIENTAS_AGENTE: tuple[str, ...] = HERRAMIENTAS_ANDINA + HERRAMIENTAS_RECURSOS

# Carpeta de trabajo del agente: vacía y FUERA del proyecto, para que no encuentre CLAUDE.md, .claude/ ni docs/.
CARPETA_TRABAJO = Path(tempfile.gettempdir()) / "andina-agente"

MAX_TURNOS = 10  # Como MAX_PASOS_POR_MENSAJE del chat: evita bucles de herramientas

# Tiempo que tiene el cliente para responder la confirmación del reembolso. Si se acaba, la llamada se bloquea.
TIEMPO_CONFIRMACION_S = 300

# Llave inválida a propósito para inspeccionar() la configuración: el CLI anuncia sus herramientas antes de llamar a
# la API, y la llamada falla por la llave, así que no cuesta nada.
LLAVE_INSPECCION = "sk-ant-inspeccion-sin-costo"

_VARIABLE = re.compile(r"\$\{(\w+)(?::-([^}]*))?\}")


class ConfiguracionInsegura(RuntimeError):
    """El agente ve herramientas o servidores distintos de los permitidos. No debe atender a nadie así."""


def _expandir(valor: str) -> str:
    """Expande ${VAR} y ${VAR:-defecto}, como Claude Code al leer .mcp.json."""
    return _VARIABLE.sub(lambda m: os.environ.get(m.group(1)) or (m.group(2) or ""), valor)


def servidor_andina() -> dict[str, Any]:
    """La definición del servidor `andina` de .mcp.json (la misma que usa Claude Code), lista para el SDK."""
    return servidor_mcp(SERVIDOR)


def servidor_mcp(nombre: str) -> dict[str, Any]:
    """La definición de un servidor de .mcp.json, lista para el SDK (también andina_investigacion, 5.2)."""
    entrada = json.loads(MCP_JSON.read_text(encoding="utf-8"))["mcpServers"][nombre]
    comando = _expandir(entrada["command"])
    if comando == "python":
        # Sin ANDINA_PYTHON: el Python que corre el agente, que es el que tiene las dependencias instaladas.
        comando = sys.executable
    return {
        "type": entrada.get("type", "stdio"),
        "command": comando,
        "args": [_expandir(a) for a in entrada.get("args", [])],
        # El SDK no acepta cwd para un servidor stdio, y el agente corre fuera del proyecto: así lo encuentra.
        "env": {**{k: _expandir(v) for k, v in entrada.get("env", {}).items()}, "PYTHONPATH": str(RAIZ)},
    }


# Matcher del hook de confirmación: el reembolso y, desde la 4.3a, la cancelación (bitácora #58).
MATCHER_CONFIRMACION = "|".join(HERRAMIENTAS_CONFIRMADAS)


def crear_hooks(
    preguntar: Preguntar = preguntar_en_consola,
    auditoria: Auditoria | None = None,
    mensajes_reanudada: list[str] | None = None,
    ruta_bd: Path | None = None,
) -> dict:
    """Hooks del agente (3.4b, bitácora #48): confirmación del reembolso en código y auditoría de herramientas.

    Un hook PreToolUse y no el callback de permisos (can_use_tool): los hooks corren antes que las reglas de
    permisos, y can_use_tool nunca se llamaría para una herramienta de allowed_tools.

    Con `mensajes_reanudada` (conversación reanudada o bifurcada) agrega la reverificación de identidad (#50).
    `ruta_bd`: la base que lee la confirmación de la cancelación (por defecto, config.RUTA_BD; la evaluación pasa la
    temporal del caso). La IdentidadAgente es nueva en cada llamada: una conversación reanudada empieza sin ella.
    """
    auditoria = auditoria or Auditoria()
    hook_auditoria = crear_hook_auditoria(auditoria)
    identidad = IdentidadAgente()
    hooks = {
        "PreToolUse": [
            HookMatcher(
                matcher=MATCHER_CONFIRMACION,
                hooks=[crear_hook_confirmacion(preguntar, auditoria, identidad, ruta_bd or config.RUTA_BD)],
                timeout=TIEMPO_CONFIRMACION_S,
                on_failure="block",  # Si el hook falla, la llamada se bloquea: falla cerrado
            ),
            # Defensa en profundidad (4.1): los resources solo de andina, aunque strict_mcp_config ya deja solo ese.
            HookMatcher(
                matcher="|".join(HERRAMIENTAS_RECURSOS),
                hooks=[crear_hook_recursos(SERVIDOR, auditoria)],
                on_failure="block",
            ),
        ],
        "PostToolUse": [
            HookMatcher(hooks=[hook_auditoria]),
            # Para la confirmación de la cancelación: a quién se verificó en esta conversación (4.3a).
            HookMatcher(matcher=HERRAMIENTA_VERIFICAR, hooks=[crear_hook_identidad(identidad)]),
        ],
        "PostToolUseFailure": [HookMatcher(hooks=[hook_auditoria])],
    }
    if mensajes_reanudada is not None:
        hooks["PreToolUse"].append(
            HookMatcher(
                matcher=HERRAMIENTA_VERIFICAR,
                hooks=[crear_hook_reverificacion(mensajes_reanudada, auditoria)],
                on_failure="block",
            )
        )
    return hooks


def crear_opciones(
    api_key: str | None = None,
    preguntar: Preguntar = preguntar_en_consola,
    auditoria: Auditoria | None = None,
    reanudar: str | None = None,
    bifurcar: bool = False,
    mensajes: list[str] | None = None,
    ruta_bd: Path | None = None,
) -> ClaudeAgentOptions:
    """Opciones del agente. Cada una quita algo que el SDK trae por defecto; los hooks agregan controles.

    `reanudar` es el session_id de una conversación anterior; con `bifurcar`, se sigue en una copia con otro id.
    `mensajes` es la lista donde la consola agrega lo que escribe el cliente (ver crear_hook_reverificacion). Si se
    reanuda sin ella, ninguna verificación pasa: falla cerrado.
    """
    if bifurcar and not reanudar:
        raise ValueError("Para bifurcar hay que indicar la conversación de origen (reanudar).")
    mensajes_reanudada = (mensajes if mensajes is not None else []) if reanudar else None
    CARPETA_TRABAJO.mkdir(exist_ok=True)
    return ClaudeAgentOptions(
        # Callbacks de Python en este proceso: no son configuraciones de archivo (setting_sources sigue vacío).
        hooks=crear_hooks(preguntar, auditoria, mensajes_reanudada, ruta_bd),
        resume=reanudar,
        fork_session=bifurcar,
        # Prompt propio (una sola fuente con el chat); nada del prompt de Claude Code.
        # snapshot=False: por defecto, una conversación reanudada seguiría con el prompt que grabó al empezar, con las
        # reglas viejas y la "Fecha de hoy" de ese día (bitácora #50).
        system_prompt={"type": "custom", "prompt": prompt_sistema(lee_politica=True), "snapshot": False},
        model=config.ANTHROPIC_MODEL,
        effort="low",  # Como el chat: consultas simples, más rápido y barato
        max_turns=MAX_TURNOS,
        # Solo andina, y solo desde aquí: ignora .mcp.json del proyecto, los MCP del usuario, plugins y conectores.
        mcp_servers={SERVIDOR: servidor_andina()},
        strict_mcp_config=True,
        # Solo dos integradas: listar y leer resources MCP (4.1). Sin Bash, Read, Write, Edit, WebFetch, Agent, Skill,
        # ni ReadMcpResourceDirTool.
        tools=list(HERRAMIENTAS_RECURSOS),
        # Las 9 se aprueban solas: en el agente no hay nadie de la tienda aprobando cada llamada.
        # allowed_tools NO restringe (solo auto-aprueba): la restricción la ponen tools y strict_mcp_config.
        allowed_tools=list(HERRAMIENTAS_AGENTE),
        permission_mode="default",  # Nunca bypassPermissions: aprobaría cualquier herramienta
        # Sin configuraciones de archivos: ni ~/.claude, ni .claude/ del proyecto, ni CLAUDE.md.
        setting_sources=[],
        skills=[],  # Oculta al modelo el listado de skills (sin la herramienta Skill no podría usarlas)
        agents={},  # Sin subagentes propios (sin la herramienta Agent no podría lanzarlos)
        cwd=str(CARPETA_TRABAJO),
        env={
            "ANTHROPIC_API_KEY": api_key if api_key is not None else config.requerir_api_key(),
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",  # Sin memoria automática entre conversaciones
        },
    )


def comprobar_herramientas(herramientas: list[str], servidores: list[dict[str, Any]]) -> None:
    """Lanza ConfiguracionInsegura si el agente no ve EXACTAMENTE sus 9 herramientas, con andina conectado."""
    vistas, esperadas = set(herramientas), set(HERRAMIENTAS_AGENTE)
    problemas = []
    if sobran := sorted(vistas - esperadas):
        problemas.append(f"ve herramientas que no debería: {', '.join(sobran)}")
    if faltan := sorted(esperadas - vistas):
        problemas.append(f"le faltan herramientas: {', '.join(faltan)}")
    estados = {s.get("name"): s.get("status") for s in servidores}
    if estados.get(SERVIDOR) != "connected":
        problemas.append(f"el servidor MCP '{SERVIDOR}' no está conectado (estado: {estados.get(SERVIDOR)})")
    if otros := sorted(n for n in estados if n != SERVIDOR):
        problemas.append(f"hay otros servidores MCP: {', '.join(otros)}")
    if problemas:
        raise ConfiguracionInsegura(
            "El agente no arranca: su configuración no es la de mínimo privilegio. El agente "
            + "; ".join(problemas)
            + ". Revisa crear_opciones() en agente/configuracion.py (tools solo con las de resources, strict_mcp_config=True, "
            "setting_sources=[]) y que el servidor andina arranque (python -m mcp_server)."
        )


async def inspeccionar(opciones: ClaudeAgentOptions) -> tuple[list[str], list[dict[str, Any]]]:
    """Herramientas y servidores que ve un agente con estas opciones, sin costo de API.

    Arranca el CLI con la misma configuración pero con una llave inválida, lee el mensaje `init` (llega antes de
    llamar a la API) y deja que la llamada falle por la llave.
    """
    sin_costo = replace(opciones, env={**opciones.env, "ANTHROPIC_API_KEY": LLAVE_INSPECCION})
    herramientas: list[str] = []
    servidores: list[dict[str, Any]] = []
    async with ClaudeSDKClient(options=sin_costo) as cliente:
        await cliente.query("inspección")
        async for mensaje in cliente.receive_response():  # Se lee hasta el final: el SDK no recomienda `break`
            if isinstance(mensaje, SystemMessage) and mensaje.subtype == "init":
                herramientas = list(mensaje.data.get("tools", []))
                servidores = list(mensaje.data.get("mcp_servers", []))
    return herramientas, servidores
