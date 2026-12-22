"""cancelar_pedido (etapa 4.3a, bitácora #53 y #58): reglas, reembolso del total y atomicidad. Sin API.

Datos del seed: PED-0003 (Ana 1, pendiente, contraentrega), PED-0011 (Sofía, pagado, 450.000 con un producto no
retornable), PED-0012 (Sofía, pagado, 950.000: supera el límite sin supervisor), PED-0004 (Lucía, ya cancelado).
"""

import sqlite3
from datetime import datetime
from decimal import Decimal

import pytest

from asistente import herramientas
from asistente.sesion import Sesion
from conftest import ejecutar_error, ejecutar_ok, sesion_de
from pedidos import EstadoCambiado, EstadoPedido, Reembolso, RepositorioCancelacionesSQL


def cancelar(numero: str, sesion: Sesion, motivo: str = "Me arrepentí de la compra") -> dict:
    return ejecutar_ok("cancelar_pedido", {"numero": numero, "motivo": motivo}, sesion)


def cancelar_error(numero: str, sesion: Sesion, motivo: str = "Me arrepentí de la compra") -> dict:
    return ejecutar_error("cancelar_pedido", {"numero": numero, "motivo": motivo}, sesion)


@pytest.fixture
def foto(bd):
    """Estado de un pedido y sus reembolsos (monto, motivo), leídos directamente de la base temporal."""

    def leer(numero: str) -> tuple[str, list[tuple[int, str]]]:
        with sqlite3.connect(bd) as con:
            (estado,) = con.execute("SELECT estado FROM pedidos WHERE numero = ?", (numero,)).fetchone()
            reembolsos = con.execute(
                "SELECT monto, motivo FROM reembolsos WHERE pedido_numero = ? ORDER BY id", (numero,)
            ).fetchall()
        return estado, reembolsos

    return leer


# --- Lo que sí se puede ---


def test_cancelar_pendiente_sin_reembolso(foto):
    resultado = cancelar("PED-0003", sesion_de("PED-0001"))
    assert resultado["ok"] is True
    assert resultado["estado"] == "cancelado"
    assert resultado["reembolso"] is None
    assert foto("PED-0003") == ("cancelado", [])


def test_cancelar_pagado_reembolsa_el_total_aunque_tenga_no_retornables(foto):
    sesion = sesion_de("PED-0011")
    resultado = cancelar("PED-0011", sesion)
    assert resultado["reembolso"] == "450000"
    # El total incluye los audífonos in-ear (no retornables): la regla de retornables no aplica a una cancelación.
    assert foto("PED-0011") == ("cancelado", [(450000, "Cancelación del pedido: Me arrepentí de la compra")])
    detalle = ejecutar_ok("obtener_detalle_pedido", {"numero": "PED-0011"}, sesion)
    assert detalle["estado"] == "cancelado"
    assert detalle["estado_reembolso"] == "total"
    assert detalle["total_reembolsado"] == "450000"


def test_el_reembolso_usa_la_hora_inyectable(monkeypatch, bd):
    monkeypatch.setattr(herramientas, "_ahora", lambda: datetime(2026, 12, 16, 9, 30, 15, 123456))
    cancelar("PED-0011", sesion_de("PED-0011"))
    with sqlite3.connect(bd) as con:
        (fecha,) = con.execute("SELECT fecha FROM reembolsos WHERE pedido_numero = 'PED-0011'").fetchone()
    assert fecha == "2026-12-16T09:30:15"


# --- Reglas ---


@pytest.mark.parametrize(("numero", "estado"), [("PED-0002", "enviado"), ("PED-0001", "entregado")])
def test_estado_no_permitido(foto, numero, estado):
    antes = foto(numero)
    error = cancelar_error(numero, sesion_de(numero))
    assert error["tipo"] == "regla_negocio"
    assert f"está '{estado}'" in error["mensaje"]
    assert "pendientes o pagados" in error["mensaje"]
    assert foto(numero) == antes


def test_cancelar_dos_veces_no_duplica(foto):
    sesion = sesion_de("PED-0011")
    cancelar("PED-0011", sesion)
    error = cancelar_error("PED-0011", sesion)
    assert error["tipo"] == "regla_negocio"
    assert "ya está cancelado" in error["mensaje"]
    estado, reembolsos = foto("PED-0011")
    assert estado == "cancelado"
    assert len(reembolsos) == 1


def test_pedido_ya_cancelado_del_seed(foto):
    error = cancelar_error("PED-0004", sesion_de("PED-0009"))  # Lucía
    assert error["tipo"] == "regla_negocio"
    assert "ya está cancelado" in error["mensaje"]
    assert foto("PED-0004") == ("cancelado", [])  # Su reembolso va por procesar_reembolso (4.3b, #59)


