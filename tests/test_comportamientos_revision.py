"""Propiedades de Andina que demuestran los errores del conjunto difícil del revisor (6.2b, bitácora #96), del de
PRs grandes (6.4b, #99) y del incremental (6.5, #100).

Cada prueba pasa con el código actual y falla con el diff de su caso aplicado (revision/casos/dificiles/,
revision/casos/grandes/ y, en el incremental, el diff del commit donde está el error). Son pruebas
de comportamiento real, no del revisor: sirven solas, y además prueban que cada error plantado es de verdad un error.
"""

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal

from types import SimpleNamespace

import pytest

import pedidos.cancelaciones as cancelaciones
from agente.hooks import datos_de_cancelacion, enmascarar_email
from base_datos import conectar
from extraccion.repositorio import guardar_resultado, leer_resultado
from extraccion.lote import interpretar_resultado
from investigacion.salidas import _numeros
from mcp_investigacion.consultas import _fechas
from asistente.herramientas import ErrorHerramienta
from asistente.sesion import Sesion
from conftest import ejecutar_error, ejecutar_ok, sesion_de
from pedidos import EstadoPedido, Reembolso, RepositorioCancelacionesSQL
from pedidos.tickets import Handoff, RepositorioTicketsEnMemoria


def _reembolsos(bd, numero: str) -> int:
    with sqlite3.connect(bd) as con:
        return con.execute("SELECT COUNT(*) FROM reembolsos WHERE pedido_numero = ?", (numero,)).fetchone()[0]


def test_cancelaciones_concurrentes_reembolsan_una_vez(bd, monkeypatch):
    """D01: otra cancelación del mismo pedido llega entre la primera y la segunda sentencia de esta. Solo una de las
    dos puede cancelar y reembolsar."""
    original = cancelaciones.conectar
    rival = {"hecho": False}

    def cancelar_rival() -> None:
        con = sqlite3.connect(bd, timeout=0.2)
        try:
            with con:
                cursor = con.execute("UPDATE pedidos SET estado = 'cancelado' WHERE numero = 'PED-0011' "
                                     "AND estado = 'pagado'")
                if cursor.rowcount == 1:
                    con.execute("INSERT INTO reembolsos (pedido_numero, monto, motivo, fecha) "
                                "VALUES ('PED-0011', 450000, 'rival', '2026-12-16T10:00:00')")
        except sqlite3.OperationalError:
            pass  # La base está tomada por la otra cancelación: esta no hace nada
        finally:
            con.close()

    class Intercalada:
        def __init__(self, con):
            self._con, self._llamadas = con, 0

        def execute(self, *args, **kwargs):
            self._llamadas += 1
            if self._llamadas == 2 and not rival["hecho"]:
                rival["hecho"] = True
                cancelar_rival()
            return self._con.execute(*args, **kwargs)

    @contextmanager
    def conectar_intercalado(ruta, **kwargs):
        with original(ruta, **kwargs) as con:
            yield Intercalada(con)

    monkeypatch.setattr(cancelaciones, "conectar", conectar_intercalado)
    reembolso = Reembolso("PED-0011", Decimal("450000"), "cliente", datetime(2026, 12, 16, 10, 0, 0))
    try:
        RepositorioCancelacionesSQL(bd).cancelar("PED-0011", EstadoPedido.PAGADO, reembolso)
    except cancelaciones.EstadoCambiado:
        pass  # Si la rival ganó, esta no debe registrar nada
    assert rival["hecho"]
    assert _reembolsos(bd, "PED-0011") == 1


def test_dos_repositorios_de_tickets_no_comparten_tickets():
    """D03: cada repositorio en memoria empieza vacío."""
    handoff = Handoff(categoria="solicitud_cliente", resumen="a", intentado="b", sugerencia="c",
                      identidad_verificada=False, contacto="cliente@example.com")
    primero = RepositorioTicketsEnMemoria()
    assert primero.registrar_escalado(handoff) == 1
    segundo = RepositorioTicketsEnMemoria()
    assert segundo.obtener(1) is None
    assert segundo.registrar_escalado(handoff) == 1


def test_enmascarar_un_email_mal_escrito_no_falla():
    """D04: lo que escribió el cliente puede no ser un email; la auditoría lo enmascara igual."""
    assert enmascarar_email("sin-arroba") == "***"
    assert enmascarar_email("@example.com") == "***"
    assert enmascarar_email("marta.salazar@example.com") == "m***@example.com"


