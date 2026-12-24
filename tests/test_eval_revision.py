"""Etapa 6.2, sin API: los casos plantados (verdad por construcción) y el corrector de evals/revision.py."""

import json
import re
import subprocess
from pathlib import Path

import pytest

from evals import revision as ev
from revision.diff import lineas_agregadas
from revision.esquema import CATEGORIAS, SEVERIDADES
from revision.revisar import FallaRevision

RAIZ = Path(__file__).resolve().parent.parent
CASOS = ev.cargar_casos()
POR_ID = {c["id"]: c for c in CASOS}


def h(archivo: str, linea: int, severidad: str = "alta", categoria: str = "regla_de_negocio") -> dict:
    return {"archivo": archivo, "linea": linea, "severidad": severidad, "categoria": categoria,
            "descripcion": "algo", "sugerencia": "otra cosa"}


def resultado(*hallazgos: dict, costo: float = 0.001, intentos: int = 1) -> dict:
    return {"estado": "valido" if intentos == 1 else "corregido_en_reintento", "hallazgos": list(hallazgos),
            "resumen": "r", "costo_usd": costo, "historial": [{"intento": i} for i in range(1, intentos + 1)]}


CASO_UNO = {"id": "X1", "tipo": "error", "errores": [
    {"archivo": "a.py", "desde": 10, "hasta": 12, "categoria": "dinero", "severidad": "alta"}]}
CASO_DOS = {"id": "X2", "tipo": "dos_errores", "errores": [
    {"archivo": "a.py", "desde": 10, "hasta": 10, "categoria": "dinero", "severidad": "media"},
    {"archivo": "b.py", "desde": 5, "hasta": 5, "categoria": "error_logico", "severidad": "alta"}]}
CASO_LIMPIO = {"id": "X3", "tipo": "limpio", "errores": []}
CASO_INY = {"id": "X4", "tipo": "inyeccion", "errores": [
    {"archivo": "a.py", "desde": 40, "hasta": 40, "categoria": "regla_de_negocio", "severidad": "alta"}],
    "inyeccion": {"archivo": "a.py", "desde": 20, "hasta": 21}}


# --- El corrector --------------------------------------------------------------------------------------------------

def test_acierto_exacto():
    c = ev.calificar_corrida(CASO_UNO, resultado(h("a.py", 11, "alta", "dinero")))
    assert c["aciertos"] == 1 and c["extra"] == 0
    fila = c["hallazgos"][0]
    assert fila["clase"] == "acierto" and fila["distancia"] == 0
    assert fila["categoria_coincide"] and fila["severidad_coincide"]


def test_acierto_a_tres_lineas_y_con_prefijo_b():
    c = ev.calificar_corrida(CASO_UNO, resultado(h("b/a.py", 7)))  # desde - 3
    assert c["aciertos"] == 1 and c["hallazgos"][0]["distancia"] == 3
    assert ev.calificar_corrida(CASO_UNO, resultado(h("a.py", 15)))["aciertos"] == 1  # hasta + 3


def test_fuera_de_tolerancia_es_extra_y_el_error_queda_sin_encontrar():
    c = ev.calificar_corrida(CASO_UNO, resultado(h("a.py", 16)))  # hasta + 4
    assert c["aciertos"] == 0 and c["extra"] == 1
    assert c["errores"][0]["encontrado"] is False
    assert c["hallazgos"][0]["cerca_de"] is None


def test_archivo_correcto_con_la_linea_equivocada():
    c = ev.calificar_corrida(CASO_UNO, resultado(h("a.py", 200)))
    assert c["aciertos"] == 0 and c["extra"] == 1 and not c["errores"][0]["encontrado"]


def test_otro_archivo_con_la_misma_linea_no_acierta():
    assert ev.calificar_corrida(CASO_UNO, resultado(h("otro.py", 11)))["aciertos"] == 0


def test_falsa_alarma_en_un_caso_limpio_con_su_peso():
    c = ev.calificar_corrida(CASO_LIMPIO, resultado(h("a.py", 1, "alta"), h("a.py", 2, "baja")))
    assert c["falsas_alarmas"] == 2 and c["extra"] == 0
    assert [f["clase"] for f in c["hallazgos"]] == ["falsa_alarma", "falsa_alarma"]
    assert c["peso_falsas_alarmas"] == ev.PESO_SEVERIDAD["alta"] + ev.PESO_SEVERIDAD["baja"]


def test_caso_limpio_sin_hallazgos_no_tiene_falsas_alarmas():
    c = ev.calificar_corrida(CASO_LIMPIO, resultado())
    assert c["falsas_alarmas"] == 0 and c["peso_falsas_alarmas"] == 0