def test_pedido_de_otro_cliente_es_no_encontrado(foto):
    ana = sesion_de("PED-0001")
    ajeno = cancelar_error("PED-0011", ana)
    inexistente = cancelar_error("PED-9999", ana)
    assert ajeno["tipo"] == inexistente["tipo"] == "no_encontrado"
    assert ajeno["mensaje"] == inexistente["mensaje"].replace("PED-9999", "PED-0011")
    assert foto("PED-0011") == ("pagado", [])


def test_sin_verificar_pide_identidad(foto):
    error = cancelar_error("PED-0011", Sesion())
    assert error["tipo"] == "identidad_requerida"
    assert foto("PED-0011") == ("pagado", [])


def test_por_encima_del_limite_no_cambia_nada(foto):
    error = cancelar_error("PED-0012", sesion_de("PED-0011"))
    assert error["tipo"] == "regla_negocio"
    assert "supervisor" in error["mensaje"]
    assert "supera_autoridad" in error["mensaje"]
    assert "No se canceló" in error["mensaje"]
    assert foto("PED-0012") == ("pagado", [])


@pytest.mark.parametrize(("limite", "permitido"), [("450000", True), ("449999", False)])
def test_borde_del_limite(monkeypatch, foto, limite, permitido):
    # El límite es "más de": un reembolso exactamente igual al límite se permite.
    monkeypatch.setattr(herramientas, "LIMITE_REEMBOLSO_SIN_SUPERVISOR", Decimal(limite))
    sesion = sesion_de("PED-0011")
    if permitido:
        cancelar("PED-0011", sesion)
        assert foto("PED-0011")[0] == "cancelado"
    else:
        assert cancelar_error("PED-0011", sesion)["tipo"] == "regla_negocio"
        assert foto("PED-0011") == ("pagado", [])


def test_el_limite_cuenta_reembolsos_previos(bd, foto):
    # Un pagado con un reembolso previo de 400.000: se reembolsa el resto (50.000), pero suma 450.000 en el pedido.
    with sqlite3.connect(bd) as con:
        con.execute(
            "INSERT INTO reembolsos (pedido_numero, monto, motivo, fecha) "
            "VALUES ('PED-0011', 400000, 'x', '2026-12-15')"
        )
    resultado = cancelar("PED-0011", sesion_de("PED-0011"))
    assert resultado["reembolso"] == "50000"


@pytest.mark.parametrize("motivo", ["", "   "])
def test_motivo_vacio(foto, motivo):
    error = cancelar_error("PED-0011", sesion_de("PED-0011"), motivo=motivo)
    assert error["tipo"] == "validacion"
    assert foto("PED-0011") == ("pagado", [])


# --- Atomicidad ---


def test_si_falla_el_reembolso_el_pedido_no_queda_cancelado(bd, foto):
    # Falla simulada DENTRO de la base: el INSERT del reembolso aborta después de que el UPDATE ya se ejecutó.
    with sqlite3.connect(bd) as con:
        con.execute(
            "CREATE TRIGGER falla_reembolso BEFORE INSERT ON reembolsos "
            "BEGIN SELECT RAISE(ABORT, 'falla simulada'); END"
        )
    error = cancelar_error("PED-0011", sesion_de("PED-0011"))
    assert error["tipo"] == "transitorio"
    assert foto("PED-0011") == ("pagado", [])  # La transacción deshizo también el cambio de estado


def test_si_el_estado_cambio_no_se_registra_nada(bd, foto):
    # Entre la validación y la escritura otro cambio llegó antes: el UPDATE ... AND estado = ? no toca ninguna fila.
    repo = RepositorioCancelacionesSQL(bd)
    reembolso = Reembolso("PED-0003", Decimal("75000"), "x", datetime(2026, 12, 16))
    with pytest.raises(EstadoCambiado):
        repo.cancelar("PED-0003", EstadoPedido.PAGADO, reembolso)  # Está pendiente, no pagado
    assert foto("PED-0003") == ("pendiente", [])


def test_estado_cambiado_llega_como_regla(monkeypatch, foto):
    class RepoQueSiempreLlegaTarde:
        def cancelar(self, numero, estado_esperado, reembolso):
            raise EstadoCambiado(numero)

    monkeypatch.setattr(herramientas, "_repo_cancelaciones", RepoQueSiempreLlegaTarde())
    error = cancelar_error("PED-0011", sesion_de("PED-0011"))
    assert error["tipo"] == "regla_negocio"
    assert "cambió" in error["mensaje"]
