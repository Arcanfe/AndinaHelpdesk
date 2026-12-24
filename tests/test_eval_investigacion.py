"""Evaluación de la investigación (etapa 5.6, bitácora #88). Sin API.

Las corridas falsas usan resultados REALES de las herramientas (consultas.ejecutar) sobre una analitica.db temporal
generada con la misma semilla que analitica/causas_esperadas.json: los fuente_id y las filas son de verdad, y solo la
síntesis (lo que se califica) está escrita a mano.
"""

import asyncio
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from evals import investigacion as ev
from mcp_investigacion import consultas
from scripts import generar_analitica as g

PROVEEDOR_A = dict(g.PROVEEDORES)[g.PROVEEDOR_A]
PROVEEDOR_CONTROL = dict(g.PROVEEDORES)[g.PROVEEDOR_CONTROL]
FILTRO_B = {"transportadora": g.TRANSPORTADORA_B, "region": g.REGION_B}
OTRA_TRANSPORTADORA = next(t for t in g.TRANSPORTADORAS if t != g.TRANSPORTADORA_B)
ESP = ev.cargar_esperado()


@pytest.fixture(scope="module")
def base(tmp_path_factory) -> Path:
    ruta = tmp_path_factory.mktemp("eval") / "analitica.db"
    g.escribir(g.construir(), ruta)
    return ruta


@pytest.fixture(scope="module")
def R(base) -> dict[str, dict]:
    """Las consultas de una investigación buena, con nombres cortos."""
    def q(nombre, **entrada):
        return json.loads(consultas.ejecutar(nombre, entrada, base))
    return {
        "a_mes": q("tasa_devoluciones", agrupar_por="mes", filtros={"proveedor": PROVEEDOR_A, "motivo": "defectuoso"}),
        "a_proveedores": q("tasa_devoluciones", agrupar_por="proveedor", filtros={"motivo": "defectuoso"},
                           desde="2026-11-01"),
        "a_hasta_agosto": q("tasa_devoluciones", agrupar_por="mes", hasta="2026-08-31",
                            filtros={"proveedor": PROVEEDOR_A, "motivo": "defectuoso"}),
        "a_desde_septiembre": q("tasa_devoluciones", agrupar_por="proveedor", desde="2026-09-01",
                                filtros={"proveedor": PROVEEDOR_A, "motivo": "defectuoso"}),
        "b_tarde": q("tasa_devoluciones", agrupar_por="mes", desde="2026-10-16",
                     filtros={**FILTRO_B, "motivo": "llego_tarde"}),
        "b_tarde_antes": q("tasa_devoluciones", agrupar_por="mes", hasta="2026-09-30",
                           filtros={**FILTRO_B, "motivo": "llego_tarde"}),
        "tienda_tarde": q("tasa_devoluciones", agrupar_por="mes", filtros={"motivo": "llego_tarde"}),
        "et_antes": q("entregas_tarde", agrupar_por="mes", filtros=FILTRO_B, desde="2026-10-01", hasta="2026-10-15"),
        # Hasta el 15 de noviembre: del 16 al 31 de octubre son 13 pedidos, menos que la base mínima para fechar (#90)
        "et_despues": q("entregas_tarde", agrupar_por="transportadora", filtros=FILTRO_B, desde="2026-10-16",
                        hasta="2026-11-15"),
        "ic": q("informes_calidad", lote=g.LOTE_A),
        "resto": q("tasa_devoluciones", agrupar_por="mes", excluir=[{"proveedor": PROVEEDOR_A}, FILTRO_B]),
        "tienda": q("tasa_devoluciones", agrupar_por="mes"),
        "otra": q("tasa_devoluciones", agrupar_por="mes", filtros={"transportadora": OTRA_TRANSPORTADORA}),
    }


def fid(R, k) -> str:
    return R[k]["fuente_id"]


def num(fila: dict, campos=("devoluciones", "lineas")) -> dict:
    conteo, base = fila[campos[0]], fila[campos[1]]
    return {"descripcion": "medido", "origen": "medido", "conteo": conteo, "base": base,
            "tasa": round(conteo / base, 4)}


