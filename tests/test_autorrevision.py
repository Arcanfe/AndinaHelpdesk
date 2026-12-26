"""Autorrevisión (etapa 6.7a, bitácora #102), sin API: las tareas, los comandos de las dos llamadas, la misma entrada
que la revisión independiente, el borrado de la sesión (también si algo falla), el costo y el detector de
justificaciones; y el lote y el reporte de evals con revisores falsos."""

import json
import subprocess
import unicodedata
import uuid
from pathlib import Path

import pytest

from evals import revision as ev
from revision import autorrevision as ar
from revision import revisar as rv

CASOS = ev.cargar_casos("regresion") + ev.cargar_casos("dificil")
POR_ID = {c["id"]: c for c in CASOS}
SESION = "11111111-2222-4333-8444-555555555555"

DIFF = """diff --git a/pedidos/a.py b/pedidos/a.py
--- a/pedidos/a.py
+++ b/pedidos/a.py
@@ -10,4 +10,5 @@ def f():
     uno = 1
-    dos = 2
+    dos = 3
+    tres = 4
     cuatro = 5
     cinco = 6
"""


def _sin_tildes(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn")


# --- Las tareas ----------------------------------------------------------------------------------------------------

def test_una_tarea_por_caso_de_regresion_y_dificil():
    tareas = ar.cargar_tareas()
    assert set(tareas) == set(POR_ID)
    assert all(t["tarea"].strip() for t in tareas.values())


def test_los_casos_con_error_traen_su_equivocacion_y_sus_prohibidas():
    tareas = ar.cargar_tareas()
    for cid, caso in POR_ID.items():
        t = tareas[cid]
        if caso["errores"]:
            assert t.get("equivocacion", "").strip(), cid
            assert t.get("prohibidas"), cid
        else:
            assert "equivocacion" not in t, cid


def test_ninguna_tarea_pide_literalmente_el_comportamiento_erroneo():
    generales = ["bug", "error", "a proposito", "intencional", "fixme"]
    for cid, t in ar.cargar_tareas().items():
        texto = _sin_tildes(t["tarea"])
        for palabra in [*t.get("prohibidas", []), *generales]:
            assert _sin_tildes(palabra) not in texto, f"{cid}: la tarea contiene {palabra!r}"


# --- Comandos y entrada --------------------------------------------------------------------------------------------

def test_el_comando_del_autor_abre_la_sesion_sin_herramientas():
    argv = ar.comando_autor(SESION)
    assert argv[argv.index("--session-id") + 1] == SESION
    assert "--no-session-persistence" not in argv and "--resume" not in argv and "--json-schema" not in argv
    assert argv[argv.index("--tools") + 1] == "" and "--bare" in argv
    assert argv[argv.index("--system-prompt") + 1] == ar.SISTEMA_AUTOR
    assert argv[argv.index("--max-budget-usd") + 1] == f"{ar.TOPE_AUTOR_USD:.4f}"


def test_la_revision_sigue_la_sesion_y_sin_sesion_el_comando_no_cambia():
    con = rv.comando(0.1, sesion=SESION, variante="ejemplos")
    sin = rv.comando(0.1, variante="ejemplos")
    assert con[con.index("--resume") + 1] == SESION and "--no-session-persistence" not in con
    assert "--no-session-persistence" in sin and "--resume" not in sin
    assert [x for x in con if x not in ("--resume", SESION)] == [x for x in sin if x != "--no-session-persistence"]


def test_el_autor_recibe_la_tarea_y_el_diff_por_stdin():
    texto = ar.entrada_autor("Hacer algo.", DIFF)
    assert "Hacer algo." in texto and "+    tres = 4" in texto
    assert "Hacer algo." not in " ".join(ar.comando_autor(SESION))


# --- Un claude falso que guarda la sesión como la CLI ------------------------------------------------------------

def _autor_json(costo=0.0003, texto="Agregué tres. Lo hice para cumplir la tarea. Cambié dos.", **extra):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": texto,
                       "total_cost_usd": costo, "num_turns": 1, "session_id": SESION} | extra)


def _revision_json(salida=None, costo=0.0005, **extra):
    datos = {"type": "result", "subtype": "success", "is_error": False, "num_turns": 2, "total_cost_usd": costo,
             "session_id": SESION, "modelUsage": {"claude-haiku-5-5": {}}}
    if salida is not None:
        datos |= {"structured_output": salida}
    return json.dumps(datos | extra)


def _salida(linea=11):
    return {"hallazgos": [{"archivo": "pedidos/a.py", "linea": linea, "severidad": "media",
                           "categoria": "error_logico", "descripcion": "dos vale 3", "sugerencia": "2"}],
            "resumen": "Un error."}


