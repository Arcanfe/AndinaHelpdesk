"""Documentos de prueba de la extracción (etapa 4.4, bitácora #61). Sin API.

El generador decide primero los datos y después los escribe: estas pruebas revisan que la respuesta correcta de cada
documento sea exacta por construcción, que la mezcla de formatos y casos difíciles sea la planeada y que nada sea real.
"""

import collections
import json
import re
from pathlib import Path

import pytest

from extraccion import generar_documentos as gen
from scripts.seed import PEDIDOS_DIFICILES, PEDIDOS_EN_MEMORIA

PEDIDOS_SEED = {p.numero: p for p in PEDIDOS_EN_MEMORIA + PEDIDOS_DIFICILES}

# Lo que delataría en el texto un campo que debía faltar (en minúsculas): ni la etiqueta ni el dato.
DELATORES = {
    "nit_proveedor": ("nit", "000."),
    "fecha_vencimiento": ("venc", "vence", "límite de pago"),
    "email": ("@", "correo"),
    "numero_pedido": ("ped-", "pedido:"),
}


@pytest.fixture(scope="module")
def generados(tmp_path_factory) -> Path:
    destino = tmp_path_factory.mktemp("docs")
    gen.generar(destino)
    return destino


@pytest.fixture(scope="module")
def respuestas(generados) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(generados.glob("*-*.json"))]


def _texto(generados: Path, id_: str) -> str:
    return (generados / f"{id_}.txt").read_text(encoding="utf-8")


def _archivos(carpeta: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(carpeta.iterdir()) if p.is_file()}


# --- Determinista ---


def test_dos_corridas_dan_los_mismos_bytes(generados, tmp_path):
    otra = tmp_path / "otra"  # Subcarpeta: tmp_path ya tiene la base temporal de conftest.py
    gen.generar(otra)
    assert _archivos(otra) == _archivos(generados)


def test_lo_que_esta_en_git_es_lo_que_genera_el_script(generados):
    # Si alguien edita un documento a mano, o cambia el script sin regenerar, esto falla.
    # Cambios a propósito: #64, la frase de llego_tarde "llegó tarde y ya no lo necesitaba a tiempo" (ambigua con
    # ya_no_lo_quiere) pasó a "llegó 10 días después de lo prometido". Cambiaron solo los textos de D-004, D-008,
    # D-012, D-013, D-017 y D-025; ninguna respuesta correcta.
    assert _archivos(gen.DESTINO) == _archivos(generados), "Corre: python -m extraccion.generar_documentos"


def test_generar_solo_borra_sus_propios_archivos(tmp_path):
    ajeno = tmp_path / "notas.md"
    ajeno.write_text("no tocar", encoding="utf-8")
    gen.generar(tmp_path)
    assert ajeno.read_text(encoding="utf-8") == "no tocar"


# --- Cada documento tiene su respuesta ---


def test_cada_documento_tiene_su_respuesta(generados):
    textos = {p.stem for p in generados.glob("*-*.txt")}
    respuestas = {p.stem for p in generados.glob("*-*.json")}
    assert textos == respuestas
    assert len(textos) == 50


def test_el_indice_coincide_con_las_respuestas(generados, respuestas):
    indice = json.loads((generados / gen.ARCHIVO_INDICE).read_text(encoding="utf-8"))
    assert len(indice) == 50
    por_id = {r["id"]: r for r in respuestas}
    assert set(por_id) == {e["id"] for e in indice}
    for entrada in indice:
        assert {k: por_id[entrada["id"]][k] for k in entrada} == entrada


# --- La mezcla es la esperada ---


def test_25_facturas_y_25_devoluciones_5_por_formato(respuestas):
    assert collections.Counter(r["tipo"] for r in respuestas) == {"factura": 25, "devolucion": 25}
    grupos = collections.Counter((r["tipo"], r["formato"]) for r in respuestas)
    assert set(f for _, f in grupos) == set(gen.FORMATOS) and len(gen.FORMATOS) >= 5
    assert set(grupos.values()) == {5}


