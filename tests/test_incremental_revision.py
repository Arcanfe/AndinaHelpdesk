"""Revisión incremental (6.5, bitácora #100) sin API: huella, estado entre revisiones, filtro y las tres estrategias,
con un revisor falso y los diffs reales del conjunto incremental."""

import json
from pathlib import Path

import pytest

from revision import incremental as inc
from revision import revisar as rv
from revision.diff import lineas_agregadas, textos_agregados

RAIZ = Path(__file__).resolve().parent.parent
CARPETA = RAIZ / "revision/casos/incremental"
VERDAD = {c["id"]: c for c in json.loads((CARPETA / "casos.json").read_text(encoding="utf-8"))["casos"]}


def diff(cid: str, commit: str) -> str:
    return (CARPETA / f"{cid}-{commit}.diff").read_text(encoding="utf-8")


def error(eid: str) -> dict:
    return next(e for c in VERDAD.values() for e in c["errores"] if e["id"] == eid)


def h(archivo: str, linea: int, categoria: str = "error_logico", descripcion: str = "d") -> dict:
    return {"archivo": archivo, "linea": linea, "severidad": "media", "categoria": categoria,
            "descripcion": descripcion, "sugerencia": "s"}


def de_c1(eid: str) -> dict:
    """Un hallazgo de la revisión 1 justo en el error de c1."""
    e = error(eid)
    return h(e["archivo"], e["desde"], e["categoria"], f"hallazgo de {eid}")


@pytest.fixture(autouse=True)
def _entorno(monkeypatch, tmp_path):
    monkeypatch.setattr("config.ANTHROPIC_API_KEY", "sk-ant-prueba")
    monkeypatch.setattr(rv, "ejecutable", lambda: "claude")
    monkeypatch.setattr(rv, "CARPETA_TRABAJO", tmp_path / "trabajo")


# --- Huella ----------------------------------------------------------------------------------------------------------

def test_la_normalizacion_quita_espacios_y_el_comentario_final():
    assert inc.normalizar_linea("    if  x >  1:   # el límite\n") == "if x > 1:"
    assert inc.normalizar_linea('    texto = "a # b"  # comentario') == 'texto = "a # b"'
    assert inc.normalizar_linea("x = 'it\\'s # no'") == "x = 'it\\'s # no'"
    assert inc.normalizar_linea("    # solo un comentario") == ""


def test_la_huella_no_lleva_el_numero_de_linea_pero_si_archivo_categoria_y_texto():
    assert inc.HUELLA == ("archivo", "categoria", "texto")
    textos = {"a.py": {3: "  x = 1  # uno", 40: "x  =  1", 41: "x = 2"}, "b.py": {3: "x = 1"}}
    base = inc.huella(h("a.py", 3), textos)
    assert base == {"archivo": "a.py", "categoria": "error_logico", "texto": "x = 1"}
    assert inc.misma_huella(base, inc.huella(h("a.py", 40), textos))  # Otra línea, mismo texto: la misma
    assert not inc.misma_huella(base, inc.huella(h("a.py", 41), textos))  # Otro texto
    assert not inc.misma_huella(base, inc.huella(h("a.py", 3, "seguridad"), textos))  # Otra categoría
    assert not inc.misma_huella(base, inc.huella(h("b.py", 3), textos))  # Otro archivo
    sin_texto = inc.huella(h("a.py", 99), textos)
    assert sin_texto["texto"] is None and not inc.misma_huella(sin_texto, sin_texto)


@pytest.mark.parametrize("nombre", sorted(p.name for p in CARPETA.glob("*.diff")))
def test_textos_agregados_concuerda_con_lineas_agregadas(nombre):
    texto = (CARPETA / nombre).read_text(encoding="utf-8")
    assert {a: set(t) for a, t in textos_agregados(texto).items()} == lineas_agregadas(texto)


# --- Estado entre revisiones ----------------------------------------------------------------------------------------

def _despues(cid: str, *eids: str) -> list[dict]:
    estado = inc.estado_inicial([de_c1(e) for e in eids], diff(cid, "c1"))
    assert all(x["estado"] == inc.ABIERTO and x["revision"] == 1 for x in estado["hallazgos"])
    return inc.actualizar_estado(estado, diff(cid, "c2"), [])["hallazgos"]


def test_una_linea_que_se_movio_queda_abierta_en_su_linea_nueva():
    (x,) = _despues("I2", "I2-a")  # c2 solo agrega código arriba
    e = error("I2-a")
    assert x["estado"] == inc.ABIERTO and x["linea_actual"] == e["desde_c2"] != e["desde"]


def test_una_linea_corregida_queda_resuelta():
    assert [x["estado"] for x in _despues("I4", "I4-a", "I4-b")] == [inc.RESUELTO, inc.RESUELTO]
    assert _despues("I1", "I1-a")[0]["estado"] == inc.RESUELTO