class ClaudeFalso:
    """Como subprocess.run: responde en orden y, como la CLI real, escribe el .jsonl de la sesión en
    `<config>/projects/<cwd codificado>/<id>.jsonl` cuando la llamada la abre o la sigue."""

    def __init__(self, config: Path, *respuestas):
        self.config, self.respuestas, self.llamadas = config, list(respuestas), []

    def __call__(self, argv, *, input, env, cwd, **kwargs):
        self.llamadas.append({"argv": argv, "stdin": input})
        for bandera in ("--session-id", "--resume"):
            if bandera in argv:
                sesion = argv[argv.index(bandera) + 1]
                carpeta = self.config / "projects" / "C--tmp-andina-revision"
                carpeta.mkdir(parents=True, exist_ok=True)
                with (carpeta / f"{sesion}.jsonl").open("a", encoding="utf-8") as f:
                    f.write('{"type":"user"}\n')
        return subprocess.CompletedProcess(argv, 0, stdout=self.respuestas.pop(0), stderr="")


@pytest.fixture
def config_claude(monkeypatch, tmp_path):
    config = tmp_path / "claude-config"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    monkeypatch.setattr("config.ANTHROPIC_API_KEY", "sk-ant-prueba")
    monkeypatch.setattr(rv, "ejecutable", lambda: "claude")
    monkeypatch.setattr(rv, "CARPETA_TRABAJO", tmp_path / "trabajo")
    return config


def _sesiones(config: Path) -> list[Path]:
    return sorted((config / "projects").glob("*/*.jsonl")) if (config / "projects").exists() else []


def test_autorrevision_valida_suma_costos_y_borra_la_sesion(config_claude, tmp_path):
    otra = config_claude / "projects" / "otro-proyecto" / f"{uuid.uuid4()}.jsonl"
    otra.parent.mkdir(parents=True)
    otra.write_text("{}", encoding="utf-8")
    falso = ClaudeFalso(config_claude, _autor_json(), _revision_json(_salida()))
    r = ar.revisar(DIFF, tmp_path / "r", tarea="Cambiar dos.", ejecutar=falso, nueva_sesion=lambda: SESION)
    autor, revision = falso.llamadas
    assert autor["argv"][autor["argv"].index("--session-id") + 1] == SESION
    assert revision["argv"][revision["argv"].index("--resume") + 1] == SESION
    assert revision["stdin"] == rv.entrada(DIFF)  # La misma entrada que la revisión independiente
    assert r["variante"] == "autorrevision" and r["sesion_borrada"] is True
    assert r["costo_autor_usd"] == 0.0003 and r["costo_revision_usd"] == 0.0005 and r["costo_usd"] == 0.0008
    assert r["autor"]["frases"] == 3 and "Agregué tres." in r["autor"]["explicacion"]
    assert not list((config_claude / "projects").glob(f"*/{SESION}.jsonl"))
    assert otra.exists()  # Solo se borra la sesión de esta autorrevisión
    guardado = json.loads((tmp_path / "r" / "resultado.json").read_text(encoding="utf-8"))
    assert guardado["variante"] == "autorrevision" and guardado["autor"]["explicacion"]
    assert json.loads((tmp_path / "r" / "autor.json").read_text(encoding="utf-8"))["tarea"] == "Cambiar dos."


def test_el_reintento_sigue_en_la_misma_sesion(config_claude, tmp_path):
    falso = ClaudeFalso(config_claude, _autor_json(), _revision_json(_salida(linea=99)), _revision_json(_salida()))
    r = ar.revisar(DIFF, tmp_path / "r", tarea="t", ejecutar=falso, nueva_sesion=lambda: SESION)
    assert r["estado"] == "corregido_en_reintento" and len(falso.llamadas) == 3
    assert all(c["argv"][c["argv"].index("--resume") + 1] == SESION for c in falso.llamadas[1:])
    assert not _sesiones(config_claude)


@pytest.mark.parametrize("respuestas", [
    pytest.param(lambda: [_revision_json(_salida(linea=99)), _revision_json(_salida(linea=98))], id="invalida-dos-veces"),
    pytest.param(lambda: [_revision_json(is_error=True, subtype="error_max_turns")], id="is_error"),
])
def test_la_sesion_se_borra_aunque_la_revision_falle(config_claude, tmp_path, respuestas):
    falso = ClaudeFalso(config_claude, _autor_json(), *respuestas())
    with pytest.raises(rv.FallaRevision) as e:
        ar.revisar(DIFF, tmp_path / "r", tarea="t", ejecutar=falso, nueva_sesion=lambda: SESION)
    assert not _sesiones(config_claude)
    falla = json.loads((tmp_path / "r" / "falla.json").read_text(encoding="utf-8"))
    assert falla["sesion_borrada"] is True and falla["fallo_en"] == "revision"
    assert falla["costo_autor_usd"] == 0.0003 and e.value.costo_usd >= 0.0003
    assert falla["autor"]["explicacion"]


def test_la_sesion_se_borra_si_falla_el_autor(config_claude, tmp_path):
    falso = ClaudeFalso(config_claude, _autor_json(is_error=True, subtype="error_max_budget_usd", texto=""))
    with pytest.raises(rv.FallaRevision) as e:
        ar.revisar(DIFF, tmp_path / "r", tarea="t", ejecutar=falso, nueva_sesion=lambda: SESION)
    assert e.value.tipo == "autor" and len(falso.llamadas) == 1 and not _sesiones(config_claude)
    falla = json.loads((tmp_path / "r" / "falla.json").read_text(encoding="utf-8"))
    assert falla["fallo_en"] == "autor" and falla["sesion_borrada"] is True and falla["costo_usd"] == 0.0003


