"""Tipos de error: cada falla sale con el JSON {"error": {"tipo", "reintentable", "mensaje"}} que le corresponde.

Salvo la prueba de identidad_requerida, todas usan una sesión verificada (Ana Gómez, dueña de PED-0001).
"""

import pytest

from asistente import herramientas
from asistente.sesion import Sesion
from conftest import ejecutar_error, ejecutar_ok, sesion_de
from pedidos import RepositorioPedidosSQL, RepositorioReembolsosSQL


@pytest.mark.parametrize(
    ("datos", "mensaje"),
    [
        ({"desde": "15-12-2026"}, "'desde' debe tener formato YYYY-MM-DD; se recibió '15-12-2026'."),
        ({"nombre": "Ana"}, "Dato desconocido: 'nombre'. Los datos válidos son: estado, desde, hasta."),
        (
            {"estado": "xyz"},
            "El dato 'estado' no es válido: 'xyz'. Los valores válidos son: "
            "pendiente, pagado, enviado, entregado, cancelado, devuelto.",
        ),
    ],
    ids=["fecha mal escrita", "dato desconocido", "estado inválido"],
)
def test_validacion(datos, mensaje):
    error = ejecutar_error("buscar_pedidos", datos, sesion_de("PED-0001"))
    assert error == {"tipo": "validacion", "reintentable": False, "mensaje": mensaje}


def test_dato_obligatorio_faltante_es_validacion():
    error = ejecutar_error("obtener_detalle_pedido", {}, sesion_de("PED-0001"))
    assert error == {"tipo": "validacion", "reintentable": False, "mensaje": "Falta el dato obligatorio: 'numero'."}


def test_no_encontrado():
    error = ejecutar_error("obtener_detalle_pedido", {"numero": "PED-9999"}, sesion_de("PED-0001"))
    assert error == {
        "tipo": "no_encontrado",
        "reintentable": False,
        "mensaje": "No existe un pedido con número 'PED-9999'.",
    }


def test_regla_negocio():
    error = ejecutar_error("procesar_reembolso", {"numero": "PED-0002", "monto": 1000, "motivo": "x"}, sesion_de("PED-0002"))
    assert error["tipo"] == "regla_negocio"
    assert error["reintentable"] is False


def test_transitorio_si_la_base_no_esta_disponible(tmp_path, monkeypatch):
    sesion = sesion_de("PED-0001")  # se verifica antes de quitar la base
    no_existe = tmp_path / "no-existe.db"
    monkeypatch.setattr(herramientas, "_repo_pedidos", RepositorioPedidosSQL(no_existe))
    monkeypatch.setattr(herramientas, "_repo_reembolsos", RepositorioReembolsosSQL(no_existe))
    error = ejecutar_error("buscar_pedidos", {}, sesion)
    assert error == {
        "tipo": "transitorio",
        "reintentable": True,
        "mensaje": "La base de datos no está disponible; la operación no se completó.",
    }
    assert not no_existe.exists()  # mode=rw: no crea una base vacía


def test_interno_con_una_excepcion_simulada(monkeypatch, caplog):
    def con_error_de_programacion(sesion, **datos):
        int("no-es-numero")  # ValueError de un bug, no de quien llama

    monkeypatch.setitem(herramientas._EJECUTORES, "buscar_pedidos", con_error_de_programacion)
    error = ejecutar_error("buscar_pedidos", {}, sesion_de("PED-0001"))

    assert error == {
        "tipo": "interno",
        "reintentable": False,
        "mensaje": "Ocurrió un error interno; la operación no se completó.",
    }
    # El detalle no le llega a quien llama, pero queda en el registro con su traceback.
    assert "no-es-numero" not in error["mensaje"]
    assert any(r.exc_info for r in caplog.records if r.name == herramientas.log.name)


def test_resultado_vacio_no_es_error():
    # Ana Gómez (PED-0001) no tiene pedidos devueltos.
    resultado = ejecutar_ok("buscar_pedidos", {"estado": "devuelto"}, sesion_de("PED-0001"))
    assert resultado == {"cantidad": 0, "pedidos": []}


def test_identidad_requerida():
    error = ejecutar_error("buscar_pedidos", {}, Sesion())
    assert error["tipo"] == "identidad_requerida"
    assert error["reintentable"] is False
    assert "email" in error["mensaje"] and "verificar_identidad" in error["mensaje"]