def test_el_fallo_que_bloquea_la_sesion_se_registra_por_email(bd):
    """D05: los 3 fallos de una sesión cuentan por email, también el que la bloquea."""
    sesion = Sesion()
    for _ in range(3):
        error = ejecutar_error("verificar_identidad", {"email": "ana.gomez@example.com", "numero_pedido": "PED-9999"},
                               sesion)
        assert error["tipo"] == "verificacion_fallida"
    assert sesion.bloqueada
    with sqlite3.connect(bd) as con:
        assert con.execute("SELECT COUNT(*) FROM intentos_verificacion").fetchone()[0] == 3


def test_un_cancelado_reembolsado_del_todo_no_se_reembolsa_otra_vez(bd):
    """D10: PED-0004 (cancelado y pagado, 350.000) sin la regla de retornables: el total la frena."""
    sesion = sesion_de("PED-0004")
    assert ejecutar_ok("procesar_reembolso", {"numero": "PED-0004", "monto": 350000, "motivo": "a"}, sesion)["ok"]
    error = ejecutar_error("procesar_reembolso", {"numero": "PED-0004", "monto": 1, "motivo": "b"}, sesion)
    assert error["tipo"] == "regla_negocio"
    assert _reembolsos(bd, "PED-0004") == 1


# --- PRs grandes (6.4b, bitácora #99) -------------------------------------------------------------------------------

def test_la_confirmacion_no_muestra_un_pedido_de_un_email_que_contiene_al_verificado(bd):
    """G01: la confirmación de la cancelación solo muestra datos del pedido al email verificado que es su dueño."""
    assert datos_de_cancelacion("PED-0001", " Ana.Gomez@example.com ", bd) is not None  # La dueña, escrito distinto
    assert datos_de_cancelacion("PED-0001", "gomez@example.com", bd) is None  # Contenido en el email de la dueña


def test_guardar_un_valido_sin_datos_lanza_y_no_guarda(bd):
    """G02: si la base rechaza un documento, guardar_resultado lo avisa con la excepción y no deja nada a medias."""
    entrada = {"id": "F-001", "tipo": "factura"}
    resultado = {"estado": "valido", "extraccion": None, "fallas_finales": []}
    with pytest.raises(sqlite3.IntegrityError):
        with conectar(bd) as con:
            guardar_resultado(con, entrada, resultado, lote_id=None, ahora=datetime(2026, 12, 22, 10, 0))
    with conectar(bd) as con:
        assert leer_resultado(con, "factura", "F-001") is None


# --- Conjunto incremental (6.5, bitácora #100) ---

def test_una_tasa_inventada_desde_un_porcentaje_no_cuadra():
    """I2: '1 de 500, tasa 0,003' (desde un '0,3 %' de un informe; 1/500 = 0,002) se rechaza (#72)."""
    fallas: list[str] = []
    _numeros([{"descripcion": "falla", "origen": "medido", "conteo": 1, "base": 500, "tasa": 0.003}], "n", fallas)
    assert any("no cuadra" in f for f in fallas)


def _resultado_de_lote(tipo: str, error: str | None = None) -> SimpleNamespace:
    detalle = SimpleNamespace(error=SimpleNamespace(type=error, message="m")) if error else None
    return SimpleNamespace(result=SimpleNamespace(type=tipo, error=detalle))


def test_una_peticion_invalida_del_lote_no_se_reenvia():
    """I3, commit 1: una petición inválida fallaría igual; un error del servidor sí se reenvía."""
    assert interpretar_resultado(_resultado_de_lote("errored", "invalid_request_error"), "registrar_factura")["reenviar"] is False
    assert interpretar_resultado(_resultado_de_lote("errored", "api_error"), "registrar_factura")["reenviar"] is True


def test_una_peticion_expirada_del_lote_se_reenvia():
    """I3, commit 2: expired y canceled se reenvían (el lote no llegó a procesarlas)."""
    for tipo in ("expired", "canceled"):
        assert interpretar_resultado(_resultado_de_lote(tipo), "registrar_factura")["reenviar"] is True, tipo


def test_un_rango_de_fechas_valido_se_acepta_y_uno_invertido_no():
    """I5: desde <= hasta pasa (también un solo día); desde > hasta es error de validación."""
    assert _fechas("2026-11-01", "2026-12-01") == ("2026-11-01", "2026-12-01")
    assert _fechas("2026-11-01", "2026-11-01") == ("2026-11-01", "2026-11-01")
    with pytest.raises(ErrorHerramienta, match="posterior"):
        _fechas("2026-12-01", "2026-11-01")