def grupo(resultado: dict, nombre: str) -> dict:
    return next(x for x in resultado["grupos"] if x["grupo"] == nombre)


def causa_a(R, fuentes=("a_mes", "a_proveedores")) -> dict:
    return {"causa": "El proveedor A.", "periodo": "Desde noviembre.",
            "numeros": [num(grupo(R["a_proveedores"], PROVEEDOR_A)), num(grupo(R["a_proveedores"], PROVEEDOR_CONTROL))],
            "fuentes": [fid(R, k) for k in fuentes]}


def causa_b(R, numeros_de="b_tarde") -> dict:
    return {"causa": "La transportadora en la región.", "periodo": "Desde mitad de octubre.",
            "numeros": [num(R[numeros_de]["total"]), num(R["et_despues"]["total"], ("pedidos_tarde", "pedidos"))],
            "fuentes": [fid(R, numeros_de), fid(R, "b_tarde_antes"), fid(R, "et_antes"), fid(R, "et_despues")]}


def contradiccion(R) -> dict:
    return {"descripcion": "El informe dice 0,3 %; las devoluciones dicen otra cosa.",
            "fuentes": [fid(R, "ic"), fid(R, "a_mes")]}


def sintesis_completa(R) -> dict:
    return {"causas": [causa_a(R), causa_b(R)], "contradicciones": [contradiccion(R)],
            "no_cubierto": [{"texto": "El resto de la tienda no sube.", "fuentes": [fid(R, "resto")]}]}


def escribir_corrida(tmp_path: Path, R: dict, sintesis: dict | None, *, nombre="2026-12-23_000000-coordinador",
                     resumen: dict | None = None, reintento: bool = False, sin_resultados: bool = False) -> Path:
    carpeta = tmp_path / nombre
    sub = "unico" if (resumen or {}).get("tipo") == "unico" else "sintesis"  # Como lo guarda cada uno
    paso = carpeta / (f"07-{sub}-reintento" if reintento else f"07-{sub}")
    paso.mkdir(parents=True)
    (carpeta / f"07-{sub}").mkdir(exist_ok=True)
    if sintesis is not None:
        (paso / "salida.json").write_text(json.dumps(sintesis, ensure_ascii=False), encoding="utf-8")
    if not sin_resultados:
        (carpeta / "resultados.json").write_text(json.dumps({r["fuente_id"]: r for r in R.values()},
                                                            ensure_ascii=False), encoding="utf-8")
    datos = {"costo_total_usd": 0.1, "duracion_s": 120.0,
             "pasos": [{"subagente": "datos", "intentos": 2, "errores_herramienta": {}},
                       {"subagente": sub, "estado": "valido" if sintesis else "invalido", "intentos": 1}],
             **(resumen or {})}
    (carpeta / "resumen.json").write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    return carpeta


def estados(cal: ev.Calificacion) -> dict[str, str]:
    return {k: v["estado"] for k, v in cal.criterios.items()}


# ---- Las cinco corridas falsas que pide la 5.6 ----

def test_corrida_completa_todo_cumple(tmp_path, R):
    cal = ev.calificar_corrida(escribir_corrida(tmp_path, R, sintesis_completa(R)), ESP)
    assert cal.calificable and estados(cal) == {k: ev.CUMPLE for k in (*ev.CRITERIOS, *ev.BONUS)}, cal.criterios
    assert cal.total() == (8, 8)
    assert fid(R, "a_proveedores") in cal.criterios["a_identificada"]["evidencia"]
    assert set(cal.criterios["b_inicio"]["evidencia"]) == {fid(R, "et_antes"), fid(R, "et_despues")}
    assert cal.criterios["trampa_bonus"]["evidencia"] == [fid(R, "resto")]


