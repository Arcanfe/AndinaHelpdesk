"""Reglas de reembolso, probadas por herramientas.ejecutar() (la misma entrada que usan el chat y el MCP).

Cada prueba empieza con la base recién sembrada (ver conftest.py). Datos sembrados que se usan:
- PED-0001: entregado, total 410.000, sin reembolsos.
- PED-0002: enviado.
- PED-0005: entregado, total 1.500.000, sin reembolsos (el total no interfiere con el límite).
- PED-0008: entregado, total 900.000, con 500.000 ya reembolsados.
"""

import pytest

from asistente.herramientas import LIMITE_REEMBOLSO_SIN_SUPERVISOR
from conftest import ejecutar_error, ejecutar_ok

LIMITE = int(LIMITE_REEMBOLSO_SIN_SUPERVISOR)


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
