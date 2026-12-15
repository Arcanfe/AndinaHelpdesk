"""Servidor MCP por stdio: arranca `python -m mcp_server` como lo haría un cliente MCP real.

Estas pruebas solo listan y leen resources: no abren ninguna base de datos (ni andina.db ni la temporal).
Se abre una sola sesión para todo el archivo, para no arrancar el servidor en cada prueba.
"""

import asyncio
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.shared.exceptions import MCPError

RAIZ = Path(__file__).resolve().parent.parent
RECURSOS = RAIZ / "mcp_server" / "recursos"
URI_DESCONOCIDA = "andina://no-existe"


async def _consultar_servidor() -> dict:
    params = StdioServerParameters(command=sys.executable, args=["-m", "mcp_server"], cwd=str(RAIZ))
    async with stdio_client(params) as (lectura, escritura):
        async with ClientSession(lectura, escritura) as sesion:
            await sesion.initialize()
            herramientas = (await sesion.list_tools()).tools
            recursos = (await sesion.list_resources()).resources
            lecturas = {str(r.uri): (await sesion.read_resource(str(r.uri))).contents for r in recursos}
            try:
                await sesion.read_resource(URI_DESCONOCIDA)
                error_uri = None
            except MCPError as e:
                error_uri = e
    return {"herramientas": herramientas, "recursos": recursos, "lecturas": lecturas, "error_uri": error_uri}


@pytest.fixture(scope="module")
def servidor() -> dict:
    return asyncio.run(_consultar_servidor())


def test_lista_las_4_herramientas(servidor):
    nombres = {h.name for h in servidor["herramientas"]}
    assert nombres == {"buscar_pedidos", "obtener_detalle_pedido", "contar_pedidos_por_estado", "procesar_reembolso"}


def test_lista_los_2_resources(servidor):
    por_uri = {str(r.uri): r for r in servidor["recursos"]}
    assert set(por_uri) == {"andina://politica-reembolsos", "andina://faqs"}
    for recurso in por_uri.values():
        assert recurso.name and recurso.description
        assert recurso.mime_type == "text/markdown"


@pytest.mark.parametrize(
    ("uri", "archivo"),
    [("andina://politica-reembolsos", "politica_reembolsos.md"), ("andina://faqs", "faqs.md")],
)
def test_lee_cada_resource(servidor, uri, archivo):
    (contenido,) = servidor["lecturas"][uri]
    assert contenido.mime_type == "text/markdown"
    assert contenido.text == (RECURSOS / archivo).read_text(encoding="utf-8")


def test_uri_desconocida_da_error(servidor):
    error = servidor["error_uri"]
    assert error is not None, "Leer una URI desconocida debería dar error."
    assert error.data["tipo"] == "no_encontrado"
    assert URI_DESCONOCIDA in error.message
    assert "andina://politica-reembolsos" in error.message  # dice cuáles sí existen
