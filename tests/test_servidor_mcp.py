"""Servidor MCP por stdio: arranca `python -m mcp_server` como lo haría un cliente MCP real.

- Las pruebas de listar y leer resources no consultan la base, pero el servidor la comprueba al arrancar (#57): les
  damos una base temporal sembrada y la llave de pruebas, nunca andina.db. Comparten una sola sesión, para no
  arrancar el servidor en cada prueba.
- La prueba de procesar_reembolso sí usa la base: arranca su propio servidor con ANDINA_RUTA_BD apuntando a la
  base temporal sembrada de la prueba (fixture `bd` de conftest.py), nunca a andina.db, y con "hoy" fijo en
  HOY_PRUEBAS (ARRANQUE_CON_HOY_FIJO), nunca con la fecha real.
"""

import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.shared.exceptions import MCPError

from scripts.entorno_pruebas import ARRANQUE_CON_HOY_FIJO, CLAVE_INTENTOS_PRUEBAS, HOY_PRUEBAS
from scripts.seed import sembrar

RAIZ = Path(__file__).resolve().parent.parent
RECURSOS = RAIZ / "mcp_server" / "recursos"
URI_DESCONOCIDA = "andina://no-existe"


async def _consultar_servidor(ruta_bd: Path) -> dict:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server"],
        cwd=str(RAIZ),
        env={"ANDINA_RUTA_BD": str(ruta_bd), "ANDINA_CLAVE_INTENTOS": CLAVE_INTENTOS_PRUEBAS},
    )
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
def servidor(tmp_path_factory) -> dict:
    ruta = tmp_path_factory.mktemp("servidor") / "recursos.db"
    sembrar(ruta, hoy=HOY_PRUEBAS)
    return asyncio.run(_consultar_servidor(ruta))


def test_lista_las_7_herramientas(servidor):
    nombres = {h.name for h in servidor["herramientas"]}
    assert nombres == {
        "verificar_identidad",
        "buscar_pedidos",
        "obtener_detalle_pedido",
        "contar_pedidos_por_estado",
        "procesar_reembolso",
        "cancelar_pedido",
        "escalar_a_humano",
    }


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


async def _llamar_con_base(ruta_bd: Path, *llamadas: tuple[str, dict]) -> list:
    """Arranca UN servidor MCP con la base indicada y "hoy" = HOY_PRUEBAS, y hace las llamadas en orden.

    Todas van al mismo proceso, así que comparten su sesión (una por proceso). Devuelve los resultados.
    """
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", ARRANQUE_CON_HOY_FIJO, HOY_PRUEBAS.isoformat()],
        cwd=str(RAIZ),
        env={"ANDINA_RUTA_BD": str(ruta_bd), "ANDINA_CLAVE_INTENTOS": CLAVE_INTENTOS_PRUEBAS},
    )
    async with stdio_client(params) as (lectura, escritura):
        async with ClientSession(lectura, escritura) as sesion:
            await sesion.initialize()
            return [await sesion.call_tool(herramienta, datos) for herramienta, datos in llamadas]


def _error_de(resultado) -> dict:
    assert resultado.is_error is True
    return json.loads(resultado.content[0].text)["error"]


REEMBOLSO_PED_0008 = ("procesar_reembolso", {"numero": "PED-0008", "monto": 400000, "motivo": "Prueba MCP"})
VERIFICAR_MARTA = ("verificar_identidad", {"email": "marta.salazar@example.com", "numero_pedido": "PED-0008"})


def test_reembolso_sin_verificar_por_mcp_pide_identidad(bd, filas_reembolsos):
    antes = filas_reembolsos()
    (resultado,) = asyncio.run(_llamar_con_base(bd, REEMBOLSO_PED_0008))
    error = _error_de(resultado)
    assert error["tipo"] == "identidad_requerida"
    assert error["reintentable"] is False
    assert "verificar_identidad" in error["mensaje"]
    assert filas_reembolsos() == antes


def test_reembolso_bloqueado_por_mcp_con_base_temporal(bd, filas_reembolsos):
    # Marca la base temporal para distinguirla de andina.db: el reembolso previo de PED-0008 pasa de 500.000
    # a 450.000. Si el servidor ignorara ANDINA_RUTA_BD y leyera andina.db, el mensaje diría 500000.
    with sqlite3.connect(bd) as con:
        con.execute("UPDATE reembolsos SET monto = 450000 WHERE pedido_numero = 'PED-0008'")
    antes = filas_reembolsos()

    # Verificar y reembolsar en el mismo proceso: la sesión del servidor recuerda a Marta entre llamadas.
    # 450.000 + 400.000 = 850.000: no supera el total (900.000), pero sí el límite de 800.000.
    verificacion, resultado = asyncio.run(_llamar_con_base(bd, VERIFICAR_MARTA, REEMBOLSO_PED_0008))

    assert verificacion.is_error is False
    assert json.loads(verificacion.content[0].text)["nombre"] == "Marta Salazar"
    error = _error_de(resultado)
    assert error["tipo"] == "regla_negocio"
    assert error["reintentable"] is False
    assert "supervisor" in error["mensaje"]
    assert "ya reembolsado 450000 COP" in error["mensaje"]  # leyó la base temporal
    assert filas_reembolsos() == antes


def test_una_sesion_mcp_nueva_empieza_sin_verificar(bd):
    # Lo que pasa al reanudar o bifurcar en el agente (bitácora #50): otro proceso, otra Sesion.
    detalle = ("obtener_detalle_pedido", {"numero": "PED-0008"})
    verificacion, primero = asyncio.run(_llamar_con_base(bd, VERIFICAR_MARTA, detalle))
    assert verificacion.is_error is False
    assert primero.is_error is False

    (segundo,) = asyncio.run(_llamar_con_base(bd, detalle))
    assert _error_de(segundo)["tipo"] == "identidad_requerida"


def test_escalar_sin_verificar_por_mcp(bd):
    # escalar_a_humano no exige identidad (bitácora #49): el ticket queda sin cliente y con el contacto declarado.
    escalar = ("escalar_a_humano", {
        "categoria": "identidad_no_verificable",
        "resumen": "No recuerda ningún número de pedido y quiere revisar una compra.",
        "intentado": "Se le pidieron el email y un número de pedido; no tiene el número.",
        "sugerencia": "Contactarlo y verificar su identidad por otro medio.",
        "contacto": "julian@correo.test",
    })
    (resultado,) = asyncio.run(_llamar_con_base(bd, escalar))
    assert resultado.is_error is False
    datos = json.loads(resultado.content[0].text)
    assert datos["ticket"] == "TCK-0004"  # Los 3 sembrados son TCK-0001…0003: escribió en la base temporal
    assert datos["identidad_verificada"] is False
    with sqlite3.connect(bd) as con:
        fila = con.execute("SELECT cliente_id, identidad_verificada, estado FROM tickets WHERE id = 4").fetchone()
    assert fila == (None, 0, "escalado")


def test_uri_desconocida_da_error(servidor):
    error = servidor["error_uri"]
    assert error is not None, "Leer una URI desconocida debería dar error."
    assert error.data["tipo"] == "no_encontrado"
    assert URI_DESCONOCIDA in error.message
    assert "andina://politica-reembolsos" in error.message  # dice cuáles sí existen
