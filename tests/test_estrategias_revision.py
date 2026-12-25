"""Estrategias para PRs grandes (etapa 6.4b, bitácora #99), sin API: un revisor falso en lugar de claude -p."""

import json

import pytest

from revision import estrategias as es
from revision import revisar as rv
from revision.diff import lineas_agregadas, partir_por_archivo

DIFF = """diff --git a/pedidos/a.py b/pedidos/a.py
--- a/pedidos/a.py
+++ b/pedidos/a.py
@@ -10,3 +10,4 @@ def f():
     x = 1
-    y = 2
+    y = 3
+    z = 4
     w = 5
diff --git a/pedidos/b.py b/pedidos/b.py
--- a/pedidos/b.py
+++ b/pedidos/b.py
@@ -1,2 +1,2 @@
-B = 1
+B = 2
 C = 3
diff --git a/viejo.py b/viejo.py
deleted file mode 100644
--- a/viejo.py
+++ /dev/null
@@ -1,1 +0,0 @@
-adios = 1
diff --git a/tests/test_nuevo.py b/tests/test_nuevo.py
new file mode 100644
--- /dev/null
+++ b/tests/test_nuevo.py
@@ -0,0 +1,2 @@
+def test_x():
+    assert True
"""


@pytest.fixture(autouse=True)
def _entorno(monkeypatch, tmp_path):
    monkeypatch.setattr("config.ANTHROPIC_API_KEY", "sk-ant-prueba")
    monkeypatch.setattr(rv, "ejecutable", lambda: "claude")
    monkeypatch.setattr(rv, "CARPETA_TRABAJO", tmp_path / "trabajo")


# --- partir_por_archivo ----------------------------------------------------------------------------------------------

def test_partir_por_archivo_une_el_original_y_conserva_las_lineas():
    partes = partir_por_archivo(DIFF)
    assert [r for r, _ in partes] == ["pedidos/a.py", "pedidos/b.py", "viejo.py", "tests/test_nuevo.py"]
    assert "".join(t for _, t in partes) == DIFF
    union: dict[str, set[int]] = {}
    for _, texto in partes:
        for archivo, lineas in lineas_agregadas(texto).items():
            union.setdefault(archivo, set()).update(lineas)
    assert union == lineas_agregadas(DIFF)
    assert all(t.startswith("diff --git ") for _, t in partes)


def test_un_archivo_sin_lineas_agregadas_no_se_revisa_solo():
    assert [r for r, _ in es.partes_revisables(DIFF)] == ["pedidos/a.py", "pedidos/b.py", "tests/test_nuevo.py"]


def test_cada_caso_grande_se_parte_por_archivo():
    from evals import revision as ev
    for caso in ev.cargar_casos("grandes"):
        texto = ev.texto_diff(caso)
        partes = partir_por_archivo(texto)
        assert "".join(t for _, t in partes) == texto
        assert {r for r, _ in partes} == set(lineas_agregadas(texto))


# --- juntar y deduplicar ---------------------------------------------------------------------------------------------

def _h(archivo, linea, **otros):
    return {"archivo": archivo, "linea": linea, "severidad": "media", "categoria": "error_logico",
            "descripcion": f"{archivo}:{linea}", "sugerencia": "s", **otros}


def test_juntar_deduplica_a_mas_o_menos_tres_y_cuenta():
    hallazgos, dup, dup_int = es.juntar([
        ("archivo", [_h("a.py", 10), _h("a.py", 13), _h("a.py", 14)]),  # 13 está a 3 de 10: duplicado; 14 no
        ("archivo", [_h("b.py", 10)]),  # Otro archivo, misma línea: no es duplicado
        ("integracion", [_h("a.py", 11), _h("c.py", 5)]),  # 11 repite uno por archivo; c.py es nuevo
    ])
    assert [(h["archivo"], h["linea"], h["origen"]) for h in hallazgos] == [
        ("a.py", 10, "archivo"), ("a.py", 14, "archivo"), ("b.py", 10, "archivo"), ("c.py", 5, "integracion")]
    assert (dup, dup_int) == (2, 1)
    assert hallazgos[0]["duplicados"] == 2  # Se guarda el primero y cuenta sus repeticiones


# --- revisar_pr con un revisor falso ---------------------------------------------------------------------------------