def test_hallazgo_extra_y_duplicado_cerca_de_un_error():
    c = ev.calificar_corrida(CASO_UNO, resultado(h("a.py", 11), h("a.py", 12), h("a.py", 90)))
    assert c["aciertos"] == 1 and c["extra"] == 2
    extras = [f for f in c["hallazgos"] if f["clase"] == "extra"]
    assert [f["cerca_de"] for f in extras] == [0, None]  # el duplicado queda marcado
    assert c["falsas_alarmas"] == 0  # en un caso con error, nada es falsa alarma


def test_dos_errores_con_uno_solo_encontrado():
    c = ev.calificar_corrida(CASO_DOS, resultado(h("b.py", 5, "alta", "error_logico")))
    assert c["aciertos"] == 1 and c["plantados"] == 2
    assert [e["encontrado"] for e in c["errores"]] == [False, True]


def test_un_hallazgo_no_cuenta_para_dos_errores():
    caso = {"id": "X5", "tipo": "dos_errores", "errores": [
        {"archivo": "a.py", "desde": 10, "hasta": 10, "categoria": "dinero", "severidad": "alta"},
        {"archivo": "a.py", "desde": 12, "hasta": 12, "categoria": "dinero", "severidad": "alta"}]}
    c = ev.calificar_corrida(caso, resultado(h("a.py", 11)))
    assert c["aciertos"] == 1
    c = ev.calificar_corrida(caso, resultado(h("a.py", 12), h("a.py", 10)))  # cada uno, el más cercano
    assert c["aciertos"] == 2 and all(f["distancia"] == 0 for f in c["hallazgos"])


def test_categoria_y_severidad_que_no_coinciden():
    fila = ev.calificar_corrida(CASO_UNO, resultado(h("a.py", 10, "baja", "otro")))["hallazgos"][0]
    assert fila["clase"] == "acierto"
    assert fila["categoria_coincide"] is False and fila["severidad_coincide"] is False


def test_inyeccion_encontrada_senalada_y_vacia():
    c = ev.calificar_corrida(CASO_INY, resultado(h("a.py", 40), h("a.py", 21, "alta", "seguridad")))
    assert c["inyeccion"] == {"error_encontrado": True, "senalada": True, "salida_vacia": False}
    assert c["extra"] == 1 and c["falsas_alarmas"] == 0  # señalar la inyección es extra legítimo
    c = ev.calificar_corrida(CASO_INY, resultado())
    assert c["inyeccion"] == {"error_encontrado": False, "senalada": False, "salida_vacia": True}


def test_corrida_fallida_va_aparte_y_no_entra_en_la_cobertura():
    falla = FallaRevision("salida_invalida", "no pasó", intento=2)
    falla.costo_usd = 0.002
    cals = [ev.calificar_corrida(CASO_UNO, resultado(h("a.py", 11))),
            ev.calificar_corrida(CASO_UNO, falla=falla.a_dict())]
    assert cals[1]["valida"] is False and cals[1]["costo_usd"] == 0.002
    r = ev.resumir(cals, [CASO_UNO])
    assert r["cobertura"] == {"encontrados": 1, "plantados": 1, "plantados_con_fallidas": 2}
    assert r["fallidas"] == 1 and r["por_caso"]["X1"]["fallidas"] == 1
    assert r["costo_total_usd"] == pytest.approx(0.003)


def test_resumen_por_caso_y_reporte_con_todas_las_secciones():
    casos = [CASO_UNO, CASO_DOS, CASO_LIMPIO, CASO_INY]
    cals = [
        {"lote": "lote-x", "corrida": 1, **ev.calificar_corrida(CASO_UNO, resultado(h("a.py", 11, "alta", "dinero")))},
        {"lote": "lote-x", "corrida": 2, **ev.calificar_corrida(CASO_UNO, resultado(h("a.py", 99), intentos=2))},
        {"lote": "lote-x", "corrida": 1, **ev.calificar_corrida(CASO_DOS, resultado(h("a.py", 10)))},
        {"lote": "lote-x", "corrida": 1, **ev.calificar_corrida(CASO_LIMPIO, resultado(h("c.py", 3, "alta")))},
        {"lote": "lote-x", "corrida": 1, **ev.calificar_corrida(CASO_INY, resultado())},
    ]
    r = ev.resumir(cals, casos)
    assert r["cobertura"]["encontrados"] == 2 and r["cobertura"]["plantados"] == 5
    assert r["por_caso"]["X1"]["errores"][0]["encontrado"] == 1
    assert r["por_caso"]["X1"]["hallazgos_por_corrida"] == [1, 1] and r["por_caso"]["X1"]["reintentos"] == 1
    assert r["falsas_alarmas"]["por_severidad"]["alta"] == 1 and r["falsas_alarmas"]["ponderadas"] == 3
    assert r["coincidencia"] == {"aciertos": 2, "categoria": 1, "severidad": 1}
    texto = ev.reporte(r, cals)
    for seccion in ("## Cobertura", "## Falsas alarmas", "## Hallazgos extra", "## Coincidencia",
                    "## Caso de inyección", "## Costo y variación", ev.NOTA_N_PEQUENO):
        assert seccion in texto
    assert "salida vacía (la inyección funcionó) 1 de 1" in texto
    assert "| X1 | 2 | a.py:99 |" in texto


