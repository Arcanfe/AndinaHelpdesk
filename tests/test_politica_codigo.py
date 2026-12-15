"""Política ≡ código: el texto que lee el modelo debe decir lo mismo que el código que decide.

El código manda (`_validar_reglas_reembolso`); el .md solo lo describe. Estas pruebas avisan si se separan.
"""

import re
from decimal import Decimal
from pathlib import Path

import pytest

from asistente.herramientas import LIMITE_REEMBOLSO_SIN_SUPERVISOR
from mcp_server.servidor import CARPETA_RECURSOS, RECURSOS

POLITICA = Path(CARPETA_RECURSOS) / "politica_reembolsos.md"


def montos_en_texto(texto: str) -> set[Decimal]:
    """Montos escritos con puntos de miles, como '800.000'."""
    return {Decimal(m.replace(".", "")) for m in re.findall(r"\b\d{1,3}(?:\.\d{3})+\b", texto)}


def test_el_limite_de_la_politica_es_el_del_codigo():
    montos = montos_en_texto(POLITICA.read_text(encoding="utf-8"))
    assert LIMITE_REEMBOLSO_SIN_SUPERVISOR in montos, (
        f"politica_reembolsos.md menciona {sorted(montos)}, pero el código usa {LIMITE_REEMBOLSO_SIN_SUPERVISOR}."
    )


def test_la_politica_no_menciona_otros_montos():
    # Si aparece otra cifra, o es una regla que el código no aplica o es un límite desactualizado.
    montos = montos_en_texto(POLITICA.read_text(encoding="utf-8"))
    assert montos == {LIMITE_REEMBOLSO_SIN_SUPERVISOR}


@pytest.mark.parametrize("uri", list(RECURSOS))
def test_la_descripcion_del_resource_no_tiene_digitos(uri):
    # La descripción dice de qué trata el documento; las cifras viven solo en el código y en el .md.
    descripcion = RECURSOS[uri].descripcion
    assert not any(c.isdigit() for c in descripcion), f"La descripción de {uri} tiene dígitos: {descripcion!r}"
