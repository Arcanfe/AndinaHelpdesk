"""Reglas de reembolso, probadas por herramientas.ejecutar() (la misma entrada que usan el chat y el MCP).

Cada prueba empieza con la base recién sembrada y con "hoy" = HOY_PRUEBAS (2026-12-16, ver conftest.py).
Datos sembrados que se usan:
- PED-0001: entregado el 2026-12-01, total 410.000, sin reembolsos.
- PED-0002: enviado.
- PED-0005: entregado, total 1.500.000, sin reembolsos (el total no interfiere con el límite).
- PED-0007: entregado, total 800.000 (justo el límite), sin reembolsos.
- PED-0008: entregado, total 900.000, con 500.000 ya reembolsados.
- PED-0009: entregado, total 300.000; solo el cargador (90.000) es retornable.
- PED-0010: entregado el 2026-10-30: 47 días antes de HOY_PRUEBAS, fuera de plazo.
"""

from datetime import date, timedelta

import pytest

from asistente import herramientas
from asistente.herramientas import LIMITE_REEMBOLSO_SIN_SUPERVISOR, PLAZO_REEMBOLSO_DIAS
from conftest import ejecutar_error as _ejecutar_error
from conftest import ejecutar_ok as _ejecutar_ok
from conftest import sesion_de

LIMITE = int(LIMITE_REEMBOLSO_SIN_SUPERVISOR)
ENTREGA_PED_0001 = date(2026, 12, 1)


def ejecutar_ok(nombre: str, datos: dict) -> dict:
    """Como el dueño del pedido: estas pruebas son de reglas, no de identidad (ver test_identidad.py)."""
    return _ejecutar_ok(nombre, datos, sesion_de(datos["numero"]))


def ejecutar_error(nombre: str, datos: dict) -> dict:
    return _ejecutar_error(nombre, datos, sesion_de(datos["numero"]))


def reembolso(numero: str, monto: int, motivo: str = "Prueba automática") -> dict:
    return {"numero": numero, "monto": monto, "motivo": motivo}


def test_pedido_no_entregado_se_bloquea(filas_reembolsos):
    antes = filas_reembolsos()
    error = ejecutar_error("procesar_reembolso", reembolso("PED-0002", 1000))
    assert error["tipo"] == "regla_negocio"
    assert "entregado" in error["mensaje"]
    assert filas_reembolsos() == antes


def test_limite_justo_en_el_borde_se_permite(filas_reembolsos):
    antes = filas_reembolsos()
    resultado = ejecutar_ok("procesar_reembolso", reembolso("PED-0005", LIMITE))
    assert resultado["ok"] is True
    assert resultado["monto"] == str(LIMITE)
    assert filas_reembolsos() == antes + 1


def test_limite_pasado_por_uno_se_bloquea(filas_reembolsos):
    antes = filas_reembolsos()
    error = ejecutar_error("procesar_reembolso", reembolso("PED-0005", LIMITE + 1))
    assert error["tipo"] == "regla_negocio"
    assert "supervisor" in error["mensaje"]
    assert filas_reembolsos() == antes


def test_ped_0008_acepta_300000_y_bloquea_1_adicional(filas_reembolsos):
    antes = filas_reembolsos()
    # Ya tiene 500.000 reembolsados: +300.000 deja el acumulado justo en el límite.
    assert ejecutar_ok("procesar_reembolso", reembolso("PED-0008", 300_000))["ok"] is True
    assert filas_reembolsos() == antes + 1

    error = ejecutar_error("procesar_reembolso", reembolso("PED-0008", 1))
    assert error["tipo"] == "regla_negocio"
    assert "supervisor" in error["mensaje"]
    assert filas_reembolsos() == antes + 1


def test_no_se_puede_reembolsar_mas_que_el_total(filas_reembolsos):
    antes = filas_reembolsos()
    error = ejecutar_error("procesar_reembolso", reembolso("PED-0001", 410_001))
    assert error["tipo"] == "regla_negocio"
    assert "supera" in error["mensaje"]
    assert filas_reembolsos() == antes


@pytest.mark.parametrize("motivo", ["", "   "])
def test_motivo_obligatorio(motivo, filas_reembolsos):
    antes = filas_reembolsos()
    error = ejecutar_error("procesar_reembolso", reembolso("PED-0001", 1000, motivo))
    assert error["tipo"] == "validacion"
    assert error["mensaje"] == "Se requiere un motivo para el reembolso."
    assert filas_reembolsos() == antes


def detalle(numero: str) -> dict:
    return ejecutar_ok("obtener_detalle_pedido", {"numero": numero})


# --- Plazo desde la entrega ---

