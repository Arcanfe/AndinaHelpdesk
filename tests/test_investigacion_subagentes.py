"""Subagentes de investigación (etapa 5.2, bitácora #72). Sin API.

Definiciones con exactamente sus herramientas y Haiku, opciones de mínimo privilegio para correrlos solos, el encargo
con todos sus campos, y la validación de las salidas (acepta lo correcto, rechaza lo incompleto con un error
estructurado). La comprobación con el CLI de verdad la hace probar al arrancar (inspeccionar, sin costo).
"""

import copy
import json
from pathlib import Path

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage

from agente.configuracion import servidor_andina, servidor_mcp
from investigacion import encargos as enc
from investigacion import subagentes as sub
from investigacion.probar import recoger
from investigacion.salidas import (ErrorSalidaSubagente, extraer_json, fuentes_de, validar, validar_informe,
                                   validar_investigador, validar_sintesis)
from mcp_investigacion.consultas import NOMBRES, fuente_id
from mcp_server.servidor import HERRAMIENTAS_EXPUESTAS
from scripts import generar_analitica as g

RAIZ = Path(__file__).resolve().parent.parent
P = sub.PREFIJO
ESPERADAS = {
    "datos": {P + "tasa_devoluciones", P + "entregas_tarde", P + "informes_calidad"},
    "tickets": {P + "buscar_tickets", P + "contar_tickets"},
    "sintesis": set(),
    "revision": set(),  # 5.3 (#81)
    "redaccion": set(),
    "unico": set(sub.HERRAMIENTAS_SERVIDOR),  # 5.6 (#88): todas
}
INTEGRADAS = ("Bash", "Read", "Write", "Edit", "Glob", "Grep", "WebFetch", "WebSearch", "Agent", "Task", "Skill",
              "ListMcpResourcesTool", "ReadMcpResourceTool")


@pytest.fixture(autouse=True)
def _llave(monkeypatch):
    monkeypatch.setattr("config.ANTHROPIC_API_KEY", "sk-ant-prueba")


# ---- Definiciones: exactamente sus herramientas ----

def test_son_los_seis_subagentes():
    assert set(sub.SUBAGENTES) == set(ESPERADAS) == set(sub.definiciones())


@pytest.mark.parametrize("nombre", list(ESPERADAS))
def test_cada_definicion_tiene_exactamente_sus_herramientas(nombre):
    d = sub.definicion(nombre)
    assert d.tools is not None and set(d.tools) == ESPERADAS[nombre]
    assert d.model == sub.MODELO and "haiku" in d.model
    assert not any(h in d.tools for h in INTEGRADAS)
    assert not any(h.startswith("mcp__andina__") for h in d.tools)


@pytest.mark.parametrize("nombre", ["datos", "tickets"])
def test_los_investigadores_prohiben_las_otras_del_servidor(nombre):
    d = sub.definicion(nombre)
    assert set(d.disallowedTools) == set(sub.HERRAMIENTAS_SERVIDOR) - ESPERADAS[nombre]


@pytest.mark.parametrize("nombre", ["sintesis", "redaccion"])
def test_sintesis_y_redaccion_no_tienen_ninguna_herramienta(nombre):
    d = sub.definicion(nombre)
    assert d.tools == [] and d.disallowedTools == ["mcp__*"]  # Hereda los MCP del padre: se prohíben todos
    o = sub.opciones(nombre)
    assert o.mcp_servers == {} and o.allowed_tools == [] and o.tools == []


def test_las_herramientas_salen_del_servidor_y_lo_cubren():
    assert sub.HERRAMIENTAS_SERVIDOR == tuple(P + n for n in NOMBRES)
    assert ESPERADAS["datos"] | ESPERADAS["tickets"] == set(sub.HERRAMIENTAS_SERVIDOR)
    assert not ESPERADAS["datos"] & ESPERADAS["tickets"]
    with pytest.raises(ValueError):
        sub._mcp("procesar_reembolso")


# ---- Opciones para correrlos solos: mínimo privilegio ----

@pytest.mark.parametrize("nombre", list(ESPERADAS))
def test_opciones_de_minimo_privilegio(nombre):
    o, d = sub.opciones(nombre), sub.definicion(nombre)
    assert o.tools == []  # Ninguna integrada
    assert set(o.allowed_tools) == ESPERADAS[nombre]
    assert o.disallowed_tools == d.disallowedTools
    assert o.strict_mcp_config is True
    assert set(o.mcp_servers) == ({sub.SERVIDOR} if ESPERADAS[nombre] else set())
    assert o.setting_sources == [] and o.skills == [] and o.agents == {}
    assert o.permission_mode == "default"
    assert o.system_prompt["prompt"] == d.prompt and o.model == d.model and o.max_turns == d.maxTurns
    assert o.max_budget_usd == sub.TOPE_COSTO_USD
    assert RAIZ not in Path(o.cwd).parents and Path(o.cwd) != RAIZ
    assert o.env["ANTHROPIC_API_KEY"] == "sk-ant-prueba" and o.env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"


