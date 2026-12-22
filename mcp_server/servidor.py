"""Servidor MCP por stdio que expone herramientas de asistente/herramientas.py y resources de solo lectura.

Herramientas (lo que el servidor *hace*): no duplica nada. El nombre, la descripción y el input_schema salen de
`herramientas.DEFINICIONES`, y la ejecución pasa por `herramientas.ejecutar()`. Las reglas de negocio viven solo allí.

Resources (contenido de consulta): archivos .md de `mcp_server/recursos/`, publicados según `RECURSOS`.

Importante: en stdio, stdout es el canal del protocolo. Nada de print(); la depuración va a stderr.
"""

import asyncio
import logging
import sys
from pathlib import Path
from typing import NamedTuple

import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import MCPError

from asistente import herramientas
from asistente.arranque import ErrorArranque, comprobar_arranque
from asistente.sesion import Sesion

# El registro se configura en main(), no al importar: el agente importa HERRAMIENTAS_EXPUESTAS de aquí.
log = logging.getLogger("andina-mcp")

# Lista blanca: solo estas herramientas se publican y se pueden llamar por MCP.
HERRAMIENTAS_EXPUESTAS: tuple[str, ...] = (
    "verificar_identidad",
    "buscar_pedidos",
    "obtener_detalle_pedido",
    "contar_pedidos_por_estado",
    "procesar_reembolso",
    "cancelar_pedido",
    "escalar_a_humano",
)


# Una sesión por proceso: cada cliente MCP arranca su propio servidor por stdio, así que no se comparte entre clientes.
_SESION = Sesion()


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
        resultado = herramientas.ejecutar(nombre, params.arguments or {}, _SESION)
    except herramientas.ErrorHerramienta as e:
        log.info("%s -> error %s: %s", nombre, e.tipo, e)
        return _error(e)
    log.info("%s -> ok", nombre)
    return types.CallToolResult(content=[types.TextContent(type="text", text=resultado)])


# --- Resources (solo lectura) -------------------------------------------------


class Recurso(NamedTuple):
    archivo: str
    nombre: str
    descripcion: str


CARPETA_RECURSOS = Path(__file__).parent / "recursos"
TIPO_RECURSOS = "text/markdown"

# Lista blanca de resources: URI -> archivo en CARPETA_RECURSOS.
RECURSOS: dict[str, Recurso] = {
    "andina://politica-reembolsos": Recurso(
        "politica_reembolsos.md",
        "Política de reembolsos",
        "Reglas para reembolsar un pedido: cuándo se puede, cuánto y qué se necesita. "
        "Léela antes de pedir o prometer un reembolso.",
    ),
    "andina://faqs": Recurso(
        "faqs.md",
        "Preguntas frecuentes",
        "Respuestas a las preguntas frecuentes de los clientes: estado de pedidos, envíos, cómo pedir un "
        "reembolso y qué hacer si se bloquea.",
    ),
}


def _error_recurso(codigo: int, tipo: str, mensaje: str) -> MCPError:
    """Error JSON-RPC con el mismo `data` que los errores de herramientas (tipo y reintentable)."""
    return MCPError(code=codigo, message=mensaje, data={"tipo": tipo, "reintentable": False})


async def _listar_recursos(ctx, params) -> types.ListResourcesResult:
    return types.ListResourcesResult(
        resources=[
            types.Resource(uri=uri, name=r.nombre, description=r.descripcion, mime_type=TIPO_RECURSOS)
            for uri, r in RECURSOS.items()
        ]
    )


async def _leer_recurso(ctx, params: types.ReadResourceRequestParams) -> types.ReadResourceResult:
    uri = str(params.uri)
    recurso = RECURSOS.get(uri)
    if recurso is None:
        log.warning("recurso inexistente: %s", uri)
        raise _error_recurso(
            types.INVALID_PARAMS,
            "no_encontrado",
            f"No existe el recurso '{uri}'. Los recursos disponibles son: {', '.join(RECURSOS)}.",
        )
    ruta = CARPETA_RECURSOS / recurso.archivo
    try:
        # Se lee en cada petición: si se edita el .md, no hay que reiniciar el servidor.
        texto = ruta.read_text(encoding="utf-8")
    except FileNotFoundError:
        log.error("falta el archivo del recurso %s: %s", uri, ruta)
        raise _error_recurso(
            types.INTERNAL_ERROR,
            "interno",
            f"El recurso '{uri}' no está disponible: falta el archivo mcp_server/recursos/{recurso.archivo}.",
        ) from None
    log.info("recurso %s -> ok", uri)
    return types.ReadResourceResult(
        contents=[types.TextResourceContents(uri=uri, mime_type=TIPO_RECURSOS, text=texto)]
    )


servidor = Server(
    "andina",
    on_list_tools=_listar_herramientas,
    on_call_tool=_llamar_herramienta,
    on_list_resources=_listar_recursos,
    on_read_resource=_leer_recurso,
)


async def _correr() -> None:
    async with stdio_server() as (lectura, escritura):
        log.info(
            "servidor andina iniciado (stdio); herramientas: %s; recursos: %s",
            ", ".join(HERRAMIENTAS_EXPUESTAS),
            ", ".join(RECURSOS),
        )
        await servidor.run(lectura, escritura, servidor.create_initialization_options())


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="[andina-mcp] %(levelname)s %(message)s")
    # Fallar rápido (#57): antes de abrir stdio. El mensaje va a stderr; stdout es el canal del protocolo.
    try:
        comprobar_arranque()
    except ErrorArranque as e:
        log.error("no se puede arrancar: %s", e)
        sys.exit(1)
    asyncio.run(_correr())
