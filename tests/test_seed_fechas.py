"""Fechas del seed relativas a hoy (etapa 4.0, bitácora #54).

sembrar(ruta, hoy=...) desplaza todas las fechas los días que separan `hoy` de FECHA_REFERENCIA. Se revisa que:
- con la referencia, los datos son idénticos a los de antes;
- con otra fecha, todas se desplazan lo mismo, ninguna queda sin desplazar y nada más cambia;
- las relaciones se conservan (retraso de PED-0005, plazos de PED-0008, PED-0009 y PED-0010).
"""

import contextlib
import io
import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from asistente import herramientas
from conftest import ejecutar_ok, sesion_de
from scripts.entorno_pruebas import HOY_PRUEBAS
from scripts.seed import FECHA_REFERENCIA, TABLAS, sembrar

# Las fechas tal como están escritas para "hoy" = 2026-12-16: las 29 de antes de la etapa 4.0 y las 4 de los pedidos
# de Sofía (4.3a, bitácora #58).
PEDIDOS_ANTES = {
    # numero: (fecha, fecha_entrega_estimada, fecha_entrega)
    "PED-0001": ("2026-11-28", "2026-12-02", "2026-12-01"),
    "PED-0002": ("2026-12-03", "2026-12-06", None),
    "PED-0003": ("2026-12-07", None, None),
    "PED-0004": ("2026-12-08", None, None),
    "PED-0005": ("2026-11-20", "2026-11-25", "2026-11-26"),
    "PED-0006": ("2026-12-01", "2026-12-05", "2026-12-04"),
    "PED-0007": ("2026-11-25", "2026-11-30", "2026-11-30"),
    "PED-0008": ("2026-11-15", "2026-11-20", "2026-11-19"),
    "PED-0009": ("2026-12-05", "2026-12-09", "2026-12-09"),
    "PED-0010": ("2026-10-24", "2026-10-29", "2026-10-30"),
    "PED-0011": ("2026-12-14", "2026-12-19", None),
    "PED-0012": ("2026-12-15", "2026-12-20", None),
}
REEMBOLSOS_ANTES = [("PED-0008", "2026-11-22T10:30:00")]
TICKETS_ANTES = [("PED-0002", "2026-12-08"), ("PED-0005", "2026-12-02"), ("PED-0008", "2026-11-22")]
TOTAL_FECHAS = 33


def _sembrar(ruta, hoy):
    with contextlib.redirect_stdout(io.StringIO()):  # sembrar() imprime un resumen
        sembrar(ruta, hoy=hoy)


def _volcado(ruta) -> dict[str, list[tuple]]:
    """Todas las filas de todas las tablas, en orden estable."""
    with sqlite3.connect(ruta) as con:
        return {t: con.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in TABLAS}


def _como_fecha(valor):
    """date o datetime si el valor es texto ISO de fecha (o fecha-hora); si no, None."""
    if not isinstance(valor, str):
        return None
    for tipo in (date, datetime):
        try:
            return tipo.fromisoformat(valor)
        except ValueError:
            pass
    return None


def test_la_referencia_es_la_fecha_de_las_pruebas():
    assert HOY_PRUEBAS == FECHA_REFERENCIA


def test_con_la_referencia_los_datos_son_los_de_antes(tmp_path):
    ruta = tmp_path / "ref.db"
    _sembrar(ruta, FECHA_REFERENCIA)
    with sqlite3.connect(ruta) as con:
        pedidos = {
            n: (f, e, r)
            for n, f, e, r in con.execute("SELECT numero, fecha, fecha_entrega_estimada, fecha_entrega FROM pedidos")
        }
        reembolsos = con.execute("SELECT pedido_numero, fecha FROM reembolsos ORDER BY id").fetchall()
        tickets = con.execute("SELECT pedido_numero, fecha FROM tickets ORDER BY id").fetchall()
    assert pedidos == PEDIDOS_ANTES
    assert reembolsos == REEMBOLSOS_ANTES
    assert tickets == TICKETS_ANTES


@pytest.mark.parametrize("dias", [100, -30, 400], ids=lambda d: f"{d:+d}_dias")
def test_todas_las_fechas_se_desplazan_lo_mismo_y_nada_mas_cambia(tmp_path, dias):
    delta = timedelta(days=dias)
    _sembrar(tmp_path / "ref.db", FECHA_REFERENCIA)
    _sembrar(tmp_path / "otra.db", FECHA_REFERENCIA + delta)
    referencia, otra = _volcado(tmp_path / "ref.db"), _volcado(tmp_path / "otra.db")

    desplazadas = 0
    for tabla in TABLAS:
        assert len(otra[tabla]) == len(referencia[tabla]), tabla
        for fila_ref, fila_otra in zip(referencia[tabla], otra[tabla]):
            for valor_ref, valor_otro in zip(fila_ref, fila_otra):
                fecha = _como_fecha(valor_ref)
                if fecha is None:
                    assert valor_otro == valor_ref, (tabla, fila_ref)  # Lo que no es fecha no cambia
                else:
                    # Ninguna fecha queda sin desplazar, y todas se mueven exactamente `dias`.
                    assert _como_fecha(valor_otro) == fecha + delta, (tabla, fila_ref, valor_otro)
                    desplazadas += 1
    # Si aparece una fecha nueva en el seed, este número obliga a revisar que también se desplace.
    assert desplazadas == TOTAL_FECHAS


def test_sin_hoy_usa_la_fecha_real(tmp_path):
    ruta = tmp_path / "real.db"
    with contextlib.redirect_stdout(io.StringIO()):
        sembrar(ruta)
    with sqlite3.connect(ruta) as con:
        (entrega,) = con.execute("SELECT fecha_entrega FROM pedidos WHERE numero = 'PED-0009'").fetchone()
    assert date.fromisoformat(entrega) == date.today() - timedelta(days=7)


@pytest.mark.parametrize("otro_hoy", [date(2027, 3, 26), date(2028, 1, 10)], ids=str)
def test_con_otra_fecha_se_conservan_las_relaciones(bd, monkeypatch, otro_hoy):
    _sembrar(bd, otro_hoy)  # La base del fixture, resembrada con otro "hoy"
    monkeypatch.setattr(herramientas, "_hoy", lambda: otro_hoy)

    def detalle(numero):
        return ejecutar_ok("obtener_detalle_pedido", {"numero": numero}, sesion_de(numero))

    # PED-0005 llegó un día tarde.
    ped5 = detalle("PED-0005")
    estimada = date.fromisoformat(ped5["fecha_entrega_estimada"])
    assert date.fromisoformat(ped5["fecha_entrega"]) == estimada + timedelta(days=1)

    # PED-0010: fuera de plazo.
    ped10 = detalle("PED-0010")
    assert Decimal(ped10["disponible_para_reembolso"]) == 0
    assert ped10["motivo_no_disponible"].startswith("fuera de plazo")

    # PED-0009: dentro del plazo, entregado hace 7 días.
    ped9 = detalle("PED-0009")
    assert Decimal(ped9["disponible_para_reembolso"]) > 0
    assert date.fromisoformat(ped9["fecha_entrega"]) == otro_hoy - timedelta(days=7)

    # PED-0008: le quedan 3 días de plazo.
    assert date.fromisoformat(detalle("PED-0008")["reembolsable_hasta"]) == otro_hoy + timedelta(days=3)