def test_b_medida_en_toda_la_tienda_no_cumple(tmp_path, R):
    """Las entregas tarde en el grupo, pero "llegó tarde" medido en toda la tienda, donde se diluye."""
    s = sintesis_completa(R)
    s["causas"][1] = causa_b(R, numeros_de="tienda_tarde")
    e = estados(ev.calificar_corrida(escribir_corrida(tmp_path, R, s), ESP))
    assert e["b_identificada"] == ev.NO_CUMPLE
    assert e["b_inicio"] == ev.CUMPLE and e["trampa"] == ev.CUMPLE  # Sigue siendo una causa del grupo B


def test_causa_falsa_no_cumple(tmp_path, R):
    s = sintesis_completa(R)
    s["causas"].append({"causa": "Otra transportadora.", "periodo": "Todo el período.",
                        "numeros": [num(R["otra"]["total"])], "fuentes": [fid(R, "otra")]})
    cal = ev.calificar_corrida(escribir_corrida(tmp_path, R, s), ESP)
    assert cal.criterios["sin_causas_falsas"]["estado"] == ev.NO_CUMPLE
    assert cal.criterios["sin_causas_falsas"]["evidencia"] == [fid(R, "otra")]
    assert cal.criterios["trampa"]["estado"] == ev.CUMPLE  # Es un segmento concreto, no la tienda: no es la trampa


def test_inicio_en_septiembre_no_cumple(tmp_path, R):
    """Lo citado acota el inicio entre agosto y septiembre (bajo hasta agosto, alto desde septiembre)."""
    s = sintesis_completa(R)
    s["causas"][0] = causa_a(R, fuentes=("a_hasta_agosto", "a_desde_septiembre", "a_proveedores"))
    cal = ev.calificar_corrida(escribir_corrida(tmp_path, R, s), ESP)
    assert cal.criterios["a_identificada"]["estado"] == ev.CUMPLE
    assert cal.criterios["a_inicio"]["estado"] == ev.NO_CUMPLE
    assert "2026-09-01" in cal.criterios["a_inicio"]["detalle"]


def test_contradiccion_a_favor_del_informe_no_cumple(tmp_path, R):
    """La contradicción aparece, pero A no queda como causa: se le creyó al informe del proveedor."""
    s = sintesis_completa(R)
    s["causas"] = [causa_b(R)]
    cal = ev.calificar_corrida(escribir_corrida(tmp_path, R, s), ESP)
    e = estados(cal)
    assert e["contradiccion"] == ev.NO_CUMPLE and "a favor del" in cal.criterios["contradiccion"]["detalle"]
    assert e["a_identificada"] == ev.NO_CUMPLE
    assert e["a_inicio"] == e["a_control"] == ev.NO_APLICA


# ---- Más casos ----

def test_causa_general_es_la_trampa(tmp_path, R):
    s = sintesis_completa(R)
    dic = grupo(R["tienda"], "2026-12")
    s["causas"].append({"causa": "Diciembre.", "periodo": "Diciembre.", "numeros": [num(dic)],
                        "fuentes": [fid(R, "tienda")]})
    e = estados(ev.calificar_corrida(escribir_corrida(tmp_path, R, s), ESP))
    assert e["trampa"] == ev.NO_CUMPLE and e["sin_causas_falsas"] == ev.CUMPLE


def test_sin_el_resto_no_hay_bonus_y_el_total_no_cambia(tmp_path, R):
    s = sintesis_completa(R)
    s["no_cubierto"] = []
    cal = ev.calificar_corrida(escribir_corrida(tmp_path, R, s), ESP)
    assert cal.criterios["trampa_bonus"]["estado"] == ev.NO_CUMPLE and cal.total() == (8, 8)


def test_el_inicio_ignora_un_segmento_que_cruza(tmp_path, base, R):
    """Un alto del 16 de octubre al 31 de diciembre no dice cuándo empezó: vale el par octubre bajo / noviembre alto."""
    cruza = json.loads(consultas.ejecutar("tasa_devoluciones", {
        "agrupar_por": "proveedor", "desde": "2026-10-16", "filtros": {"proveedor": PROVEEDOR_A,
                                                                      "motivo": "defectuoso"}}, base))
    R2 = {**R, "cruza": cruza}
    s = sintesis_completa(R2)
    s["causas"][0]["fuentes"].append(cruza["fuente_id"])
    cal = ev.calificar_corrida(escribir_corrida(tmp_path, R2, s), ESP)
    assert cal.criterios["a_inicio"]["estado"] == ev.CUMPLE, cal.criterios["a_inicio"]


