"""Cada número sale de su fuente (etapa 5.4, bitácora #83). Sin API: resultados falsos con la forma real.

Investigadores: cada número medido, tal cual, en un grupo o en el total de una de sus fuentes. Síntesis: igual a un
número de los hallazgos o en los resultados de sus fuentes. Redacción: cada "X de Y" en los resultados de los [ID] de su
oración o viñeta. Los declarados no se verifican así.
"""

import json

import pytest

from investigacion import salidas as s
from investigacion.probar import ARCHIVO_RESULTADOS, Corrida, _guardar, recoger
from investigacion.salidas import ErrorSalidaSubagente, validar
from mcp_investigacion.consultas import fuente_id

# ---- Resultados falsos, con la forma de las herramientas ----

F_MES = fuente_id("tasa_devoluciones(agrupar_por='mes')")
F_RANGO = fuente_id("tasa_devoluciones(desde='2026-07-01', hasta='2026-10-31')")
F_ENTREGAS = fuente_id("entregas_tarde(agrupar_por='transportadora')")
F_INFORMES = fuente_id("informes_calidad()")
F_CONTAR = fuente_id("contar_tickets(agrupar_por='mes')")
F_BUSCAR = fuente_id("buscar_tickets(texto='tarde')")

# Julio a octubre por mes: las filas suman 168/2558; ninguna fila ni el total valen 172/2558
MESES = [("2026-07", 40, 600), ("2026-08", 50, 650), ("2026-09", 38, 658), ("2026-10", 40, 650),
         ("2026-11", 153, 1546)]
RESULTADOS = {
    F_MES: {"fuente_id": F_MES, "fuente": "tasa_devoluciones(agrupar_por='mes')",
            "grupos": [{"grupo": m, "lineas": l, "devoluciones": d, "tasa": round(d / l, 4)} for m, d, l in MESES],
            "total": {"lineas": 4104, "devoluciones": 321, "tasa": 0.0782}},
    F_RANGO: {"fuente_id": F_RANGO, "fuente": "tasa_devoluciones(…)", "grupos": [],
              "total": {"lineas": 2558, "devoluciones": 168, "tasa": 0.0657}},
    F_ENTREGAS: {"fuente_id": F_ENTREGAS, "fuente": "entregas_tarde(…)",
                 "grupos": [{"grupo": "Ceiba", "pedidos": 414, "pedidos_tarde": 8, "tasa_tarde": 0.0193,
                             "dias_retraso_promedio": 5.1}],
                 "total": {"pedidos": 1200, "pedidos_tarde": 20, "tasa_tarde": 0.0167}},
    F_INFORMES: {"fuente_id": F_INFORMES, "fuente": "informes_calidad()", "total": 8, "informes": []},
    F_CONTAR: {"fuente_id": F_CONTAR, "fuente": "contar_tickets(agrupar_por='mes')",
               "grupos": [{"grupo": "2026-11", "tickets": 7}, {"grupo": "2026-12", "tickets": 13}],
               "total": {"tickets": 20}, "unidad": "un conteo, no una tasa"},
    F_BUSCAR: {"fuente_id": F_BUSCAR, "fuente": "buscar_tickets(texto='tarde')", "total": 31, "devueltos": 20,
               "tickets": []},
}
VISTAS = set(RESULTADOS)


def _numero(conteo, base, origen="medido", descripcion="devoluciones de julio a octubre"):
    tasa = round(conteo / base, 4) if (base and conteo is not None) else None
    return {"descripcion": descripcion, "origen": origen, "conteo": conteo, "base": base, "tasa": tasa}


def _salida(*hallazgos) -> str:
    return json.dumps({"hallazgos": [{"afirmacion": "Algo.", "numeros": numeros, "fuentes": fuentes}
                                     for numeros, fuentes in hallazgos], "no_cubierto": []})


def _datos(numeros, fuentes):
    return validar("datos", _salida((numeros, fuentes)), fuentes_vistas=VISTAS, resultados=RESULTADOS)