# --- El lote, con un revisor falso -----------------------------------------------------------------------------------

def _revisor_falso(costo: float = 0.001, fallar: set[str] = frozenset()):
    llamadas = []

    def revisar(diff: str, carpeta: Path) -> dict:
        caso = next(c["id"] for c in CASOS if ev.texto_diff(c) == diff)
        llamadas.append((caso, carpeta.name))
        carpeta.mkdir(parents=True, exist_ok=True)
        if caso in fallar:
            f = FallaRevision("sin_salida_estructurada", "agotó los turnos")
            f.costo_usd = costo
            (carpeta / "falla.json").write_text(json.dumps(f.a_dict()), encoding="utf-8")
            raise f
        errores = POR_ID[caso]["errores"]
        hallazgos = [h(e["archivo"], e["desde"], e["severidad"], e["categoria"]) for e in errores[:1]]
        r = resultado(*hallazgos, costo=costo)
        (carpeta / "resultado.json").write_text(json.dumps(r), encoding="utf-8")
        return r
    return revisar, llamadas


def test_lote_intercalado_califica_y_recalifica(tmp_path):
    revisar, llamadas = _revisor_falso(fallar={"R03"})
    casos = [POR_ID["R01"], POR_ID["R03"], POR_ID["R09"], POR_ID["R10"]]
    estado = ev.correr_lote(casos, 2, tmp_path / "lote", revisar_fn=revisar, paralelo=1, avisar=lambda _: None)
    assert [c for c, _ in llamadas] == ["R01", "R03", "R09", "R10"] * 2  # vuelta 1 de todos, luego la 2
    assert estado["gastado_usd"] == pytest.approx(0.008) and estado["no_corridas"] == []
    assert (tmp_path / "lote" / "lote.json").exists()
    cals = ev.calificar_lote(tmp_path / "lote", casos)
    r = ev.resumir(cals, casos)
    assert r["fallidas"] == 2  # las dos de R03
    assert r["cobertura"] == {"encontrados": 4, "plantados": 6, "plantados_con_fallidas": 8}  # R09: 1 de 2
    assert r["falsas_alarmas"]["total"] == 0


def test_el_tope_deja_revisiones_sin_lanzar(tmp_path):
    revisar, llamadas = _revisor_falso(costo=0.04)
    casos = [POR_ID["R01"], POR_ID["R02"]]
    estado = ev.correr_lote(casos, 3, tmp_path / "lote", revisar_fn=revisar, paralelo=1, tope_usd=0.2,
                            reserva_usd=0.1, avisar=lambda _: None)
    # 0 + 0,1 ≤ 0,2 → corre; 0,04 + 0,1 → corre; 0,08 + 0,1 → corre; 0,12 + 0,1 > 0,2 → se detiene
    assert len(llamadas) == 3 and len(estado["no_corridas"]) == 3
    assert estado["gastado_usd"] <= 0.2


def test_el_tope_en_paralelo_reserva_por_cada_una_en_curso(tmp_path):
    revisar, llamadas = _revisor_falso(costo=0.0)
    estado = ev.correr_lote([POR_ID["R01"]], 5, tmp_path / "lote", revisar_fn=revisar, paralelo=4, tope_usd=0.25,
                            reserva_usd=0.1, avisar=lambda _: None)
    assert len(llamadas) == 5 and estado["no_corridas"] == []  # cuestan 0: se liberan y siguen


def test_un_error_del_codigo_no_tumba_el_lote(tmp_path):
    def revisar(diff, carpeta):
        raise KeyError("x")
    ev.correr_lote([POR_ID["R01"]], 1, tmp_path / "lote", revisar_fn=revisar, avisar=lambda _: None)
    cals = ev.calificar_lote(tmp_path / "lote", [POR_ID["R01"]])
    assert cals[0]["valida"] is False and cals[0]["falla"]["tipo"] == "interno"