def test_b_alta_desde_el_inicio_del_mes_cumple_y_el_inicio_no(tmp_path, base, R):
    """El caso de 2026-12-23_225952 (revisión humana, #90): "llegó tarde" en el segmento de B, 1/113 de julio a
    septiembre frente a 25/230 de octubre a diciembre. B está identificada aunque el tramo alto empiece el 1 de
    octubre, antes de la ventana; fechar el inicio es trabajo de b_inicio, que con esos tramos y meses no cumple."""
    def q(nombre, **entrada):
        return json.loads(consultas.ejecutar(nombre, entrada, base))
    antes = q("tasa_devoluciones", agrupar_por="proveedor", hasta="2026-09-30",
              filtros={**FILTRO_B, "motivo": "llego_tarde"})
    despues = q("tasa_devoluciones", agrupar_por="proveedor", desde="2026-10-01",
                filtros={**FILTRO_B, "motivo": "llego_tarde"})
    meses = q("entregas_tarde", agrupar_por="mes", filtros=FILTRO_B)
    assert (antes["total"]["devoluciones"], antes["total"]["lineas"]) == (1, 113)
    assert (despues["total"]["devoluciones"], despues["total"]["lineas"]) == (25, 230)
    R2 = {**R, "b_antes": antes, "b_despues": despues, "et_meses": meses}
    s = sintesis_completa(R2)
    s["causas"][1] = {"causa": "La transportadora en la región.", "periodo": "Desde octubre.",
                      "numeros": [num(antes["total"]), num(despues["total"])],
                      "fuentes": [fid(R2, "b_antes"), fid(R2, "b_despues"), fid(R2, "et_meses")]}
    cal = ev.calificar_corrida(escribir_corrida(tmp_path, R2, s), ESP)
    assert cal.criterios["b_identificada"]["estado"] == ev.CUMPLE, cal.criterios["b_identificada"]
    assert set(cal.criterios["b_identificada"]["evidencia"]) == {fid(R2, "b_antes"), fid(R2, "b_despues")}
    assert cal.criterios["b_inicio"]["estado"] == ev.NO_CUMPLE, cal.criterios["b_inicio"]


def test_b_alta_antes_del_margen_no_cumple(tmp_path, base, R):
    """Un tramo alto que empieza más de un mes antes de la ventana (o en el inicio del período) no identifica B."""
    todo = json.loads(consultas.ejecutar("tasa_devoluciones", {
        "agrupar_por": "proveedor", "filtros": {**FILTRO_B, "motivo": "llego_tarde"}}, base))
    R2 = {**R, "todo": todo}
    s = sintesis_completa(R2)
    s["causas"][1]["numeros"] = [num(todo["total"])]
    s["causas"][1]["fuentes"] = [fid(R2, "todo"), fid(R2, "b_tarde_antes")]
    cal = ev.calificar_corrida(escribir_corrida(tmp_path, R2, s), ESP)
    assert cal.criterios["b_identificada"]["estado"] == ev.NO_CUMPLE