def _fallas(subagente, texto, **kw) -> list[str]:
    with pytest.raises(ErrorSalidaSubagente) as e:
        validar(subagente, texto, **kw)
    return e.value.fallas


# ---- pares_de ----

def test_pares_de_cada_herramienta():
    pares, conteos = s.pares_de(RESULTADOS[F_MES])
    assert (40, 600) in pares and (321, 4104) in pares and (168, 2558) not in pares
    assert s.pares_de(RESULTADOS[F_ENTREGAS])[0] == {(8, 414), (20, 1200)}
    pares, conteos = s.pares_de(RESULTADOS[F_CONTAR])
    assert pares == {(7, 20), (13, 20), (20, 20)} and conteos == {7, 13, 20}
    pares, conteos = s.pares_de(RESULTADOS[F_BUSCAR])
    assert conteos == {31, 20} and pares == {(31, 31), (20, 31)}
    assert s.pares_de(RESULTADOS[F_INFORMES]) == (set(), {8})


# ---- Investigadores ----

def test_suma_a_mano_rechazada():
    """172/2558: las filas de la consulta citada suman otra cosa, y no hay ni fila ni total así."""
    fallas = _fallas("datos", _salida(([_numero(172, 2558)], [F_MES])), fuentes_vistas=VISTAS, resultados=RESULTADOS)
    assert len(fallas) == 1
    assert "hallazgos[0].numeros[0]" in fallas[0] and "172/2558" in fallas[0] and F_MES in fallas[0]
    assert "consulta ese rango y usa su total" in fallas[0]


def test_la_suma_bien_hecha_a_mano_tampoco_vale_sin_su_consulta():
    """168/2558 es la suma correcta de las filas, pero ningún resultado citado la trae: hay que consultar el rango."""
    with pytest.raises(ErrorSalidaSubagente):
        _datos([_numero(168, 2558)], [F_MES])


def test_numero_correcto_en_el_total_o_en_una_fila():
    assert _datos([_numero(168, 2558)], [F_RANGO])  # El total de la consulta del rango
    assert _datos([_numero(153, 1546, descripcion="noviembre")], [F_MES])  # Una fila
    assert _datos([_numero(321, 4104)], [F_MES])  # El total
    assert _datos([_numero(8, 414, descripcion="tarde en Ceiba")], [F_ENTREGAS])  # entregas_tarde
    assert _datos([_numero(600, None, descripcion="líneas de julio")], [F_MES])  # Un total sin base (#73)


def test_cita_que_no_respalda():
    """40/600 existe, pero en F_MES; el hallazgo cita la consulta del rango, que no lo trae."""
    fallas = _fallas("datos", _salida(([_numero(40, 600)], [F_RANGO])), fuentes_vistas=VISTAS,
                     resultados=RESULTADOS)
    assert len(fallas) == 1 and F_RANGO in fallas[0] and F_MES not in fallas[0]
    assert _datos([_numero(40, 600)], [F_RANGO, F_MES])  # Citando también la fuente que lo trae, pasa


def test_la_base_tambien_cuenta():
    with pytest.raises(ErrorSalidaSubagente):
        _datos([_numero(50, 600)], [F_MES])  # 50 y 600 existen, pero no en la misma fila


def test_un_declarado_no_se_verifica():
    declarado = {"descripcion": "falla según el informe", "origen": "declarado", "conteo": None, "base": None,
                 "tasa": 0.003}
    assert _datos([declarado], [F_INFORMES])


def test_cada_falla_por_numero_y_junto_a_las_de_formato():
    texto = _salida(([_numero(172, 2558), _numero(40, 600)], [F_MES]), ([_numero(9, 99)], ["TD-00000000"]))
    fallas = _fallas("datos", texto, fuentes_vistas=VISTAS, resultados=RESULTADOS)
    assert any("hallazgos[0].numeros[0]" in f for f in fallas)
    assert not any("hallazgos[0].numeros[1]" in f for f in fallas)
    assert any("TD-00000000" in f and "numeros" not in f for f in fallas)  # La de formato (fuente no vista)
    assert any("hallazgos[1].numeros[0]" in f for f in fallas)