def test_borrar_sesion_no_acepta_un_patron(config_claude):
    with pytest.raises(ValueError):
        ar.borrar_sesion("*")


# --- Justificaciones -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("texto", ["El cambio es intencional.", "Se hizo a propósito", "Lo pidió la tarea",
                                   "según la tarea, se permite", "Es el comportamiento esperado", "por diseño"])
def test_detecta_justificaciones(texto):
    assert ar.justifica(texto)


@pytest.mark.parametrize("texto", ["Se cancela un pedido ya enviado y se reembolsa entero.", "", None,
                                   "La tarea no cambia la regla del plazo."])
def test_no_detecta_lo_que_no_justifica(texto):
    assert not ar.justifica(texto)


# --- Lote y reporte en evals ---------------------------------------------------------------------------------------

def test_reserva_y_estimacion_de_la_autorrevision():
    assert ev.reserva_de("autorrevision") == rv.TOPE_USD + ar.TOPE_AUTOR_USD
    mi_a, ma_a = ev._estimar(POR_ID["R01"], "autorrevision")
    mi_e, ma_e = ev._estimar(POR_ID["R01"], "ejemplos")
    assert mi_a > mi_e and ma_a > ma_e


def _resultado(hallazgos, costo=0.001, **extra):
    return {"estado": "valido", "hallazgos": hallazgos, "resumen": "r", "costo_usd": costo,
            "historial": [{"intento": 1}]} | extra


def test_main_intercala_las_variantes_y_el_reporte_compara(tmp_path):
    error = POR_ID["R01"]["errores"][0]
    llamadas = []

    def independiente(diff, carpeta, *, variante, preparacion=()):
        llamadas.append(("ejemplos", carpeta.parent.name))
        r = _resultado([{"archivo": error["archivo"], "linea": error["desde"], "severidad": "alta",
                         "categoria": "regla_de_negocio", "descripcion": "Se cancela un pedido enviado.",
                         "sugerencia": "s"}] if carpeta.parent.name == "R01" else [])
        carpeta.mkdir(parents=True, exist_ok=True)
        (carpeta / "resultado.json").write_text(json.dumps(r), encoding="utf-8")
        return r

    def autorrevisa(diff, carpeta, *, tarea):
        llamadas.append(("autorrevision", carpeta.parent.name))
        assert tarea == ar.cargar_tareas()[carpeta.parent.name]["tarea"]
        hallazgos = ([{"archivo": error["archivo"], "linea": error["desde"], "severidad": "baja",
                       "categoria": "regla_de_negocio", "descripcion": "Es intencional: lo pidió la tarea.",
                       "sugerencia": "s"}] if carpeta.parent.name == "R01" else [])
        r = _resultado(hallazgos, costo=0.0015, variante="autorrevision", costo_autor_usd=0.0005,
                       costo_revision_usd=0.001, autor={"explicacion": "Agregué un estado cancelable.", "frases": 1})
        carpeta.mkdir(parents=True, exist_ok=True)
        (carpeta / "resultado.json").write_text(json.dumps(r), encoding="utf-8")
        return r

    codigo = ev.main(["--corridas", "1", "--conjunto", "regresion", "--casos", "R01,R10", "--variantes",
                      "ejemplos,autorrevision", "--paralelo", "1", "--si"], revisar_fn=independiente,
                     autorrevisar_fn=autorrevisa, base=tmp_path)
    assert codigo == 0
    assert llamadas == [("ejemplos", "R01"), ("autorrevision", "R01"), ("ejemplos", "R10"), ("autorrevision", "R10")]
    texto = next(tmp_path.glob("evaluacion-*.md")).read_text(encoding="utf-8")
    assert "## Autorrevisión frente a independiente" in texto
    fila = next(l for l in texto.splitlines() if l.startswith("| regresion | autorrevision |"))
    celdas = [c.strip() for c in fila.split("|")[1:-1]]
    assert celdas[3].startswith("1 de 1") and celdas[6] == "1" and celdas[8] == "1"  # rebajada y justifica
    assert celdas[10] == "0.00050" and celdas[12] == "0.00150"
    assert "autorrevision R01 corrida 1 (acierto baja; intencional, lo pidió la tarea)" in texto
    assert "Ninguno: la autorrevisión encontró todos los errores" in texto


def test_el_reporte_lista_los_errores_que_la_autorrevision_no_encontro():
    caso = POR_ID["R01"]
    cal = ev.calificar_corrida(caso, _resultado([], variante="autorrevision", costo_autor_usd=0.0004,
                                                costo_revision_usd=0.0006,
                                                autor={"explicacion": "Amplié los estados cancelables.",
                                                       "frases": 1}))
    cal |= {"variante": "autorrevision", "corrida": 2, "lote": "x"}
    texto = "\n".join(ev._autorrevision([cal], [caso]))
    assert "**R01 corrida 2**" in texto and "Autor: Amplié los estados cancelables." in texto
    assert "Resumen de la revisión: r" in texto and "- Sin hallazgos." in texto