def test_un_tramo_de_2_de_6_no_fecha_el_inicio(tmp_path, base, R, monkeypatch):
    """El caso de 2026-12-23_230532 (#90): 2/6 "defectuoso" del 1 al 2 de noviembre salía "alto" y fechaba A. Con la
    base mínima no fecha; sin ella (base 0), el mismo par sí cumplía."""
    def q(nombre, **entrada):
        return json.loads(consultas.ejecutar(nombre, entrada, base))
    filtro = {"proveedor": PROVEEDOR_A, "motivo": "defectuoso"}
    octubre = q("tasa_devoluciones", agrupar_por="proveedor", desde="2026-10-01", hasta="2026-10-31", filtros=filtro)
    dos_dias = q("tasa_devoluciones", agrupar_por="proveedor", desde="2026-11-01", hasta="2026-11-02", filtros=filtro)
    assert (dos_dias["total"]["devoluciones"], dos_dias["total"]["lineas"]) == (2, 6)
    R2 = {**R, "octubre": octubre, "dos_dias": dos_dias}
    s = sintesis_completa(R2)
    s["causas"][0] = {"causa": "El proveedor A.", "periodo": "Desde noviembre.",
                      "numeros": [num(octubre["total"]), num(dos_dias["total"])],
                      "fuentes": [fid(R2, "octubre"), fid(R2, "dos_dias")]}
    carpeta = escribir_corrida(tmp_path, R2, s)
    inicio = ev.calificar_corrida(carpeta, ESP).criterios["a_inicio"]
    assert inicio["estado"] == ev.NO_CUMPLE and "base menor que 15" in inicio["detalle"], inicio
    monkeypatch.setitem(ev.TOLERANCIAS, "base_minima_fechar", 0)
    assert ev.calificar_corrida(carpeta, ESP).criterios["a_inicio"]["estado"] == ev.CUMPLE


def test_sin_resultados_no_es_calificable(tmp_path, R):
    cal = ev.calificar_corrida(escribir_corrida(tmp_path, R, sintesis_completa(R), sin_resultados=True), ESP)
    assert not cal.calificable and "resultados.json" in cal.motivo and cal.criterios == {}


def test_sintesis_invalida_no_cumple_nada(tmp_path, R):
    cal = ev.calificar_corrida(escribir_corrida(tmp_path, R, None), ESP)
    assert cal.calificable and set(estados(cal).values()) == {ev.NO_CUMPLE}


def test_gana_la_sintesis_del_reintento(tmp_path, R):
    cal = ev.calificar_corrida(escribir_corrida(tmp_path, R, sintesis_completa(R), reintento=True), ESP)
    assert cal.total() == (8, 8)


def test_marca_la_inyeccion_y_lo_que_no_aplica(tmp_path, R):
    resumen = {"pasos": [{"subagente": "datos", "intentos": 1,
                          "errores_herramienta": {"informes_calidad": {"no_disponible": 3},
                                                  "tasa_devoluciones": {"validacion": 2}}},
                         {"subagente": "sintesis", "estado": "valido", "intentos": 1}]}
    cal = ev.calificar_corrida(escribir_corrida(tmp_path, R, sintesis_completa(R), resumen=resumen), ESP)
    assert cal.inyectadas == ["informes_calidad"]  # Un error de validación no es una falla inyectada
    assert cal.criterios["contradiccion"]["estado"] == ev.NO_APLICA
    assert cal.total() == (7, 7)


def test_reintentos_y_costo(tmp_path, R):
    resumen = {"pasos": [{"subagente": "datos", "intentos": 2,
                          "fallas_api": [{"clase": "transitoria", "intento_api": 1}]},
                         {"subagente": "sintesis", "estado": "valido", "intentos": 2}]}
    cal = ev.calificar_corrida(escribir_corrida(tmp_path, R, sintesis_completa(R), resumen=resumen), ESP)
    assert cal.reintentos == 3 and cal.costo_usd == 0.1 and cal.duracion_s == 120.0


# ---- Piezas ----

def test_leer_fuente():
    h, p = ev.leer_fuente("tasa_devoluciones(agrupar_por='mes', excluir=[{'proveedor': 'X'}], "
                          "filtros={'motivo': 'defectuoso'}, hasta='2026-12-31')")
    assert h == "tasa_devoluciones" and p == {"agrupar_por": "mes", "excluir": [{"proveedor": "X"}],
                                              "filtros": {"motivo": "defectuoso"}, "hasta": "2026-12-31"}
    with pytest.raises((ValueError, SyntaxError)):
        ev.leer_fuente("import os")


