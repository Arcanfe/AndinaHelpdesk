"""Política ≡ código: el texto que lee el modelo debe decir lo mismo que el código que decide.

El código manda (`_validar_reglas_reembolso`); el .md solo lo describe. Estas pruebas avisan si se separan.
"""

import re
from decimal import Decimal
from pathlib import Path

import pytest

from asistente.herramientas import (
    ESTADOS_CANCELABLES,
    LIMITE_REEMBOLSO_SIN_SUPERVISOR,
    PLAZO_REEMBOLSO_DIAS,
)
from pedidos import EstadoPedido
from mcp_server.servidor import CARPETA_RECURSOS, RECURSOS

POLITICA = Path(CARPETA_RECURSOS) / "politica_reembolsos.md"
FAQS = Path(CARPETA_RECURSOS) / "faqs.md"


def plazos_en_texto(texto: str) -> set[int]:
    """Plazos escritos como '30 días'."""
    return {int(n) for n in re.findall(r"\b(\d+)\s+días\b", texto)}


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


def test_el_plazo_de_la_politica_es_el_del_codigo():
    plazos = plazos_en_texto(POLITICA.read_text(encoding="utf-8"))
    assert PLAZO_REEMBOLSO_DIAS in plazos, (
        f"politica_reembolsos.md menciona los plazos {sorted(plazos)} días, pero el código usa {PLAZO_REEMBOLSO_DIAS}."
    )


@pytest.mark.parametrize("documento", [POLITICA, FAQS], ids=lambda p: p.name)
def test_los_documentos_no_mencionan_otros_plazos(documento):
    # Otro "N días" sería una regla que el código no aplica o un plazo desactualizado.
    plazos = plazos_en_texto(documento.read_text(encoding="utf-8"))
    assert plazos <= {PLAZO_REEMBOLSO_DIAS}, f"{documento.name} menciona {sorted(plazos)} días."


@pytest.mark.parametrize("uri", list(RECURSOS))
def test_la_descripcion_del_resource_no_tiene_digitos(uri):
    # La descripción dice de qué trata el documento; las cifras viven solo en el código y en el .md.
    descripcion = RECURSOS[uri].descripcion
    assert not any(c.isdigit() for c in descripcion), f"La descripción de {uri} tiene dígitos: {descripcion!r}"


def _seccion_porque() -> str:
    """Texto de la sección '## Por qué existen estas reglas' (etapa 4.1), hasta la siguiente sección."""
    texto = POLITICA.read_text(encoding="utf-8")
    coincidencia = re.search(r"^## Por qué existen estas reglas\n(.*?)(?=^## |\Z)", texto, re.MULTILINE | re.DOTALL)
    assert coincidencia, "politica_reembolsos.md no tiene la sección '## Por qué existen estas reglas'."
    return coincidencia.group(1).lower()


@pytest.mark.parametrize(
    ("regla", "palabras"),
    [
        ("plazo", (f"{PLAZO_REEMBOLSO_DIAS} días",)),
        ("no retornables: uso personal o higiene", ("uso personal", "higiene")),
        ("no retornables: personalizados", ("personalizados",)),
        ("límite con supervisor", ("supervisor",)),
        ("cancelaciones: solo antes del envío", ("cancelaciones", "envío")),
        ("cancelaciones: reembolso del total sin plazo ni retornables", ("total", "nunca llegó")),
        ("cancelaciones: el límite también aplica", ("al cancelar", "supervisor")),
        ("cancelados que ya pagaste: el dinero es tuyo", ("cancelado que ya pagaste", "nunca te llegó")),
        ("cancelados sin pago: no hubo pago", ("antes de pagarse", "nunca hubo pago", "pago registrado")),
    ],
    ids=lambda v: v if isinstance(v, str) else None,
)
def test_la_politica_explica_el_porque_de_cada_regla(regla, palabras):
    # Lo lee el agente cuando el cliente pregunta por qué (4.1): sin cifras nuevas, que las pruebas de arriba vigilan.
    seccion = _seccion_porque()
    assert all(p in seccion for p in palabras), f"La sección del porqué no explica: {regla}."


# --- Cancelaciones (4.3a, bitácora #58) ---


def _seccion_cancelaciones() -> str:
    texto = POLITICA.read_text(encoding="utf-8")
    coincidencia = re.search(r"^## Cancelaciones\n(.*?)(?=^## |\Z)", texto, re.MULTILINE | re.DOTALL)
    assert coincidencia, "politica_reembolsos.md no tiene la sección '## Cancelaciones'."
    return coincidencia.group(1)


def test_la_politica_nombra_exactamente_los_estados_cancelables():
    seccion = _seccion_cancelaciones()
    nombrados = {e for e in EstadoPedido if f"`{e.value}`" in seccion}
    # Los cancelables aparecen en la regla 1 con su nombre en código; los demás estados, sin comillas invertidas.
    assert nombrados == set(ESTADOS_CANCELABLES)


def test_la_politica_dice_que_el_limite_aplica_a_las_cancelaciones():
    seccion = _seccion_cancelaciones()
    assert LIMITE_REEMBOLSO_SIN_SUPERVISOR in montos_en_texto(seccion)
    assert "supervisor" in seccion


def test_la_politica_dice_que_al_cancelar_no_aplican_plazo_ni_retornables():
    seccion = _seccion_cancelaciones().lower()
    assert f"{PLAZO_REEMBOLSO_DIAS} días" in seccion
    assert "no retornables" in seccion
    assert "total" in seccion



# --- Pedidos cancelados que ya pagaste (4.3b, bitácora #59) ---


def _seccion_cancelados_pagados() -> str:
    texto = POLITICA.read_text(encoding="utf-8")
    coincidencia = re.search(
        r"^## Pedidos cancelados que ya pagaste\n(.*?)(?=^## |\Z)", texto, re.MULTILINE | re.DOTALL
    )
    assert coincidencia, "politica_reembolsos.md no tiene la sección '## Pedidos cancelados que ya pagaste'."
    return coincidencia.group(1)


def test_la_politica_dice_que_decide_el_pago_registrado_no_el_metodo():
    # Desde la #60 lo decide pedidos.pagado: la política no puede prometer nada según el medio de pago.
    texto = _seccion_cancelados_pagados().lower()
    assert "registró como pagado" in texto
    assert "no el medio de pago" in texto
    assert "antes de pagarse" in texto


def test_la_politica_de_cancelados_pagados_coincide_con_el_codigo():
    seccion = _seccion_cancelados_pagados()
    assert LIMITE_REEMBOLSO_SIN_SUPERVISOR in montos_en_texto(seccion)  # El límite sí aplica
    texto = seccion.lower()
    assert f"{PLAZO_REEMBOLSO_DIAS} días" in texto and "no retornables" in texto  # ...que NO se aplican
    assert "hasta el total" in texto


def test_la_regla_1_admite_cancelados_pagados():
    texto = POLITICA.read_text(encoding="utf-8")
    assert "**Solo pedidos entregados, o cancelados que ya pagaste.**" in texto