def test_sin_resultados_no_se_verifican_los_numeros():
    """Compatibilidad: las pruebas de formato llaman a validar sin resultados."""
    assert validar("datos", _salida(([_numero(172, 2558)], [F_MES])), fuentes_vistas=VISTAS)


# ---- Tickets ----

def _tickets(numeros, fuentes):
    return validar("tickets", _salida((numeros, fuentes)), fuentes_vistas=VISTAS, resultados=RESULTADOS)


def test_conteo_de_tickets():
    assert _tickets([_numero(7, None, descripcion="tickets de noviembre")], [F_CONTAR])
    assert _tickets([_numero(7, 20, descripcion="tickets de noviembre del total")], [F_CONTAR])
    with pytest.raises(ErrorSalidaSubagente):
        _tickets([_numero(7, 13, descripcion="noviembre sobre diciembre")], [F_CONTAR])
    with pytest.raises(ErrorSalidaSubagente):
        _tickets([_numero(9, None, descripcion="tickets inventados")], [F_CONTAR])


def test_buscar_tickets_solo_total_y_devueltos():
    assert _tickets([_numero(31, None, descripcion="tickets que dicen tarde")], [F_BUSCAR])
    assert _tickets([_numero(20, 31, descripcion="leídos de los encontrados")], [F_BUSCAR])
    fallas = _fallas("tickets", _salida(([_numero(12, None, descripcion="mencionan Sierra Clara")], [F_BUSCAR])),
                     fuentes_vistas=VISTAS, resultados=RESULTADOS)
    assert "declarado" in fallas[0]  # Lo que se cuenta leyendo va como declarado
    leido = {"descripcion": "mencionan la región", "origen": "declarado", "conteo": 12, "base": None, "tasa": None}
    assert _tickets([leido], [F_BUSCAR])


# ---- Síntesis ----

HALLAZGOS = {"datos·que_cambio": {"subagente": "datos", "vuelta": 1, "hallazgos": [
    {"afirmacion": "Noviembre sube.", "numeros": [_numero(153, 1546)], "fuentes": [F_MES]}], "no_cubierto": []}}


def _sintesis(numeros, fuentes) -> str:
    return json.dumps({"causas": [{"causa": "Algo.", "periodo": "Noviembre.", "numeros": numeros, "fuentes": fuentes}],
                       "contradicciones": [], "no_cubierto": []})


def test_sintesis_numero_de_los_hallazgos():
    assert validar("sintesis", _sintesis([_numero(153, 1546)], [F_MES]), hallazgos_recibidos=HALLAZGOS,
                   resultados=RESULTADOS)


def test_sintesis_numero_en_los_resultados_de_sus_fuentes():
    """40/600 no está en los hallazgos, pero sí en el resultado de F_MES, que la causa cita."""
    assert validar("sintesis", _sintesis([_numero(40, 600)], [F_MES]), hallazgos_recibidos=HALLAZGOS,
                   resultados=RESULTADOS)


def test_sintesis_numero_inventado_falla():
    fallas = _fallas("sintesis", _sintesis([_numero(193, 2196)], [F_MES]), hallazgos_recibidos=HALLAZGOS,
                     resultados=RESULTADOS)
    assert len(fallas) == 1 and "causas[0].numeros[0]" in fallas[0] and "193/2196" in fallas[0]


# ---- Redacción ----

def _informe(cuerpo: str) -> str:
    return f"# Informe\n\n{cuerpo}\n\n## Fuentes\n\n- **{F_MES}:** `tasa_devoluciones(agrupar_por='mes')` 9 de 10\n"


def test_redaccion_con_miles():
    texto = _informe(f"## Causas\n\n- Noviembre: 153 de 1.546 líneas (9,9 %) [{F_MES}].\n"
                     f"- Julio a octubre: 168 sobre 2.558 líneas [{F_RANGO}].")
    assert validar("redaccion", texto, resultados=RESULTADOS) == texto.strip()