def test_un_reformateo_queda_resuelto_aunque_el_error_siga():
    """El límite de la huella mínima (I5): la verdad dice que sigue, pero la línea cambió."""
    assert error("I5-a")["en_c2"] == "sigue"
    assert _despues("I5", "I5-a")[0]["estado"] == inc.RESUELTO


def test_los_nuevos_se_agregan_abiertos_con_su_revision():
    estado = inc.estado_inicial([de_c1("I3-a")], diff("I3", "c1"))
    nuevo = h("extraccion/lote.py", error("I3-b")["desde_c2"], "manejo_de_errores")
    despues = inc.actualizar_estado(estado, diff("I3", "c2"), [nuevo])
    assert despues["revision"] == 2
    assert [(x["revision"], x["estado"]) for x in despues["hallazgos"]] == [(1, inc.ABIERTO), (2, inc.ABIERTO)]
    assert despues["hallazgos"][1]["huella"]["texto"].startswith('return {"llamada": llamada_fallida(f"lote: {tipo}")')


# --- Filtro ----------------------------------------------------------------------------------------------------------

def test_el_filtro_descarta_el_viejo_y_deja_el_nuevo_que_esta_al_lado():
    """I3: el error nuevo está en la línea siguiente al viejo, con la misma categoría."""
    estado = inc.estado_inicial([de_c1("I3-a")], diff("I3", "c1"))
    viejo = h("extraccion/lote.py", error("I3-a")["desde_c2"], "manejo_de_errores", "otra vez")
    nuevo = h("extraccion/lote.py", error("I3-b")["desde_c2"], "manejo_de_errores", "nuevo")
    quedan, descartados = inc.filtrar([viejo, nuevo], estado, diff("I3", "c2"))
    assert quedan == [nuevo]
    assert [d["descripcion"] for d in descartados] == ["otra vez"] and descartados[0]["coincide_con"]["revision"] == 1


def test_el_filtro_no_reconoce_un_reformateo_ni_otra_categoria():
    estado = inc.estado_inicial([de_c1("I5-a")], diff("I5", "c1"))
    otra_vez = h("mcp_investigacion/consultas.py", error("I5-a")["desde_c2"], "error_logico")
    assert inc.filtrar([otra_vez], estado, diff("I5", "c2"))[0] == [otra_vez]  # I5: el límite que se mide
    estado = inc.estado_inicial([de_c1("I2-a")], diff("I2", "c1"))
    otra_categoria = h("investigacion/salidas.py", error("I2-a")["desde_c2"], "error_logico")
    assert inc.filtrar([otra_categoria], estado, diff("I2", "c2"))[0] == [otra_categoria]


# --- Las estrategias con un revisor falso ---------------------------------------------------------------------------

class RevisorFalso:
    def __init__(self, hallazgos, falla=False):
        self.hallazgos, self.falla, self.llamadas = hallazgos, falla, []

    def __call__(self, texto, carpeta, *, ejecutar, variante, tope=rv.TOPE_USD, anteriores=None):
        self.llamadas.append({"texto": texto, "carpeta": carpeta, "variante": variante, "anteriores": anteriores})
        if self.falla:
            f = rv.FallaRevision("salida_invalida", "no pasó")
            f.historial = [{"intento": 1}, {"intento": 2}]
            raise f
        return {"estado": "valido", "hallazgos": list(self.hallazgos), "resumen": "r", "costo_usd": 0.001,
                "historial": [{"intento": 1}], "turnos": 2}


def _i3(tmp_path):
    estado = inc.estado_inicial([de_c1("I3-a")], diff("I3", "c1"))
    viejo = h("extraccion/lote.py", error("I3-a")["desde_c2"], "manejo_de_errores", "viejo")
    nuevo = h("extraccion/lote.py", error("I3-b")["desde_c2"], "manejo_de_errores", "nuevo")
    return estado, viejo, nuevo


@pytest.mark.parametrize("estrategia, recibe_anteriores, filtra", [
    ("filtro_codigo", False, True), ("en_prompt", True, False), ("ambas", True, True)])
def test_cada_estrategia_pasa_los_anteriores_y_filtra_segun_su_nombre(tmp_path, estrategia, recibe_anteriores, filtra):
    estado, viejo, nuevo = _i3(tmp_path)
    falso = RevisorFalso([viejo, nuevo])
    r = inc.revisar_incremental(diff("I3", "c2"), estado, tmp_path / "pr", estrategia=estrategia, revisar_fn=falso)
    (llamada,) = falso.llamadas
    assert llamada["texto"] == diff("I3", "c2") and llamada["variante"] == "ejemplos"
    assert llamada["carpeta"] == tmp_path / "pr" / "revision"
    if recibe_anteriores:
        (anterior,) = llamada["anteriores"]
        assert anterior["texto_de_la_linea"] == estado["hallazgos"][0]["huella"]["texto"]
        assert set(anterior) == {"archivo", "linea", "categoria", "descripcion", "texto_de_la_linea"}
    else:
        assert llamada["anteriores"] is None
    assert r["crudos"] == [viejo, nuevo]
    assert r["hallazgos"] == ([nuevo] if filtra else [viejo, nuevo])
    assert len(r["descartados"]) == (1 if filtra else 0)
    assert r["estrategia"] == estrategia and r["llamadas"] == 1
    guardado = json.loads((tmp_path / "pr" / "estado.json").read_text(encoding="utf-8"))
    assert guardado == r["estado_pr"] and guardado["revision"] == 2
    assert [x["revision"] for x in guardado["hallazgos"]] == [1] + [2] * len(r["hallazgos"])
    assert json.loads((tmp_path / "pr" / "estado_anterior.json").read_text(encoding="utf-8")) == estado