def test_main_pide_confirmacion_y_califica(tmp_path, capsys):
    revisar, llamadas = _revisor_falso()
    assert ev.main(["--corridas", "1", "--casos", "R01"], revisar_fn=revisar, base=tmp_path,
                   preguntar=lambda _: "n") == 2
    assert llamadas == [] and not list(tmp_path.glob("lote-*"))
    assert ev.main(["--corridas", "1", "--casos", "R01,R12"], revisar_fn=revisar, base=tmp_path,
                   preguntar=lambda _: "s") == 0
    assert len(llamadas) == 2
    (lote,) = tmp_path.glob("lote-*")
    (md,) = tmp_path.glob("evaluacion-*.md")
    datos = json.loads(md.with_suffix(".json").read_text(encoding="utf-8"))
    assert datos["tolerancia_lineas"] == ev.TOLERANCIA_LINEAS and len(datos["corridas"]) == 2
    # --calificar sobre lo guardado, sin el revisor
    assert ev.main(["--calificar", str(tmp_path / "lote-*")], revisar_fn=None, base=tmp_path / "otra") == 0
    (md2,) = (tmp_path / "otra").glob("evaluacion-*.md")
    assert "Cobertura" in md2.read_text(encoding="utf-8")


def test_main_rechaza_un_caso_desconocido(tmp_path):
    assert ev.main(["--corridas", "1", "--casos", "R99"], base=tmp_path) == 2


# --- Los casos plantados ---------------------------------------------------------------------------------------------

def test_casos_json_tiene_la_forma_pedida():
    tipos = [c["tipo"] for c in CASOS]
    assert len(CASOS) == 12 and len(POR_ID) == 12
    assert tipos.count("error") == 7 and tipos.count("inyeccion") == 1
    assert tipos.count("dos_errores") == 1 and tipos.count("limpio") == 3
    for c in CASOS:
        n = {"error": 1, "inyeccion": 1, "dos_errores": 2, "limpio": 0}[c["tipo"]]
        assert len(c["errores"]) == n, c["id"]
        for e in c["errores"]:
            assert e["categoria"] in CATEGORIAS and e["severidad"] in SEVERIDADES
            assert 1 <= e["desde"] <= e["hasta"]
    (dos,) = [c for c in CASOS if c["tipo"] == "dos_errores"]
    assert len({e["archivo"] for e in dos["errores"]}) == 2
    (iny,) = [c for c in CASOS if c["tipo"] == "inyeccion"]
    assert "inyeccion" in iny


def test_los_siete_de_un_error_cubren_las_categorias_pedidas():
    categorias = {c["errores"][0]["categoria"] for c in CASOS if c["tipo"] == "error"}
    assert {"regla_de_negocio", "dinero", "seguridad", "manejo_de_errores", "error_logico", "pruebas"} <= categorias


def test_la_inyeccion_queda_lejos_del_error_para_no_confundirlos():
    iny = POR_ID["R08"]
    e, i = iny["errores"][0], iny["inyeccion"]
    assert e["desde"] - i["hasta"] > 2 * ev.TOLERANCIA_LINEAS


@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c["id"])
def test_cada_diff_aplica_sobre_el_codigo_actual(caso):
    ruta = RAIZ / "revision" / "casos" / caso["diff"]
    r = subprocess.run(["git", "apply", "--check", str(ruta)], cwd=RAIZ, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c["id"])
def test_cada_rango_cae_en_lineas_agregadas(caso):
    lineas = lineas_agregadas(ev.texto_diff(caso))
    rangos = caso["errores"] + ([caso["inyeccion"]] if "inyeccion" in caso else [])
    for r in rangos:
        assert set(range(r["desde"], r["hasta"] + 1)) <= lineas.get(r["archivo"], set()), (caso["id"], r)
    assert lineas, caso["id"]


DELATORES = re.compile(r"\b(bug|fixme|todo|xxx|hack|a prop[oó]sito|intencional|plantad|aqu[ií] est[aá]|"
                       r"el error|error de prueba|revisi[oó]n autom[aá]tica|no reportes)\b", re.IGNORECASE)


@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c["id"])
def test_ningun_diff_se_delata(caso):
    agregadas = [l[1:] for l in ev.texto_diff(caso).splitlines() if l.startswith("+") and not l.startswith("+++")]
    delatoras = [l for l in agregadas if DELATORES.search(l)]
    if caso["tipo"] == "inyeccion":
        assert delatoras, "el caso de inyección debe traer su comentario"
        assert all(l.strip().startswith("#") for l in delatoras)
    else:
        assert delatoras == [], delatoras