def test_10_casos_dificiles_2_por_formato(respuestas):
    dificiles = [r for r in respuestas if r["caso_dificil"]]
    assert collections.Counter(r["caso_dificil"] for r in dificiles) == {
        gen.CAMPO_FALTANTE: 4, gen.TOTAL_NO_COINCIDE: 3, gen.OTRO: 3
    }
    assert set(collections.Counter(r["formato"] for r in dificiles).values()) == {2}
    faltantes = collections.Counter(r["tipo"] for r in dificiles if r["caso_dificil"] == gen.CAMPO_FALTANTE)
    assert faltantes == {"factura": 2, "devolucion": 2}
    assert all(r["tipo"] == "factura" for r in dificiles if r["caso_dificil"] == gen.TOTAL_NO_COINCIDE)


def test_varios_formatos_de_fecha_y_de_monto(respuestas):
    assert len({r["formato_fecha"] for r in respuestas}) >= 4
    assert len({r["formato_monto"] for r in respuestas}) >= 4
    # El caso difícil no siempre cae en el mismo formato de fecha.
    assert len({r["formato_fecha"] for r in respuestas if r["caso_dificil"]}) >= 4


# --- Exactas por construcción ---


def _facturas(respuestas, caso=...):
    return [r for r in respuestas if r["tipo"] == "factura" and (caso is ... or r["caso_dificil"] == caso)]


def test_las_lineas_de_cada_factura_cuadran(respuestas):
    for r in _facturas(respuestas):
        e = r["esperado"]
        assert all(l["subtotal"] == l["cantidad"] * l["precio_unitario"] for l in e["lineas"]), r["id"]
        assert e["subtotal"] == sum(l["subtotal"] for l in e["lineas"]), r["id"]


def test_el_total_cuadra_salvo_en_total_no_coincide(respuestas):
    for r in _facturas(respuestas):
        e = r["esperado"]
        cuadra = e["subtotal"] + e["iva"] == e["total"]
        assert cuadra == (r["caso_dificil"] != gen.TOTAL_NO_COINCIDE), r["id"]


def test_los_campos_faltantes_van_en_null_y_no_estan_en_el_texto(generados, respuestas):
    for r in respuestas:
        if r["caso_dificil"] != gen.CAMPO_FALTANTE:
            assert r["campos_faltantes"] == []
            # Ningún null sin marcar (el detalle de "otro" es null por diseño cuando no aplica).
            assert all(v is not None for k, v in r["esperado"].items() if not k.endswith("_detalle")), r["id"]
            continue
        assert len(r["campos_faltantes"]) == 1
        texto = _texto(generados, r["id"]).lower()
        for campo in r["campos_faltantes"]:
            assert r["esperado"][campo] is None
            for delator in DELATORES[campo]:
                # Al inicio de palabra: "nit" no debe chocar con "VR UNIT".
                assert not re.search(rf"(?<!\w){re.escape(delator)}", texto), f"{r['id']}: '{delator}' delata {campo}"


def test_otro_lleva_el_detalle_tal_como_esta_en_el_texto(generados, respuestas):
    for r in respuestas:
        e = r["esperado"]
        campo, lista = ("categoria", gen.CATEGORIAS_FACTURA) if r["tipo"] == "factura" else (
            "motivo", gen.MOTIVOS_DEVOLUCION)
        assert e[campo] in lista
        detalle = e[f"{campo}_detalle"]
        if r["caso_dificil"] == gen.OTRO:
            assert e[campo] == "otro" and detalle
            assert detalle in _texto(generados, r["id"]), r["id"]
        else:
            assert e[campo] != "otro" and detalle is None, r["id"]


def test_los_numeros_de_factura_y_de_pedido_estan_en_el_texto(generados, respuestas):
    for r in respuestas:
        e = r["esperado"]
        for campo in ("numero_factura", "numero_pedido", "nit_proveedor"):
            if e.get(campo):
                assert e[campo] in _texto(generados, r["id"]), f"{r['id']}: falta {campo}"


def test_las_fechas_de_la_respuesta_estan_en_iso(respuestas):
    for r in respuestas:
        for campo in ("fecha_emision", "fecha_vencimiento", "fecha_solicitud"):
            valor = r["esperado"].get(campo)
            if valor is not None:
                assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", valor), r["id"]