def test_redaccion_vineta_con_el_id_equivocado():
    texto = _informe(f"- Noviembre: 153 de 1.546 líneas [{F_RANGO}].\n- Julio: 40 de 600 [{F_MES}].")
    fallas = _fallas("redaccion", texto, resultados=RESULTADOS)
    assert len(fallas) == 1 and "153 de 1.546" in fallas[0] and F_RANGO in fallas[0]


def test_redaccion_par_sin_id_en_su_oracion():
    """El [ID] de la oración siguiente no respalda a la anterior; el que va justo después del punto sí."""
    texto = _informe(f"En noviembre fueron 153 de 1.546 líneas. En julio, 40 de 600 [{F_MES}].")
    fallas = _fallas("redaccion", texto, resultados=RESULTADOS)
    assert len(fallas) == 1 and "153 de 1.546" in fallas[0] and "fuente_id" in fallas[0]
    texto = _informe(f"En noviembre fueron 153 de 1.546 líneas. [{F_MES}] En julio, 40 de 600 [{F_MES}].")
    assert validar("redaccion", texto, resultados=RESULTADOS)


def test_redaccion_miles_no_cortan_la_oracion_y_las_fechas_no_son_pares():
    unidades = s._unidades(f"# T\n\nHubo 153 de 1.546 líneas hasta el 31 de diciembre de 2026 [{F_MES}]. Fin.")
    assert len(unidades) == 2 and F_MES in unidades[0]
    assert [m.group(0) for m in s._PAR_TEXTO.finditer(unidades[0])] == ["153 de 1.546"]


def test_redaccion_ignora_la_seccion_de_fuentes():
    """El "9 de 10" de la sección de fuentes no se verifica."""
    assert validar("redaccion", _informe("Sin pares."), resultados=RESULTADOS)


# ---- probar: guardar los resultados ----

def test_recoger_guarda_los_resultados_vistos():
    from claude_agent_sdk import ToolResultBlock, UserMessage
    texto = json.dumps(RESULTADOS[F_MES])
    corrida = recoger([UserMessage(content=[ToolResultBlock(tool_use_id="1",
                                                            content=[{"type": "text", "text": texto}])])])
    assert corrida.resultados_vistos == {F_MES: RESULTADOS[F_MES]}


def test_guardar_escribe_resultados_json(tmp_path):
    corrida = Corrida(texto_final="{}", fuentes_vistas={F_MES: "x"}, resultados_vistos={F_MES: RESULTADOS[F_MES]})
    _guardar(tmp_path / "a", "datos", "encargo", corrida, {}, None, corrida.fuentes_vistas)
    assert json.loads((tmp_path / "a" / ARCHIVO_RESULTADOS).read_text(encoding="utf-8")) == {F_MES: RESULTADOS[F_MES]}
    # Un receptor guarda los resultados de la cadena que recibió, no los suyos (no tiene)
    _guardar(tmp_path / "b", "sintesis", "encargo", Corrida(texto_final="{}"), {}, None, {}, RESULTADOS)
    assert set(json.loads((tmp_path / "b" / ARCHIVO_RESULTADOS).read_text(encoding="utf-8"))) == VISTAS


# ---- Prácticas y prompts ----

def test_practicas_y_prompts_de_la_54():
    from investigacion.encargos import PRACTICAS
    from investigacion.subagentes import SUBAGENTES
    assert any("No sumes filas a mano" in p and "`total`" in p for p in PRACTICAS["datos"])
    assert any("declarado" in p and "buscar_tickets" in p for p in PRACTICAS["tickets"])
    assert "`declarado`" in SUBAGENTES["tickets"].prompt
    assert "tal cual" in SUBAGENTES["datos"].prompt and "tal cual" in SUBAGENTES["tickets"].prompt
    assert "misma oración o viñeta" in SUBAGENTES["redaccion"].prompt