class RevisorFalso:
    """Como revision.revisar.revisar: guarda cada llamada y devuelve los hallazgos que se le den por archivo."""

    def __init__(self, hallazgos=None, fallan=(), costo=0.001):
        self.llamadas: list[dict] = []
        self.hallazgos = hallazgos or {}
        self.fallan = set(fallan)
        self.costo = costo

    def __call__(self, texto, carpeta, *, ejecutar, variante, tope, integracion):
        archivos = sorted(lineas_agregadas(texto))
        clave = "integracion" if integracion is not None else (archivos[0] if len(archivos) == 1 else "todo")
        self.llamadas.append({"texto": texto, "carpeta": carpeta, "variante": variante, "tope": tope,
                              "integracion": integracion, "clave": clave})
        if clave in self.fallan:
            falla = rv.FallaRevision("salida_invalida", "no pasó")
            falla.costo_usd, falla.historial = self.costo, [{"intento": 1}, {"intento": 2}]
            raise falla
        return {"estado": "valido", "hallazgos": list(self.hallazgos.get(clave, [])), "resumen": f"r {clave}",
                "costo_usd": self.costo, "historial": [{"intento": 1}], "turnos": 2}


def test_una_pasada_hace_una_llamada_con_todo_el_diff(tmp_path):
    falso = RevisorFalso({"todo": [_h("pedidos/a.py", 11)]})
    r = es.revisar_pr(DIFF, tmp_path, estrategia="una_pasada", revisar_fn=falso)
    (llamada,) = falso.llamadas
    assert llamada["texto"] == DIFF and llamada["integracion"] is None and llamada["variante"] == "ejemplos"
    assert r["llamadas"] == 1 and r["hallazgos"][0]["origen"] == "pasada" and r["estrategia"] == "una_pasada"
    assert json.loads((tmp_path / "resultado.json").read_text(encoding="utf-8"))["hallazgos"] == r["hallazgos"]


def test_por_archivo_una_llamada_por_archivo_con_su_parte_y_el_tope_repartido(tmp_path):
    falso = RevisorFalso(costo=0.05)
    r = es.revisar_pr(DIFF, tmp_path, estrategia="por_archivo", revisar_fn=falso, tope_pr=0.104)
    claves = [x["clave"] for x in falso.llamadas]
    assert claves == ["pedidos/a.py", "pedidos/b.py"]  # La tercera ya no tiene presupuesto
    assert all(x["texto"] in DIFF and x["texto"] != DIFF for x in falso.llamadas)
    assert [round(x["tope"], 4) for x in falso.llamadas] == [0.10, 0.054]  # min(0,10, lo que queda); después quedan 0,004
    assert r["partes_fallidas"] == ["tests/test_nuevo.py"] and r["costo_usd"] == pytest.approx(0.10)
    assert [p["estado"] for p in r["pasadas"]][-1] == "sin_presupuesto"


def test_la_integracion_recibe_el_diff_completo_y_los_hallazgos_por_archivo(tmp_path):
    local = _h("pedidos/a.py", 11)
    falso = RevisorFalso({"pedidos/a.py": [local], "integracion": [_h("pedidos/b.py", 1), _h("pedidos/a.py", 12)]})
    r = es.revisar_pr(DIFF, tmp_path, estrategia="por_archivo_mas_integracion", revisar_fn=falso)
    integ = falso.llamadas[-1]
    assert integ["clave"] == "integracion" and integ["texto"] == DIFF
    assert integ["integracion"] == [{k: local[k] for k in ("archivo", "linea", "severidad", "categoria", "descripcion")}]
    assert [(h["archivo"], h["origen"]) for h in r["hallazgos"]] == [("pedidos/a.py", "archivo"),
                                                                     ("pedidos/b.py", "integracion")]
    assert (r["duplicados"], r["duplicados_integracion"], r["llamadas"]) == (1, 1, 4)


def test_con_un_solo_archivo_la_integracion_se_omite(tmp_path):
    solo = DIFF.split("diff --git a/pedidos/b.py")[0]
    falso = RevisorFalso()
    r = es.revisar_pr(solo, tmp_path, estrategia="por_archivo_mas_integracion", revisar_fn=falso)
    assert len(falso.llamadas) == 1 and r["pasadas"][-1]["estado"] == "omitida" and r["llamadas"] == 1


def test_una_parte_fallida_no_se_lleva_las_demas(tmp_path):
    falso = RevisorFalso({"pedidos/b.py": [_h("pedidos/b.py", 1)]}, fallan={"pedidos/a.py"})
    r = es.revisar_pr(DIFF, tmp_path, estrategia="por_archivo_mas_integracion", revisar_fn=falso)
    assert r["partes_fallidas"] == ["pedidos/a.py"] and [h["archivo"] for h in r["hallazgos"]] == ["pedidos/b.py"]
    assert r["pasadas"][0]["llamadas"] == 2  # La parte fallida tuvo su reintento
    assert r["llamadas"] == 2 + 1 + 1 + 1