def test_plazo_dia_30_se_permite(monkeypatch, filas_reembolsos):
    monkeypatch.setattr(herramientas, "_hoy", lambda: ENTREGA_PED_0001 + timedelta(days=PLAZO_REEMBOLSO_DIAS))
    antes = filas_reembolsos()
    assert ejecutar_ok("procesar_reembolso", reembolso("PED-0001", 1000))["ok"] is True
    assert filas_reembolsos() == antes + 1


def test_plazo_dia_31_se_bloquea(monkeypatch, filas_reembolsos):
    monkeypatch.setattr(herramientas, "_hoy", lambda: ENTREGA_PED_0001 + timedelta(days=PLAZO_REEMBOLSO_DIAS + 1))
    antes = filas_reembolsos()
    error = ejecutar_error("procesar_reembolso", reembolso("PED-0001", 1000))
    assert error["tipo"] == "regla_negocio"
    assert f"{PLAZO_REEMBOLSO_DIAS} días" in error["mensaje"]
    assert "hace 31 días" in error["mensaje"]
    assert "Disponible para reembolso: 0 COP" in error["mensaje"]
    assert filas_reembolsos() == antes


def test_ped_0010_fuera_de_plazo_se_bloquea(filas_reembolsos):
    antes = filas_reembolsos()
    error = ejecutar_error("procesar_reembolso", reembolso("PED-0010", 1000))
    assert error["tipo"] == "regla_negocio"
    assert "2026-10-30" in error["mensaje"]
    assert "hace 47 días" in error["mensaje"]
    assert filas_reembolsos() == antes


# --- Productos no retornables ---

def test_ped_0009_permite_hasta_el_valor_retornable(filas_reembolsos):
    antes = filas_reembolsos()
    assert ejecutar_ok("procesar_reembolso", reembolso("PED-0009", 90_000))["ok"] is True
    assert filas_reembolsos() == antes + 1

    # Ya se reembolsó todo lo retornable: 1 peso más se bloquea.
    error = ejecutar_error("procesar_reembolso", reembolso("PED-0009", 1))
    assert error["tipo"] == "regla_negocio"
    assert "disponible 0 COP" in error["mensaje"]
    assert filas_reembolsos() == antes + 1


def test_ped_0009_bloquea_mas_que_el_valor_retornable(filas_reembolsos):
    antes = filas_reembolsos()
    # 90.001 no supera el total (300.000) ni el límite, pero sí el valor de lo retornable.
    error = ejecutar_error("procesar_reembolso", reembolso("PED-0009", 90_001))
    assert error["tipo"] == "regla_negocio"
    assert "retornables" in error["mensaje"]
    assert "Funda de celular personalizada" in error["mensaje"]
    assert "disponible 90000 COP" in error["mensaje"]
    assert filas_reembolsos() == antes


# --- Datos calculados en el detalle ---

def test_estado_reembolso_ninguno():
    assert detalle("PED-0001")["estado_reembolso"] == "ninguno"


def test_estado_reembolso_parcial():
    assert detalle("PED-0008")["estado_reembolso"] == "parcial"


def test_estado_reembolso_total():
    ejecutar_ok("procesar_reembolso", reembolso("PED-0007", 800_000))
    assert detalle("PED-0007")["estado_reembolso"] == "total"


def test_registrar_un_reembolso_no_cambia_el_estado_del_pedido():
    ejecutar_ok("procesar_reembolso", reembolso("PED-0007", 800_000))
    assert detalle("PED-0007")["estado"] == "entregado"


@pytest.mark.parametrize(
    ("numero", "esperado"),
    [
        ("PED-0001", "410000"),  # todo retornable, menor que el límite: el total
        ("PED-0005", "800000"),  # total 1.500.000: el límite
        ("PED-0008", "300000"),  # quedan 400.000, pero 800.000 - 500.000 = 300.000 sin supervisor
        ("PED-0009", "90000"),   # solo el cargador es retornable
        ("PED-0010", "0"),       # fuera de plazo
        ("PED-0002", "0"),       # no entregado
    ],
)
def test_disponible_sin_supervisor(numero, esperado):
    assert detalle(numero)["disponible_sin_supervisor"] == esperado


@pytest.mark.parametrize("numero", ["PED-0001", "PED-0005", "PED-0008", "PED-0009"])
def test_el_disponible_del_detalle_coincide_con_las_reglas(numero, filas_reembolsos):
    # El dato del detalle nunca debe prometer algo que las reglas rechacen, ni esconder algo que permitan.
    disponible = int(detalle(numero)["disponible_sin_supervisor"])
    antes = filas_reembolsos()

    error = ejecutar_error("procesar_reembolso", reembolso(numero, disponible + 1))
    assert error["tipo"] == "regla_negocio"
    assert filas_reembolsos() == antes

    assert ejecutar_ok("procesar_reembolso", reembolso(numero, disponible))["ok"] is True
    assert detalle(numero)["disponible_sin_supervisor"] == "0"