def test_servidor_mcp_igual_que_en_mcp_json():
    entrada = json.loads((RAIZ / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["andina_investigacion"]
    s = servidor_mcp("andina_investigacion")
    assert s["args"] == entrada["args"] and s["env"]["PYTHONPATH"] == str(RAIZ)
    assert servidor_andina()["args"] == ["-m", "mcp_server"]  # andina no cambia


@pytest.mark.parametrize(("nombre", "herramientas", "servidores", "en_problema"), [
    ("datos", sorted(ESPERADAS["datos"]) + [P + "buscar_tickets"], [{"name": "andina_investigacion",
                                                                     "status": "connected"}], "no debería"),
    ("datos", sorted(ESPERADAS["datos"]) + ["Bash"], [{"name": "andina_investigacion", "status": "connected"}],
     "Bash"),
    ("tickets", [], [{"name": "andina_investigacion", "status": "connected"}], "le faltan"),
    ("tickets", sorted(ESPERADAS["tickets"]), [{"name": "andina_investigacion", "status": "failed"}],
     "no está conectado"),
    ("tickets", sorted(ESPERADAS["tickets"]), [{"name": "andina_investigacion", "status": "connected"},
                                         {"name": "andina", "status": "connected"}], "andina"),
    ("sintesis", [], [{"name": "andina_investigacion", "status": "connected"}], "otros servidores"),
    ("redaccion", ["mcp__andina__procesar_reembolso"], [], "no debería"),
])
def test_comprobar_herramientas_detecta_lo_que_sobra_o_falta(nombre, herramientas, servidores, en_problema):
    problemas = sub.comprobar_herramientas(nombre, herramientas, servidores)
    assert problemas and any(en_problema in p for p in problemas), problemas


def test_comprobar_herramientas_pasa_con_exactamente_las_suyas():
    conectado = [{"name": "andina_investigacion", "status": "connected"}]
    assert sub.comprobar_herramientas("datos", sorted(ESPERADAS["datos"]), conectado) == []
    assert sub.comprobar_herramientas("sintesis", [], []) == []


# ---- Prompts ----

PISTAS = [n for _, n in g.PROVEEDORES] + list(g.TRANSPORTADORAS) + list(g.REGIONES) + [
    "Brisa", "L-BR", "noviembre", "octubre", "diciembre", "%"]


@pytest.mark.parametrize("nombre", list(ESPERADAS))
def test_el_prompt_dice_que_solo_sabe_lo_del_encargo_y_no_da_pistas(nombre):
    s = sub.SUBAGENTES[nombre]
    assert "No sabes nada más que lo que trae el encargo" in s.prompt
    for pista in PISTAS:
        assert pista not in s.prompt and pista not in s.descripcion, (nombre, pista)
    assert not any(ch.isdigit() for ch in s.prompt), "Sin cifras en el prompt"
    assert not any(h.removeprefix(P) in s.prompt for h in ("procesar_reembolso", "verificar_identidad"))
    assert "Markdown" in s.prompt if nombre == "redaccion" else "JSON" in s.prompt


# ---- El encargo ----

HOY = g.CORTE.isoformat()  # La fecha del análisis es el corte de los datos (#77); probar la lee de metadatos


def _prueba(nombre, hallazgos=None, fuentes=None):
    return enc.encargo_de_prueba(nombre, hallazgos, fuentes, hoy=HOY)


HALLAZGOS = {"datos": {"hallazgos": [], "no_cubierto": []}, "tickets": {"hallazgos": [], "no_cubierto": []}}


@pytest.mark.parametrize("nombre", list(ESPERADAS))
def test_el_encargo_incluye_todos_los_campos(nombre):
    e = _prueba(nombre, HALLAZGOS if nombre in enc.RECEPTORES else None)
    texto = enc.armar_encargo(e)
    for seccion in enc.SECCIONES:
        assert seccion in texto, seccion
    assert e.pregunta in texto and e.desde in texto and e.hasta in texto
    assert f"como si hoy fuera el {HOY}" in texto and "fecha real del sistema" in texto  # #77, en todos
    assert all(p in texto for p in e.en_que_fijarse)
    assert (enc.SECCION_HALLAZGOS in texto) == (nombre in enc.RECEPTORES)
    if nombre in ("datos", "tickets"):
        assert '"no_cubierto"' in texto and '"fuentes"' in texto and '"conteo"' in texto
    elif nombre in ("sintesis", "unico"):  # 5.6: el único devuelve lo mismo que la síntesis
        assert '"causas"' in texto and '"contradicciones"' in texto and '"no_cubierto"' in texto
    elif nombre == "revision":
        assert '"verificaciones"' in texto and '"subagente"' in texto and '"encargo"' in texto
    else:
        assert "Markdown" in texto


def test_los_hallazgos_van_completos_en_el_encargo():
    hallazgos = {"datos": {"hallazgos": [{"afirmacion": "x", "numeros": [], "fuentes": ["TD-00000000"]}],
                           "no_cubierto": [{"texto": "y", "fuentes": []}]}}
    texto = enc.armar_encargo(_prueba("sintesis", hallazgos))
    assert json.dumps(hallazgos, ensure_ascii=False, indent=2) in texto


@pytest.mark.parametrize(("cambios", "en_error"), [
    ({"subagente": "otro"}, "No existe"),
    ({"pregunta": "  "}, "pregunta"),
    ({"desde": "01/07/2026"}, "AAAA-MM-DD"),
    ({"desde": "2026-12-31", "hasta": "2026-07-01"}, "después"),
    ({"hoy": "20/01/2027"}, "fecha del análisis"),
    ({"hoy": "2026-12-23"}, "anterior al fin del período"),
    ({"en_que_fijarse": ()}, "fijarse"),
    ({"hallazgos": HALLAZGOS}, "no lleva hallazgos"),
    ({"subagente": "sintesis"}, "debe traerlos"),
    ({"subagente": "redaccion"}, "debe traerlos"),
])
def test_un_encargo_incompleto_no_se_arma(cambios, en_error):
    e = enc.Encargo(**{**_prueba("datos").__dict__, **cambios})
    with pytest.raises(ValueError, match=en_error):
        enc.armar_encargo(e)


def test_el_encargo_de_datos_trae_las_practicas_y_sintesis_no():
    """#73: medir el motivo dentro del grupo, comparar con un grupo parecido, buscar desde cuándo, combinar filtros."""
    texto = enc.armar_encargo(_prueba("datos"))
    assert enc.SECCION_PRACTICAS in texto and all(p in texto for p in enc.PRACTICAS["datos"])
    for clave in ("dentro del grupo", "grupo parecido", "desde cuándo", "excluir"):
        assert clave in texto, clave
    assert enc.SECCION_PRACTICAS not in enc.armar_encargo(_prueba("sintesis", HALLAZGOS))
    assert '"origen"' in texto and "declarado" in texto


def test_el_encargo_de_tickets_trae_sus_practicas():
    """#75: un conteo no es una tasa, normalizar con el volumen, períodos del mismo largo, el nivel normal."""
    texto = enc.armar_encargo(_prueba("tickets"))
    assert enc.SECCION_PRACTICAS in texto and all(p in texto for p in enc.PRACTICAS["tickets"])
    for clave in ("no es una tasa", "normalizarlos con el volumen", "mismo largo", "nivel bajo y constante"):
        assert clave in texto, clave
    assert "contar_tickets" in sub.SUBAGENTES["tickets"].prompt


def test_datos_tiene_30_turnos():
    assert sub.SUBAGENTES["datos"].max_turnos == 30 == sub.definicion("datos").maxTurns


@pytest.mark.parametrize("nombre", list(ESPERADAS))
def test_los_encargos_de_prueba_no_dan_pistas(nombre):
    e = _prueba(nombre)
    texto = " ".join(e.en_que_fijarse + enc.PRACTICAS.get(nombre, ()))
    for pista in PISTAS:
        assert pista not in texto, (nombre, pista)
    assert all(p not in e.pregunta for p in PISTAS if p != "diciembre")  # La pregunta es por diciembre


# ---- Validación de las salidas ----

# Se cita el fuente_id (#74), no la fuente completa
FUENTE_TASA = "tasa_devoluciones(agrupar_por='mes')"
F_TASA = fuente_id(FUENTE_TASA)
F_INFORME = fuente_id("informes_calidad(proveedor='Proveedor X')")
F_TICKETS = fuente_id("buscar_tickets(limite=20, texto='retraso')")
NUM = {"descripcion": "devoluciones sobre líneas", "origen": "medido", "conteo": 83, "base": 389, "tasa": 0.2134}
DECLARADO = {"descripcion": "falla declarada en el informe", "origen": "declarado", "conteo": None, "base": None,
             "tasa": 0.003}
DATOS_OK = {
    "hallazgos": [
        {"afirmacion": "La tasa del grupo subió desde un mes.", "numeros": [NUM, DECLARADO, {
            "descripcion": "informes", "origen": "medido", "conteo": 2, "base": None, "tasa": None}],
         "fuentes": [F_TASA, F_INFORME]},
    ],
    "no_cubierto": [{"texto": "Qué lote recibió cada pedido.", "fuentes": []}],
}
TICKETS_OK = {"hallazgos": [{"afirmacion": "Muchos tickets de retraso.", "numeros": [
    {"descripcion": "tickets", "origen": "medido", "conteo": 75, "base": None, "tasa": None}], "fuentes": [F_TICKETS]}],
              "no_cubierto": []}
SINTESIS_OK = {
    "causas": [{"causa": "Un grupo falla.", "periodo": "Desde un mes.", "numeros": [NUM], "fuentes": [F_TASA,
                                                                                                    F_TICKETS]}],
    "contradicciones": [{"descripcion": "El informe dice que pasó; las tasas, que no.", "fuentes": [F_INFORME,
                                                                                                   F_TASA]}],
    "no_cubierto": [],
}
RECIBIDOS = {"datos": DATOS_OK, "tickets": TICKETS_OK}


def test_acepta_salidas_correctas():
    assert validar_investigador("datos", copy.deepcopy(DATOS_OK), {F_TASA, F_INFORME}) == DATOS_OK
    assert validar_investigador("tickets", copy.deepcopy(TICKETS_OK)) == TICKETS_OK
    assert validar_sintesis(copy.deepcopy(SINTESIS_OK), fuentes_de(RECIBIDOS)) == SINTESIS_OK
    assert validar_informe("# Informe\n\nTexto con fuente.") == "# Informe\n\nTexto con fuente."
    assert validar_investigador("datos", {"hallazgos": [], "no_cubierto": [{"texto": "Nada que reportar",
                                                                            "fuentes": []}]})


def test_acepta_numeros_declarados_sin_conteo_ni_base():
    """#73: lo que declara un informe ("0,3 % de falla") va como declarado, sin inventar conteos."""
    salida = {"hallazgos": [{"afirmacion": "El informe dice 0,3 %; las devoluciones, 21,3 %.",
                             "numeros": [DECLARADO, NUM], "fuentes": [F_INFORME, F_TASA]}], "no_cubierto": []}
    assert validar_investigador("datos", salida, {F_INFORME, F_TASA}) == salida
    declarado_con_conteo = {**DECLARADO, "descripcion": "muestra del informe", "conteo": 500, "tasa": None}
    assert validar_investigador("datos", _con(salida, ["hallazgos", 0, "numeros", 0], declarado_con_conteo))


def test_un_total_medido_no_necesita_base_si_no_hay_tasa():
    assert validar_investigador("tickets", copy.deepcopy(TICKETS_OK)) == TICKETS_OK


def test_sintesis_con_declarado_tambien_cita_la_fuente_que_declara():
    sintesis = _con(_con(SINTESIS_OK, ["causas", 0, "numeros"], [NUM, DECLARADO]), ["causas", 0, "fuentes"], [F_TASA])
    with pytest.raises(ErrorSalidaSubagente, match="no cumple") as info:
        validar_sintesis(sintesis, fuentes_de(RECIBIDOS))
    assert any("fuente que lo declara" in f for f in info.value.fallas)
    ok = _con(sintesis, ["causas", 0, "fuentes"], [F_TASA, F_INFORME])
    assert validar_sintesis(ok, fuentes_de(RECIBIDOS)) == ok


def test_acepta_json_en_un_bloque():
    texto = "Aquí va:\n```json\n" + json.dumps(DATOS_OK) + "\n```"
    assert extraer_json("datos", texto) == DATOS_OK
    assert validar("datos", texto, fuentes_vistas={F_TASA, F_INFORME}) == DATOS_OK


def _con(base: dict, ruta: list, valor) -> dict:
    """Copia de `base` con `valor` en la ruta (_BORRAR = quitar la clave)."""
    d = copy.deepcopy(base)
    obj = d
    for paso in ruta[:-1]:
        obj = obj[paso]
    if valor is _BORRAR:
        del obj[ruta[-1]]
    else:
        obj[ruta[-1]] = valor
    return d


_BORRAR = object()


@pytest.mark.parametrize(("salida", "vistas", "en_falla"), [
    (_con(DATOS_OK, ["no_cubierto"], _BORRAR), None, "faltan no_cubierto"),
    (_con(DATOS_OK, ["hallazgos", 0, "fuentes"], []), None, "al menos 1"),
    (_con(DATOS_OK, ["hallazgos", 0, "fuentes"], _BORRAR), None, "faltan fuentes"),
    (_con(DATOS_OK, ["hallazgos", 0, "numeros"], []), None, "al menos un número"),
    (_con(DATOS_OK, ["hallazgos", 0, "afirmacion"], " "), None, "texto no vacío"),
    (_con(DATOS_OK, ["hallazgos", 0, "numeros", 0, "conteo"], 83.5), None, "entero"),
    (_con(DATOS_OK, ["hallazgos", 0, "numeros", 0, "conteo"], "83"), None, "entero"),
    (_con(DATOS_OK, ["hallazgos", 0, "numeros", 0, "base"], None), None, "una tasa medida necesita su base"),
    (_con(DATOS_OK, ["hallazgos", 0, "numeros", 0, "tasa"], 0.25), None, "no cuadra"),
    # Primera corrida de datos (#72): "1 de 500" inventado desde un "0,3 %" de un informe; 1/500 = 0,002
    (_con(DATOS_OK, ["hallazgos", 0, "numeros", 0], {"descripcion": "falla declarada", "origen": "medido",
                                                       "conteo": 1, "base": 500, "tasa": 0.003}), None, "no cuadra"),
    # Segunda corrida (#73): "500 de 500, tasa 0,003": la muestra del informe puesta como conteo
    (_con(DATOS_OK, ["hallazgos", 0, "numeros", 0], {"descripcion": "muestra declarada", "origen": "medido",
                                                       "conteo": 500, "base": 500, "tasa": 0.003}), None, "no cuadra"),
    # origen (#73)
    (_con(DATOS_OK, ["hallazgos", 0, "numeros", 0, "origen"], _BORRAR), None, "faltan origen"),
    (_con(DATOS_OK, ["hallazgos", 0, "numeros", 0, "origen"], "estimado"), None, "'medido' o 'declarado'"),
    (_con(DATOS_OK, ["hallazgos", 0, "numeros", 0, "conteo"], None), None, "un número medido necesita un entero"),
    (_con(DATOS_OK, ["hallazgos", 0, "numeros", 1, "tasa"], None), None, "al menos la tasa o el conteo"),
    (_con(DATOS_OK, ["hallazgos", 0, "fuentes"], [F_TASA]), {F_TASA}, "necesita citar la fuente que lo declara"),
    (_con(DATOS_OK, ["hallazgos", 0, "numeros", 1], {**DECLARADO, "conteo": 1, "base": 500}), None, "no cuadra"),
    (_con(DATOS_OK, ["hallazgos", 0, "numeros", 0, "base"], 0), None, "entero > 0"),
    (_con(DATOS_OK, ["hallazgos", 0, "fuentes"], [F_TICKETS]), None, "es de buscar_tickets, no de"),
    (_con(DATOS_OK, ["hallazgos", 0, "fuentes"], ["SELECT * FROM pedidos"]), None, "no es un fuente_id"),
    (DATOS_OK, {F_TASA}, "no lo devolvió ninguna herramienta"),
    # #74: la fuente completa ya no se cita (se desordenaba al copiarla); tampoco un id con otra forma
    (_con(DATOS_OK, ["hallazgos", 0, "fuentes"], [FUENTE_TASA]), None, "no es un fuente_id"),
    (_con(DATOS_OK, ["hallazgos", 0, "fuentes"], ["XX-1a2b3c4d"]), None, "no es un fuente_id"),
    (_con(DATOS_OK, ["hallazgos", 0, "fuentes"], [F_TASA.lower()]), None, "no es un fuente_id"),
    (_con(DATOS_OK, ["hallazgos", 0, "fuentes"], [F_TASA + "0"]), None, "no es un fuente_id"),
    (_con(DATOS_OK, ["extra"], 1), None, "claves que no van: extra"),
    (_con(DATOS_OK, ["hallazgos"], {}), None, "debe ser una lista"),
    ([], None, "debe ser un objeto"),
])
def test_rechaza_salidas_de_datos_incompletas(salida, vistas, en_falla):
    with pytest.raises(ErrorSalidaSubagente) as info:
        validar_investigador("datos", salida, vistas)
    error = json.loads(info.value.a_json())["error"]
    assert error["tipo"] == "salida_invalida" and error["subagente"] == "datos"
    assert any(en_falla in f for f in error["fallas"]), error["fallas"]


def test_tickets_no_puede_citar_herramientas_de_datos():
    with pytest.raises(ErrorSalidaSubagente, match="no cumple"):
        validar_investigador("tickets", _con(TICKETS_OK, ["hallazgos", 0, "fuentes"], [F_TASA]))


@pytest.mark.parametrize(("salida", "en_falla"), [
    (_con(SINTESIS_OK, ["contradicciones"], _BORRAR), "faltan contradicciones"),
    (_con(SINTESIS_OK, ["contradicciones", 0, "fuentes"], [F_INFORME]), "al menos 2"),
    (_con(SINTESIS_OK, ["causas", 0, "fuentes"], [fuente_id("tasa_devoluciones(agrupar_por='region')")]),
     "no lo devolvió ninguna herramienta"),
    (_con(SINTESIS_OK, ["causas", 0, "periodo"], ""), "texto no vacío"),
    (_con(SINTESIS_OK, ["causas", 0, "numeros"], []), "al menos un número"),
])
def test_rechaza_sintesis_incompleta(salida, en_falla):
    with pytest.raises(ErrorSalidaSubagente) as info:
        validar_sintesis(salida, fuentes_de(RECIBIDOS))
    assert any(en_falla in f for f in info.value.fallas), info.value.fallas


@pytest.mark.parametrize("texto", ["", "   ", "Un informe sin títulos.", None])
def test_rechaza_informe_sin_titulo(texto):
    with pytest.raises(ErrorSalidaSubagente):
        validar_informe(texto)


@pytest.mark.parametrize("texto", ["", "No encontré nada.", "{hallazgos: []}", "```json\n{mal}\n```"])
def test_texto_que_no_es_json_da_error_estructurado(texto):
    with pytest.raises(ErrorSalidaSubagente) as info:
        validar("datos", texto)
    error = json.loads(info.value.a_json())["error"]
    assert (error["tipo"], error["reintentable"]) == ("salida_invalida", True) and error["fallas"]


# ---- Lo que se recoge del stream (sin CLI) ----

def test_recoger_junta_fuentes_llamadas_texto_y_costo():
    resultado = json.dumps({"fuente_id": F_TASA, "fuente": FUENTE_TASA, "total": {}})
    mensajes = [
        # Dos herramientas en paralelo en UNA llamada al modelo: el CLI manda un mensaje por bloque, con el mismo id
        AssistantMessage(content=[ToolUseBlock(id="1", name=P + "tasa_devoluciones", input={})], model="m",
                         message_id="msg_1"),
        AssistantMessage(content=[ToolUseBlock(id="2", name=P + "informes_calidad", input={})], model="m",
                         message_id="msg_1"),
        UserMessage(content=[ToolResultBlock(tool_use_id="1", content=[{"type": "text", "text": resultado}])]),
        UserMessage(content=[ToolResultBlock(tool_use_id="2", content='{"error": {}}', is_error=True)]),
        AssistantMessage(content=[TextBlock(text="{}")], model="m", message_id="msg_2"),
        ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=3,
                      session_id="s", total_cost_usd=0.012, result="{\"final\": 1}"),
    ]
    c = recoger(mensajes)
    assert c.fuentes_vistas == {F_TASA: FUENTE_TASA}
    assert c.mensajes_modelo == ["msg_1", "msg_2"]  # 2 llamadas al modelo, aunque num_turns diga 3 (#74)
    assert c.llamadas == [P + "tasa_devoluciones", P + "informes_calidad"] and c.errores_herramienta == 1
    assert (c.texto_final, c.costo_usd, c.turnos, c.fin) == ('{"final": 1}', 0.012, 3, "success")


# ---- Tope de turnos (#74) ----

@pytest.mark.parametrize("nombre", list(ESPERADAS))
def test_el_tope_de_turnos_llega_al_cli(nombre):
    """max_turns limita las llamadas al MODELO (medido en la #74: con 3, cortó tras 3 llamadas y 10 herramientas)."""
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport
    transporte = SubprocessCLITransport(prompt="x", options=sub.opciones(nombre))
    transporte._cli_path = "claude"  # Solo para armar el comando: no se ejecuta
    comando = transporte._build_command()
    assert f"--max-turns={sub.SUBAGENTES[nombre].max_turnos}" in comando
    assert f"--max-budget-usd={sub.TOPE_COSTO_USD}" in comando


def test_el_encargo_de_sintesis_y_redaccion_trae_las_fuentes_completas():
    fuentes = {F_TASA: FUENTE_TASA}
    texto = enc.armar_encargo(_prueba("redaccion", SINTESIS_OK, fuentes))
    assert enc.SECCION_FUENTES in texto and f"- {F_TASA}: `{FUENTE_TASA}`" in texto
    with pytest.raises(ValueError, match="no recibe fuentes"):
        enc.armar_encargo(_prueba("datos", None, fuentes))


@pytest.mark.parametrize("nombre", ["datos", "tickets", "sintesis"])
def test_el_formato_pide_fuente_id(nombre):
    texto = enc.armar_encargo(_prueba(nombre, HALLAZGOS if nombre in enc.RECEPTORES else None))
    assert "fuente_id" in texto
    assert "fuente_id" in sub.SUBAGENTES[nombre].prompt


# ---- Fecha del análisis y fuentes citadas (#77) ----

def test_la_fecha_del_analisis_sale_de_metadatos(tmp_path):
    from mcp_investigacion.consultas import fecha_de_corte
    ruta = tmp_path / "analitica.db"
    g.escribir(g.construir(), ruta)
    assert fecha_de_corte(ruta) == g.CORTE.isoformat()


def test_la_fecha_del_analisis_no_esta_escrita_a_mano_en_el_codigo():
    for archivo in ("encargos.py", "probar.py", "subagentes.py"):
        assert g.CORTE.isoformat() not in (RAIZ / "investigacion" / archivo).read_text(encoding="utf-8"), archivo


def test_sintesis_recibe_solo_las_fuentes_citadas_en_los_hallazgos():
    """#77: la corrida 083445 recibió las 41 consultas de las corridas, y leyó como faltantes las no citadas."""
    no_citada = fuente_id("tasa_devoluciones(agrupar_por='motivo')")
    fuentes = {F_TASA: FUENTE_TASA, F_INFORME: "informes_calidad()", no_citada: "tasa_devoluciones(agrupar_por='motivo')"}
    hallazgos = {"datos": {"hallazgos": [{"afirmacion": "x", "numeros": [NUM], "fuentes": [F_TASA, F_INFORME]}],
                           "no_cubierto": []},
                 "tickets": {"hallazgos": [], "no_cubierto": []}}
    e = _prueba("sintesis", hallazgos, fuentes)
    assert enc.fuentes_citadas(e) == {F_TASA: FUENTE_TASA, F_INFORME: "informes_calidad()"}
    seccion = enc.armar_encargo(e).split(enc.SECCION_FUENTES, 1)[1]
    assert F_TASA in seccion and F_INFORME in seccion and no_citada not in seccion


def test_redaccion_recibe_solo_las_fuentes_de_la_sintesis():
    no_citada = fuente_id("tasa_devoluciones(agrupar_por='motivo')")
    citadas = enc.citadas("redaccion", SINTESIS_OK)
    fuentes = {i: f"consulta {i}" for i in citadas} | {no_citada: "otra"}
    assert set(enc.fuentes_citadas(_prueba("redaccion", SINTESIS_OK, fuentes))) == citadas and citadas
    assert no_citada not in enc.armar_encargo(_prueba("redaccion", SINTESIS_OK, fuentes))


# ---- no_cubierto con fuentes (#79) ----

# La redacción 085142 escribió "[sin fuente_id en los hallazgos recibidos]" en 4 números que venían de no_cubierto
F_LLEGO_TARDE = fuente_id("tasa_devoluciones(agrupar_por='mes', filtros={'motivo': 'llego_tarde'})")
NO_CUBIERTO_CON_NUMERO = {"texto": "No se cruzó el retraso con la devolución; 'llegó tarde' es el 1,0 % de las líneas.",
                          "fuentes": [F_LLEGO_TARDE]}


def test_no_cubierto_acepta_objetos_con_fuentes_vistas_o_vacias():
    salida = _con(DATOS_OK, ["no_cubierto"], [NO_CUBIERTO_CON_NUMERO, {"texto": "Qué lote.", "fuentes": []}])
    assert validar_investigador("datos", salida, {F_TASA, F_INFORME, F_LLEGO_TARDE}) == salida


@pytest.mark.parametrize(("no_cubierto", "vistas", "en_falla"), [
    (["Qué lote recibió cada pedido."], None, "no_cubierto[0]: debe ser un objeto"),  # El formato anterior
    ([{"texto": "Qué lote."}], None, "no_cubierto[0]: faltan fuentes"),
    ([{"texto": " ", "fuentes": []}], None, "no_cubierto[0].texto: debe ser texto no vacío"),
    ([{"texto": "x", "fuentes": [], "nota": "y"}], None, "claves que no van: nota"),
    ([{"texto": "x", "fuentes": "TD-00000000"}], None, "no_cubierto[0].fuentes: debe ser una lista"),
    ([{"texto": "x", "fuentes": ["tasa_devoluciones(agrupar_por='mes')"]}], None, "no es un fuente_id"),
    ([{"texto": "x", "fuentes": [F_TICKETS]}], None, "es de buscar_tickets, no de"),
    ([NO_CUBIERTO_CON_NUMERO], {F_TASA, F_INFORME}, "no_cubierto[0].fuentes[0]: el fuente_id"),
])
def test_no_cubierto_invalido(no_cubierto, vistas, en_falla):
    with pytest.raises(ErrorSalidaSubagente) as info:
        validar_investigador("datos", _con(DATOS_OK, ["no_cubierto"], no_cubierto), vistas)
    assert any(en_falla in f for f in info.value.fallas), info.value.fallas


def test_sintesis_valida_las_fuentes_de_no_cubierto_contra_lo_recibido():
    recibidos = {"datos": _con(DATOS_OK, ["no_cubierto"], [NO_CUBIERTO_CON_NUMERO]), "tickets": TICKETS_OK}
    assert F_LLEGO_TARDE in fuentes_de(recibidos)  # Lo citado en no_cubierto también se recibe
    ok = _con(SINTESIS_OK, ["no_cubierto"], [NO_CUBIERTO_CON_NUMERO])
    assert validar_sintesis(copy.deepcopy(ok), fuentes_de(recibidos)) == ok
    with pytest.raises(ErrorSalidaSubagente) as info:
        validar_sintesis(ok, fuentes_de(RECIBIDOS))  # Sin ese no_cubierto en los hallazgos, el id no llegó
    assert any("no_cubierto[0].fuentes[0]" in f for f in info.value.fallas)
    with pytest.raises(ErrorSalidaSubagente, match="no cumple"):
        validar_sintesis(_con(SINTESIS_OK, ["no_cubierto"], ["Texto solo."]), fuentes_de(RECIBIDOS))


def test_las_fuentes_citadas_incluyen_las_de_no_cubierto():
    """Síntesis recibe las fuentes de no_cubierto de los investigadores; redacción, las de no_cubierto de síntesis."""
    consulta = {F_TASA: FUENTE_TASA, F_INFORME: "informes_calidad()", F_TICKETS: "buscar_tickets()",
                F_LLEGO_TARDE: "tasa_devoluciones(llego_tarde)"}
    recibidos = {"datos": _con(DATOS_OK, ["no_cubierto"], [NO_CUBIERTO_CON_NUMERO]), "tickets": TICKETS_OK}
    texto = enc.armar_encargo(_prueba("sintesis", recibidos, consulta))
    assert f"- {F_LLEGO_TARDE}:" in texto.split(enc.SECCION_FUENTES, 1)[1]
    sintesis = _con(SINTESIS_OK, ["no_cubierto"], [NO_CUBIERTO_CON_NUMERO])
    assert F_LLEGO_TARDE in enc.fuentes_citadas(_prueba("redaccion", sintesis, consulta))
    assert F_LLEGO_TARDE not in enc.fuentes_citadas(_prueba("redaccion", SINTESIS_OK, consulta))


@pytest.mark.parametrize("nombre", ["datos", "tickets", "sintesis"])
def test_el_formato_pide_no_cubierto_con_fuentes(nombre):
    formato = enc._FORMATO[nombre]["no_cubierto"][0]
    assert set(formato) == {"texto", "fuentes"}
    assert "`fuentes`" in sub.SUBAGENTES[nombre].prompt


# ---- Enfoque y verificación del coordinador (5.3, #81) ----

@pytest.mark.parametrize("enfoque", list(enc.ENFOQUES["datos"]))
def test_el_encargo_con_enfoque_trae_su_seccion_y_no_da_pistas(enfoque):
    e = enc.Encargo(**{**_prueba("datos").__dict__, "enfoque": enfoque,
                       "en_que_fijarse": enc.EN_QUE_FIJARSE_ENFOQUE[enfoque]})
    texto = enc.armar_encargo(e)
    assert enc.SECCION_ENFOQUE in texto and enc.ENFOQUES["datos"][enfoque] in texto
    sin_pistas = enc.ENFOQUES["datos"][enfoque] + " ".join(enc.EN_QUE_FIJARSE_ENFOQUE[enfoque])
    assert not any(p in sin_pistas for p in PISTAS) and not any(ch.isdigit() for ch in sin_pistas)


def test_el_encargo_con_verificacion_trae_el_texto_exacto():
    pedido = "Mide las devoluciones por llegó tarde dentro del grupo, por mes."
    texto = enc.armar_encargo(enc.Encargo(**{**_prueba("tickets").__dict__, "verificacion": pedido}))
    assert enc.SECCION_VERIFICACION in texto and pedido in texto and enc.SECCION_ENFOQUE not in texto


@pytest.mark.parametrize(("subagente", "cambios", "en_error"), [
    ("datos", {"enfoque": "otro"}, "no existe para datos"),
    ("tickets", {"enfoque": "que_cambio"}, "no existe para tickets"),
    ("datos", {"verificacion": "  "}, "no puede ir vacía"),
    ("sintesis", {"verificacion": "x"}, "para un investigador"),
    ("revision", {"verificacion": "x"}, "para un investigador"),
])
def test_enfoque_y_verificacion_invalidos(subagente, cambios, en_error):
    base = _prueba(subagente, HALLAZGOS if subagente in enc.RECEPTORES else None)
    with pytest.raises(ValueError, match=en_error):
        enc.armar_encargo(enc.Encargo(**{**base.__dict__, **cambios}))


def test_sin_enfoque_ni_verificacion_el_encargo_de_probar_no_cambia():
    texto = enc.armar_encargo(_prueba("datos"))
    assert enc.SECCION_ENFOQUE not in texto and enc.SECCION_VERIFICACION not in texto


def test_revision_recibe_las_fuentes_citadas_y_su_formato():
    fuentes = {F_TASA: FUENTE_TASA, F_INFORME: "informes_calidad()", F_TICKETS: "buscar_tickets()",
               fuente_id("tasa_devoluciones(agrupar_por='region')"): "otra()"}
    texto = enc.armar_encargo(_prueba("revision", RECIBIDOS, fuentes))
    assert '"verificaciones"' in texto and "cero a dos" in texto and enc._REGLA_ORIGEN not in texto
    seccion = texto.split(enc.SECCION_FUENTES)[1]
    assert F_TASA in seccion and F_TICKETS in seccion and fuente_id("tasa_devoluciones(agrupar_por='region')") not in seccion


def test_revision_y_las_opciones_de_reintento():
    assert sub.SUBAGENTES["revision"].herramientas == () and sub.prohibidas("revision") == ["mcp__*"]
    o = sub.opciones("datos", tope_usd=0.2, reanudar="sesion-1")
    assert o.max_budget_usd == 0.2 and o.resume == "sesion-1"
    assert sub.opciones("datos").resume is None and sub.opciones("datos").max_budget_usd == sub.TOPE_COSTO_USD


def test_el_prompt_de_revision_pide_lo_que_busca():
    prompt = sub.SUBAGENTES["revision"].prompt
    for clave in ("no se puede medir", "no explica", "todo el universo", "no cuadran", "como máximo dos"):
        assert clave in prompt, clave
    assert "vuelta" in sub.SUBAGENTES["sintesis"].prompt
