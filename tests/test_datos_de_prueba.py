"""docs/datos-de-prueba.md coincide con el seed: cada fila de la tabla verifica la identidad que dice."""

import re
from pathlib import Path

import pytest

from asistente.sesion import Sesion
from conftest import ejecutar_ok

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
    assert len(filas()) == 6


@pytest.mark.parametrize(("nombre", "cliente_id", "email", "pedido", "todos"), filas(), ids=lambda v: str(v))
def test_cada_fila_verifica_y_lista_sus_pedidos(nombre, cliente_id, email, pedido, todos):
    sesion = Sesion()
    resultado = ejecutar_ok("verificar_identidad", {"email": email, "numero_pedido": pedido}, sesion)
    assert resultado["nombre"] == nombre
    assert sesion.cliente_id == cliente_id
    assert {p["numero"] for p in ejecutar_ok("buscar_pedidos", {}, sesion)["pedidos"]} == todos
