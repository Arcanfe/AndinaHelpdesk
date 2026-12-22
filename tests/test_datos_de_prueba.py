"""docs/datos-de-prueba.md coincide con el seed: cada fila de la tabla verifica la identidad que dice."""

import re
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from asistente.herramientas import PLAZO_REEMBOLSO_DIAS
from asistente.sesion import Sesion
from conftest import ejecutar_ok
from scripts.entorno_pruebas import HOY_PRUEBAS

DOCUMENTO = Path(__file__).resolve().parent.parent / "docs" / "datos-de-prueba.md"

# | Nombre | id | email | pedido | todos los pedidos |
FILA = re.compile(r"^\| ([^|]+?) \| (\d+) \| (\S+@\S+) \| (PED-\d{4}) \| (.+?) \|$", re.MULTILINE)


def filas() -> list[tuple[str, int, str, str, set[str]]]:
    texto = DOCUMENTO.read_text(encoding="utf-8")
    return [
        (nombre, int(id_), email, pedido, set(re.findall(r"PED-\d{4}", todos)))
        for nombre, id_, email, pedido, todos in FILA.findall(texto)
    ]


def test_el_documento_tiene_las_filas_de_clientes():
    # Si el formato de la tabla cambia, la prueba siguiente no revisaría nada.
    assert len(filas()) == 7  # Sofía (cliente 8) desde la 4.3a


@pytest.mark.parametrize(("nombre", "cliente_id", "email", "pedido", "todos"), filas(), ids=lambda v: str(v))
def test_cada_fila_verifica_y_lista_sus_pedidos(nombre, cliente_id, email, pedido, todos):
    sesion = Sesion()
    resultado = ejecutar_ok("verificar_identidad", {"email": email, "numero_pedido": pedido}, sesion)
    assert resultado["nombre"] == nombre
    assert sesion.cliente_id == cliente_id
    assert {p["numero"] for p in ejecutar_ok("buscar_pedidos", {}, sesion)["pedidos"]} == todos


# --- Fechas relativas (etapa 4.0) ---
# | PED-0001 | estado | pedido hecho | estimada | real | último día para reembolsar | nota |
FILA_FECHAS = re.compile(
    r"^\| (PED-\d{4}) \| (\w+) \| ([^|]+?) \| ([^|]+?) \| ([^|]+?) \| ([^|]+?) \|[^|\n]*\|$", re.MULTILINE
)
DIAS = re.compile(r"^(?:(?P<pasado>(?:vencido )?hace)|(?P<futuro>quedan|dentro de)) (?P<n>\d+) días?$")


def _dias_relativos(celda: str) -> int | None:
    """'hace 7 días' → -7; 'quedan 3 días' o 'dentro de 3 días' → 3; 'vencido hace 17 días' → -17; '—' → None."""
    if celda == "—":
        return None
    coincidencia = DIAS.match(celda)
    assert coincidencia, f"Celda con formato desconocido: {celda!r}"
    n = int(coincidencia["n"])
    return -n if coincidencia["pasado"] else n


def filas_fechas() -> list[tuple[str, ...]]:
    return FILA_FECHAS.findall(DOCUMENTO.read_text(encoding="utf-8"))


def test_el_documento_tiene_las_fechas_de_todos_los_pedidos(bd):
    with sqlite3.connect(bd) as con:
        numeros = {n for (n,) in con.execute("SELECT numero FROM pedidos")}
    assert {fila[0] for fila in filas_fechas()} == numeros


@pytest.mark.parametrize("fila", filas_fechas(), ids=lambda f: f[0])
def test_las_fechas_relativas_coinciden_con_el_seed(bd, fila):
    numero, estado, hecho, estimada, real, ultimo_dia = fila
    with sqlite3.connect(bd) as con:
        fila_bd = con.execute(
            "SELECT estado, fecha, fecha_entrega_estimada, fecha_entrega FROM pedidos WHERE numero = ?", (numero,)
        ).fetchone()
    estado_bd, *fechas_bd = fila_bd

    def dias_desde_hoy(texto: str | None) -> int | None:
        return None if texto is None else (date.fromisoformat(texto) - HOY_PRUEBAS).days

    hecho_bd, estimada_bd, real_bd = (dias_desde_hoy(f) for f in fechas_bd)
    ultimo_bd = None if real_bd is None else real_bd + PLAZO_REEMBOLSO_DIAS
    assert estado == estado_bd
    en_documento = [_dias_relativos(c) for c in (hecho, estimada, real, ultimo_dia)]
    assert en_documento == [hecho_bd, estimada_bd, real_bd, ultimo_bd]