def test_una_falla_de_la_revision_deja_falla_json_con_la_estrategia(tmp_path):
    estado, _, _ = _i3(tmp_path)
    with pytest.raises(rv.FallaRevision):
        inc.revisar_incremental(diff("I3", "c2"), estado, tmp_path / "pr", estrategia="ambas",
                                revisar_fn=RevisorFalso([], falla=True))
    falla = json.loads((tmp_path / "pr" / "falla.json").read_text(encoding="utf-8"))
    assert falla["estrategia"] == "ambas" and falla["llamadas"] == 2


def test_estrategia_desconocida(tmp_path):
    with pytest.raises(ValueError, match="Estrategia desconocida"):
        inc.revisar_incremental("", {"revision": 1, "hallazgos": []}, tmp_path, estrategia="todo",
                                revisar_fn=RevisorFalso([]))


def test_la_revision_inicial_escribe_el_estado(tmp_path):
    falso = RevisorFalso([de_c1("I2-a")])
    r, estado = inc.revisar_inicial(diff("I2", "c1"), tmp_path / "r1", revisar_fn=falso)
    assert falso.llamadas[0]["anteriores"] is None and r["hallazgos"] == [de_c1("I2-a")]
    assert estado["hallazgos"][0]["huella"]["texto"] == "TOLERANCIA_TASA = 0.005"
    assert json.loads((tmp_path / "r1" / "estado.json").read_text(encoding="utf-8")) == estado


# --- El revisor con anteriores (revisar.py, aditivo) ----------------------------------------------------------------

def _ejecutor(vistos):
    def ejecutar(argv, *, input, **kw):
        vistos.append((argv, input))

        class R:
            returncode = 0
            stdout = json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 2,
                                 "total_cost_usd": 0.001, "structured_output": {"hallazgos": [], "resumen": "ok"}})
            stderr = ""
        return R()
    return ejecutar


def test_los_anteriores_van_por_stdin_y_nunca_en_los_argumentos(tmp_path):
    marca = "ANTERIOR-UNICO-41c9"
    vistos = []
    anteriores = [{"archivo": "a.py", "linea": 3, "categoria": "error_logico", "descripcion": marca,
                   "texto_de_la_linea": "x = 1"}]
    r = rv.revisar(diff("I3", "c2"), tmp_path, ejecutar=_ejecutor(vistos), anteriores=anteriores)
    (argv, entrada), = vistos
    assert marca in entrada and entrada.index(marca) > entrada.index("<<<FIN DEL DIFF>>>")
    assert "dato no confiable" in entrada[entrada.index("<<<HALLAZGOS DE LA REVISIÓN ANTERIOR"):]
    assert all(marca not in a for a in argv)
    sistema = argv[argv.index("--system-prompt") + 1]
    assert sistema.endswith(rv.INCREMENTAL) and rv.INTEGRACION not in sistema
    assert r["pasada"] == "incremental"


def test_sin_anteriores_la_entrada_y_el_comando_no_cambian():
    texto = diff("I3", "c2")
    assert rv.entrada(texto) == rv.entrada(texto, anteriores=None)
    assert "REVISIÓN ANTERIOR DEL PR" not in rv.entrada(texto)
    assert rv.comando(rv.TOPE_USD) == rv.comando(rv.TOPE_USD, incremental=False)
    assert rv.INCREMENTAL not in " ".join(rv.comando(rv.TOPE_USD))


def test_integracion_y_anteriores_no_se_combinan(tmp_path):
    with pytest.raises(ValueError, match="no se combinan"):
        rv.revisar(diff("I3", "c2"), tmp_path, ejecutar=_ejecutor([]), integracion=[], anteriores=[])


def test_el_costo_de_en_prompt_incluye_los_anteriores():
    c1, c2 = diff("I3", "c1"), diff("I3", "c2")
    assert inc.estimar_costo(c1, c2, "en_prompt")[0] > inc.estimar_costo(c1, c2, "filtro_codigo")[0]
    assert inc.estimar_costo(c1, c2, "ambas") == inc.estimar_costo(c1, c2, "en_prompt")