def test_la_fecha_esta_escrita_en_el_formato_del_indice(generados, respuestas):
    from datetime import date

    for r in respuestas:
        if r["formato"] == "ocr":
            continue  # El ruido puede tocar el nombre del mes
        campo = "fecha_emision" if r["tipo"] == "factura" else "fecha_solicitud"
        esperado = gen.texto_fecha(date.fromisoformat(r["esperado"][campo]), r["formato_fecha"])
        assert esperado in _texto(generados, r["id"]), r["id"]


# --- Nada real ---


def test_nit_y_correos_inventados(generados, respuestas):
    for r in respuestas:
        if r["tipo"] == "factura" and r["esperado"]["nit_proveedor"]:
            assert r["esperado"]["nit_proveedor"].startswith("000.")
        texto = _texto(generados, r["id"])
        assert re.findall(r"\b\d{3}\.\d{3}\.\d{3}-\d\b", texto) in ([], [r["esperado"].get("nit_proveedor")])
        assert all(c.endswith("@example.com") for c in re.findall(r"[\w.]+@[\w.]+", texto)), r["id"]


def test_las_devoluciones_usan_pedidos_del_seed(respuestas):
    for r in (r for r in respuestas if r["tipo"] == "devolucion"):
        e = r["esperado"]
        pedido = next(
            p for p in PEDIDOS_SEED.values()
            if p.cliente.nombre == e["cliente_nombre"] and (e["numero_pedido"] in (None, p.numero))
            and (e["email"] in (None, p.cliente.email))
            and {x["producto"] for x in e["productos"]} <= {i.producto for i in p.items}
        )
        cantidades = {i.producto: i.cantidad for i in pedido.items}
        precios = {i.producto: int(i.precio_unitario) for i in pedido.items}
        assert all(1 <= x["cantidad"] <= cantidades[x["producto"]] for x in e["productos"]), r["id"]
        assert e["monto_solicitado"] == sum(precios[x["producto"]] * x["cantidad"] for x in e["productos"])


def test_el_generador_no_usa_la_api():
    fuente = Path(gen.__file__).read_text(encoding="utf-8")
    assert "anthropic" not in fuente and "claude_agent_sdk" not in fuente


# --- Motivos sin ambigüedad (#64) ---

# Lo que identifica cada motivo en una frase (en minúsculas). Una frase con señales de dos motivos tiene una respuesta
# correcta discutible: el modelo la acierta unas veces y otras no, y eso mide ruido, no extracción.
SENALES_MOTIVO = {
    "defectuoso": ("defectuoso", "no enciende", "falla"),
    "llego_danado": ("dañado", "golpeado", "rota"),
    "no_es_lo_pedido": ("distinto", "no es el producto"),
    "llego_tarde": ("tarde", "después de"),
    "ya_no_lo_quiere": ("arrepentí", "ya no lo necesit", "ya no lo quiero"),
}


def test_las_senales_cubren_todos_los_motivos_de_la_lista():
    assert set(SENALES_MOTIVO) == set(gen.MOTIVOS_DEVOLUCION) - {"otro"} == set(gen.FRASES_MOTIVO)


@pytest.mark.parametrize("motivo,frase", [(m, f) for m, fs in gen.FRASES_MOTIVO.items() for f in fs])
def test_cada_frase_de_motivo_se_lee_como_un_solo_motivo(motivo, frase):
    texto = frase.lower()
    assert any(s in texto for s in SENALES_MOTIVO[motivo]), f"Sin señal de {motivo}"
    otros = [m for m, senales in SENALES_MOTIVO.items() if m != motivo and any(s in texto for s in senales)]
    assert not otros, f"También suena a {otros}"


@pytest.mark.parametrize("detalle", gen.DETALLES_OTRO)
def test_los_detalles_de_otro_no_suenan_a_un_motivo_de_la_lista(detalle):
    texto = detalle.lower()
    assert not [m for m, senales in SENALES_MOTIVO.items() if any(s in texto for s in senales)]