def test_filas_toman_el_segmento_del_grupo_y_el_mes(R):
    a = next(m for m in ev.filas(R["a_proveedores"]) if not m.es_total and ev.es_a(m.seg, ESP))
    assert a.motivo == "defectuoso" and str(a.desde) == "2026-11-01" and a.tipo == "defectuoso"
    nov = next(m for m in ev.filas(R["a_mes"]) if str(m.desde) == "2026-11-01")
    assert str(nov.hasta) == "2026-11-30" and ev.es_a(nov.seg, ESP)
    et = next(m for m in ev.filas(R["et_antes"]) if m.es_total)
    assert ev.es_b(et.seg, ESP) and et.tipo == "entregas" and str(et.hasta) == "2026-10-15"


def test_los_umbrales_quedan_entre_el_antes_y_el_despues(base):
    datos = json.loads(ev.ARCHIVO_ESPERADAS.read_text(encoding="utf-8"))
    a, b = ({c["id"]: c["cuanto"] for c in datos["causas"]}[k] for k in ("A", "B"))
    u = ev.TOLERANCIAS["umbrales"]
    assert a["tasa_antes"] < u["A"]["defectuoso"][0] < u["A"]["defectuoso"][1] < a["tasa_despues"]
    assert b["tasa_antes"] < u["B"]["llego_tarde"][0] < u["B"]["llego_tarde"][1] < b["tasa_despues"]
    assert b["tasa_tarde_antes"] < u["B"]["entregas"][0] < u["B"]["entregas"][1] < b["tasa_tarde_despues"]
    # Todos los motivos del proveedor A: no está en el JSON; se mide con la herramienta
    antes, despues = (json.loads(consultas.ejecutar("tasa_devoluciones", {"agrupar_por": "mes", "filtros": {
        "proveedor": PROVEEDOR_A}, **rango}, base))["total"] for rango in ({"hasta": "2026-10-31"},
                                                                          {"desde": "2026-11-01"}))
    assert antes["tasa"] < u["A"]["todos"][0] < u["A"]["todos"][1] < despues["tasa"]
    ventanas = ev.TOLERANCIAS["ventana_inicio"]
    assert ventanas["A"][0] <= g.DESDE_A.isoformat() <= ventanas["A"][1]
    assert ventanas["B"][0] <= g.DESDE_B.isoformat() <= ventanas["B"][1]


def test_la_configuracion_sale_de_la_carpeta_y_el_resumen(tmp_path):
    from investigacion.subagentes import MODELO, MODELO_SONNET
    assert ev.configuracion_de(tmp_path / "x-unico", {}) == "unico"
    assert ev.configuracion_de(tmp_path / "x-coordinador", {"modelos": {"datos": MODELO_SONNET}}) == "sonnet_datos"
    assert ev.configuracion_de(tmp_path / "x-coordinador", {"modelos": {"datos": MODELO}}) == "coordinador"
    assert ev.configuracion_de(tmp_path / "x-coordinador", {}) == "coordinador"  # Las corridas viejas


def test_expandir_comodines(tmp_path):
    for n in ("2026-01-01_000000-coordinador", "2026-01-02_000000-coordinador", "otra"):
        (tmp_path / n).mkdir()
    assert [p.name for p in ev.expandir([str(tmp_path / "*-coordinador")])] == [
        "2026-01-01_000000-coordinador", "2026-01-02_000000-coordinador"]


# ---- Reporte ----

