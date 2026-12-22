"""Consistencia de nombres de herramientas (pendientes del experimento #39 de la bitácora).

El nombre de una herramienta es la clave que une la definición, el ejecutor, la lista blanca del MCP y los permisos
de Claude Code. Si se renombra en un lugar y no en los demás, estas pruebas fallan de inmediato.
"""

import json
from pathlib import Path

import pytest

from asistente import herramientas
from asistente.sesion import Sesion
from conftest import ejecutar_error
from mcp_server.servidor import HERRAMIENTAS_EXPUESTAS

RAIZ = Path(__file__).resolve().parent.parent
SETTINGS = RAIZ / ".claude" / "settings.json"
PREFIJO_ANDINA = "mcp__andina__"

NOMBRES_DEFINICIONES = {d["name"] for d in herramientas.DEFINICIONES}


def test_definiciones_y_ejecutores_tienen_los_mismos_nombres():
    ejecutores = set(herramientas._EJECUTORES)
    assert NOMBRES_DEFINICIONES == ejecutores, (
        f"Sin ejecutor: {sorted(NOMBRES_DEFINICIONES - ejecutores)}; "
        f"sin definición: {sorted(ejecutores - NOMBRES_DEFINICIONES)}"
    )


def test_no_hay_nombres_repetidos_en_definiciones():
    nombres = [d["name"] for d in herramientas.DEFINICIONES]
    assert len(nombres) == len(set(nombres))


@pytest.mark.parametrize("nombre", HERRAMIENTAS_EXPUESTAS)
def test_cada_herramienta_expuesta_por_mcp_existe(nombre):
    assert nombre in NOMBRES_DEFINICIONES, f"HERRAMIENTAS_EXPUESTAS tiene '{nombre}', que no está en DEFINICIONES."


def _herramientas_con_permiso() -> list[tuple[str, str]]:
    """(lista, herramienta) de cada regla mcp__andina__... en .claude/settings.json."""
    permisos = json.loads(SETTINGS.read_text(encoding="utf-8")).get("permissions", {})
    return [
        (lista, regla.removeprefix(PREFIJO_ANDINA))
        for lista, reglas in permisos.items()
        if isinstance(reglas, list)
        for regla in reglas
        if regla.startswith(PREFIJO_ANDINA)
    ]


def test_settings_tiene_reglas_para_andina():
    # Si esto falla, el archivo cambió de forma y la prueba siguiente no estaría revisando nada.
    assert _herramientas_con_permiso(), "No se encontraron reglas mcp__andina__... en .claude/settings.json."


@pytest.mark.parametrize(("lista", "nombre"), _herramientas_con_permiso())
def test_cada_permiso_de_settings_apunta_a_una_herramienta_que_existe(lista, nombre):
    assert nombre in NOMBRES_DEFINICIONES, (
        f".claude/settings.json tiene '{PREFIJO_ANDINA}{nombre}' en '{lista}', pero no existe esa herramienta."
    )


def test_ejecutor_sin_definicion_responde_error_claro(monkeypatch):
    # Antes de cerrar el pendiente de #39, este caso escapaba con StopIteration.
    monkeypatch.setitem(herramientas._EJECUTORES, "solo_ejecutor", lambda sesion, **datos: {})
    error = ejecutar_error("solo_ejecutor", {}, Sesion())
    assert error == {
        "tipo": "validacion",
        "reintentable": False,
        "mensaje": "La herramienta 'solo_ejecutor' no existe.",
    }


@pytest.mark.parametrize("nombre", ["procesar_reembolso", "cancelar_pedido"])
def test_las_que_mueven_dinero_o_cambian_un_pedido_piden_permiso(nombre):
    # En Claude Code, cada llamada se aprueba a mano (ask), nunca sola (allow). cancelar_pedido desde la 4.3a (#58).
    reglas = _herramientas_con_permiso()
    assert ("ask", nombre) in reglas
    assert ("allow", nombre) not in reglas


def test_cada_herramienta_tiene_una_regla_en_settings():
    # Una herramienta nueva sin regla pediría permiso con el mensaje por defecto: mejor decidirlo a propósito.
    assert {nombre for _, nombre in _herramientas_con_permiso()} == NOMBRES_DEFINICIONES
