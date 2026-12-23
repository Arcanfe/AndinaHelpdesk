"""Servidor MCP de investigación por stdio: publica las herramientas de solo lectura de consultas.py.

Aparte de `andina` (bitácora #68 y #70): no expone ninguna herramienta del agente de clientes, no usa andina.db ni la
llave de intentos, y abre analitica.db en solo lectura. No tiene resources.

Importante: en stdio, stdout es el canal del protocolo. Nada de print(); el registro va a stderr.
"""

import asyncio
import logging
import sys

import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from asistente.herramientas import ErrorHerramienta
from mcp_investigacion import consultas

log = logging.getLogger("andina-investigacion")

NOMBRE_SERVIDOR = "andina_investigacion"


async def _listar_herramientas(ctx, params) -> types.ListToolsResult:
    return types.ListToolsResult(
        tools=[
            types.Tool(name=d["name"], description=d["description"], input_schema=d["input_schema"])
            for d in consultas.DEFINICIONES
        ]
    )


def _error(e: ErrorHerramienta) -> types.CallToolResult:
    """Mismo JSON de error que andina (2.3): {"error": {"tipo", "reintentable", "mensaje"}}, con isError."""
    return types.CallToolResult(content=[types.TextContent(type="text", text=e.a_json())], is_error=True)


async def _llamar_herramienta(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
    try:
        resultado = consultas.ejecutar(params.name, params.arguments or {})
    except ErrorHerramienta as e:
        log.info("%s -> error %s: %s", params.name, e.tipo, e)
        return _error(e)
    log.info("%s -> ok", params.name)
    return types.CallToolResult(content=[types.TextContent(type="text", text=resultado)])


servidor = Server(NOMBRE_SERVIDOR, on_list_tools=_listar_herramientas, on_call_tool=_llamar_herramienta)


async def _correr() -> None:
    async with stdio_server() as (lectura, escritura):
        log.info("servidor %s iniciado (stdio, solo lectura); herramientas: %s", NOMBRE_SERVIDOR,
                 ", ".join(consultas.NOMBRES))
        await servidor.run(lectura, escritura, servidor.create_initialization_options())


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                        format="[andina-investigacion] %(levelname)s %(message)s")
    # Fallar rápido (#57): antes de abrir stdio. El mensaje va a stderr.
    try:
        consultas.comprobar_base()
    except consultas.ErrorArranqueInvestigacion as e:
        log.error("no se puede arrancar: %s", e)
        sys.exit(1)
    asyncio.run(_correr())