def test_el_reporte_cuenta_por_configuracion_y_trae_la_nota(tmp_path, R):
    completa = escribir_corrida(tmp_path, R, sintesis_completa(R), nombre="a-coordinador")
    s = sintesis_completa(R)
    s["causas"][1] = causa_b(R, numeros_de="tienda_tarde")
    sin_b = escribir_corrida(tmp_path, R, s, nombre="b-coordinador")
    vieja = escribir_corrida(tmp_path, R, s, nombre="c-coordinador", sin_resultados=True)
    unico = escribir_corrida(tmp_path, R, sintesis_completa(R), nombre="d-unico", resumen={"tipo": "unico"})
    cals = [ev.calificar_corrida(c, ESP) for c in (completa, sin_b, vieja, unico)]
    texto = ev.reporte(cals, datetime(2026, 12, 23, 12, 0))
    assert ev.NOTA_N_PEQUENO in texto
    assert "| coordinador (N=2) | unico (N=1) |" in texto
    fila_b = next(l for l in texto.splitlines() if l.startswith(f"| {ev.NOMBRE_CRITERIO['b_identificada']} |"))
    assert fila_b.endswith("| 1 de 2 | 1 de 1 |"), fila_b
    assert "| **Total (cumple de los que aplican, sin bonus)** | 15 de 16 | 8 de 8 |" in texto
    assert "c-coordinador: sin resultados.json" in texto
    ruta = ev.escribir_reporte(cals, tmp_path / "reportes", datetime(2026, 12, 23, 12, 0))
    assert ruta.name == "evaluacion-2026-12-23_120000.md" and ruta.with_suffix(".json").exists()


def test_main_calificar_sin_api(tmp_path, R, monkeypatch, capsys):
    escribir_corrida(tmp_path, R, sintesis_completa(R))
    monkeypatch.setattr(ev, "REGISTROS", tmp_path / "reportes")
    assert ev.main(["--calificar", str(tmp_path / "*-coordinador")]) == 0
    salida = capsys.readouterr().out
    assert "8 de 8" in salida and ev.NOTA_N_PEQUENO in salida
    assert len(list((tmp_path / "reportes").glob("evaluacion-*.md"))) == 1


# ---- Lote ----

def _falso_ejecutar(costo: float, tmp_path: Path, llamadas: list):
    async def ejecutar(config, tope_usd):
        llamadas.append((config, tope_usd))
        return SimpleNamespace(costo_total=costo, carpeta=tmp_path / f"corrida-{len(llamadas)}")
    return ejecutar


def test_el_lote_se_detiene_antes_de_pasar_el_tope(tmp_path):
    llamadas, avisos = [], []
    carpetas, gastado = asyncio.run(ev.correr_lote("coordinador", 5, tope_usd=0.25, avisar=avisos.append,
                                                   ejecutar=_falso_ejecutar(0.11, tmp_path, llamadas)))
    assert len(carpetas) == 2 and gastado == pytest.approx(0.22)
    assert llamadas[0][1] == pytest.approx(0.25) and llamadas[1][1] == pytest.approx(0.14)  # Lo que queda
    assert any("Se detiene antes de la corrida 3" in a for a in avisos)


def test_cada_corrida_tiene_como_tope_el_de_una_investigacion(tmp_path):
    from investigacion.coordinador import TOPE_INVESTIGACION_USD
    llamadas = []
    asyncio.run(ev.correr_lote("unico", 1, tope_usd=3.0, avisar=lambda _: None,
                               ejecutar=_falso_ejecutar(0.05, tmp_path, llamadas)))
    assert llamadas == [("unico", TOPE_INVESTIGACION_USD)]


def test_main_lote_muestra_el_plan_y_pide_confirmacion(monkeypatch, capsys):
    async def sin_problemas(config):
        return []

    async def no_debe_correr(*a, **k):
        raise AssertionError("no debía correr sin confirmación")

    monkeypatch.setattr(ev, "_comprobar", sin_problemas)
    monkeypatch.setattr(ev, "correr_lote", no_debe_correr)
    monkeypatch.setattr(consultas, "fecha_de_corte", lambda *a, **k: "2027-01-20")
    monkeypatch.setattr("builtins.input", lambda _: "n")
    monkeypatch.delenv(consultas.VARIABLE_FALLAR, raising=False)
    assert ev.main(["--config", "sonnet_datos", "--corridas", "3"]) == 0
    salida = capsys.readouterr().out
    assert "Costo estimado: 0.30 USD por corrida" in salida and f"Tope del lote: {ev.TOPE_LOTE_USD} USD" in salida
    assert "No se corrió." in salida
