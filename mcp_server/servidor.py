"""Servidor MCP por stdio que expone herramientas de asistente/herramientas.py.

No duplica nada: el nombre, la descripción y el input_schema salen de `herramientas.DEFINICIONES`,
y la ejecución pasa por `herramientas.ejecutar()`. Las reglas de negocio viven solo allí.

Importante: en stdio, stdout es el canal del protocolo. Nada de print(); la depuración va a stderr.
"""

import asyncio
import logging
import sys

import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from asistente import herramientas

logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="[andina-mcp] %(levelname)s %(message)s")
log = logging.getLogger("andina-mcp")

# Lista blanca: solo estas herramientas se publican y se pueden llamar por MCP.
HERRAMIENTAS_EXPUESTAS: tuple[str, ...] = (
    "buscar_pedidos",
    "obtener_detalle_pedido",
    "contar_pedidos_por_estado",
    "procesar_reembolso",
)


def _definiciones_expuestas() -> list[dict]:
    return [d for d in herramientas.DEFINICIONES if d["name"] in HERRAMIENTAS_EXPUESTAS]


async def _listar_herramientas(ctx, params) -> types.ListToolsResult:
    return types.ListToolsResult(
        tools=[
            types.Tool(name=d["name"], description=d["description"], input_schema=d["input_schema"])
            for d in _definiciones_expuestas()
        ]
    )


def _error(e: herramientas.ErrorHerramienta) -> types.CallToolResult:
    """Mismo JSON de error que el chat: {"error": {"tipo", "reintentable", "mensaje"}}, con isError."""
    return types.CallToolResult(content=[types.TextContent(type="text", text=e.a_json())], is_error=True)


async def _llamar_herramienta(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
    nombre = params.name
    if nombre not in HERRAMIENTAS_EXPUESTAS:
        log.warning("herramienta no expuesta: %s", nombre)
        return _error(herramientas.ErrorHerramienta(f"La herramienta '{nombre}' no está disponible en este servidor."))
    try:
        resultado = herramientas.ejecutar(nombre, params.arguments or {})
    except herramientas.ErrorHerramienta as e:
        log.info("%s -> error %s: %s", nombre, e.tipo, e)
        return _error(e)
    log.info("%s -> ok", nombre)
    return types.CallToolResult(content=[types.TextContent(type="text", text=resultado)])


servidor = Server(
    "andina",
    on_list_tools=_listar_herramientas,
    on_call_tool=_llamar_herramienta,
)


async def _correr() -> None:
    async with stdio_server() as (lectura, escritura):
        log.info("servidor andina iniciado (stdio); herramientas: %s", ", ".join(HERRAMIENTAS_EXPUESTAS))
        await servidor.run(lectura, escritura, servidor.create_initialization_options())


def main() -> None:
    asyncio.run(_correr())