def test_si_fallan_todas_la_corrida_falla_con_falla_json(tmp_path):
    falso = RevisorFalso(fallan={"todo"})
    with pytest.raises(rv.FallaRevision) as e:
        es.revisar_pr(DIFF, tmp_path, estrategia="una_pasada", revisar_fn=falso)
    assert e.value.tipo == "todas_las_pasadas"
    falla = json.loads((tmp_path / "falla.json").read_text(encoding="utf-8"))
    assert falla["estrategia"] == "una_pasada" and falla["llamadas"] == 2
    assert not (tmp_path / "resultado.json").exists()


def test_estrategia_desconocida(tmp_path):
    with pytest.raises(ValueError, match="Estrategia desconocida"):
        es.revisar_pr(DIFF, tmp_path, estrategia="toda", revisar_fn=RevisorFalso())


def test_el_costo_estimado_suma_las_llamadas():
    una = es.estimar_costo_pr(DIFF, "una_pasada")
    por = es.estimar_costo_pr(DIFF, "por_archivo")
    mas = es.estimar_costo_pr(DIFF, "por_archivo_mas_integracion")
    assert una[0] < por[0] < mas[0]  # Más llamadas, cada una con el prompt de sistema completo
    assert mas[1] <= es.TOPE_PR_USD


# --- La pasada de integración en el revisor ----------------------------------------------------------------------

def test_la_seccion_de_integracion_solo_va_en_esa_pasada():
    normal = rv.comando(rv.TOPE_USD, variante="ejemplos")
    integ = rv.comando(rv.TOPE_USD, variante="ejemplos", integracion=True)
    sistema = lambda argv: argv[argv.index("--system-prompt") + 1]  # noqa: E731
    assert rv.INTEGRACION not in sistema(normal) and sistema(integ) == sistema(normal) + "\n\n" + rv.INTEGRACION
    assert [a for a in integ if a != sistema(integ)] == [a for a in normal if a != sistema(normal)]


def test_los_hallazgos_por_archivo_van_por_stdin_y_nunca_en_los_argumentos(tmp_path):
    marca = "HALLAZGO-UNICO-7f3a"
    vistos = []

    def ejecutar(argv, *, input, **kw):
        vistos.append((argv, input))

        class R:
            returncode = 0
            stdout = json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 2,
                                 "total_cost_usd": 0.001, "structured_output": {"hallazgos": [], "resumen": "ok"}})
            stderr = ""
        return R()

    previos = [{"archivo": "pedidos/a.py", "linea": 11, "severidad": "media", "categoria": "error_logico",
                "descripcion": marca}]
    r = rv.revisar(DIFF, tmp_path, ejecutar=ejecutar, integracion=previos, tope=0.05)
    (argv, entrada), = vistos
    assert marca in entrada and entrada.index(marca) > entrada.index("<<<FIN DEL DIFF>>>")
    assert all(marca not in a for a in argv)
    assert argv[argv.index("--max-budget-usd") + 1] == "0.0500"
    assert r["pasada"] == "integracion"


def test_sin_integracion_la_entrada_y_el_comando_no_cambian():
    assert rv.entrada(DIFF) == rv.entrada(DIFF, integracion=None)
    assert "HALLAZGOS" not in rv.entrada(DIFF)
    assert rv.comando(rv.TOPE_USD) == rv.comando(rv.TOPE_USD, integracion=False)


def test_el_tope_nunca_pasa_el_de_una_revision(tmp_path):
    vistos = []

    def ejecutar(argv, **kw):
        vistos.append(argv)

        class R:
            returncode = 0
            stdout = json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 2,
                                 "total_cost_usd": 0.001, "structured_output": {"hallazgos": [], "resumen": "ok"}})
            stderr = ""
        return R()

    rv.revisar(DIFF, tmp_path, ejecutar=ejecutar, tope=5.0)
    assert vistos[0][vistos[0].index("--max-budget-usd") + 1] == f"{rv.TOPE_USD:.4f}"


def test_la_estrategia_por_defecto_es_una_pasada(tmp_path):
    """Decisión del usuario (bitácora #99): una_pasada por defecto."""
    falso = RevisorFalso({})
    r = es.revisar_pr(DIFF, tmp_path / "pr", revisar_fn=falso)
    assert es.ESTRATEGIA_POR_DEFECTO == "una_pasada" and r["estrategia"] == "una_pasada" and r["llamadas"] == 1
