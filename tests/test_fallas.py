"""Fallas de las corridas y cobertura (etapa 5.5, bitácora #86). Sin API.

Clasificación de las excepciones (transitoria o permanente), fin por tope (incompleta, no inválida), errores de
herramienta contados por herramienta y tipo, el investigador que debe decir en no_cubierto lo que no pudo buscar y el
informe que debe mostrar el alcance cuando hay cobertura.
"""

import asyncio
import json

import pytest
from claude_agent_sdk import (AssistantMessage, CLIConnectionError, CLINotFoundError, ResultError, ResultMessage,
                              ToolResultBlock, ToolUseBlock, UserMessage)

from investigacion import probar
from investigacion.fallas import FINES_INCOMPLETOS, FallaCorrida, clasificar, falla_de_resultado
from investigacion.salidas import (ErrorSalidaSubagente, tipo_de_falla, validar, verificar_alcance,
                                   verificar_errores_reportados)
from mcp_investigacion.consultas import fuente_id

# ---- Clasificación ----


def _result_error(**data) -> ResultError:
    return ResultError("Claude Code returned an error result", data={"is_error": True, **data}, exit_code=1)


@pytest.mark.parametrize("estado, tipo", [(429, "limite_de_tasa"), (500, "servidor"), (503, "servidor"),
                                          (529, "servidor")])
def test_transitorias_por_estado(estado, tipo):
    falla = clasificar(_result_error(subtype="success", api_error_status=estado, terminal_reason="api_error"))
    assert falla.transitoria and falla.tipo == tipo and falla.clase == "transitoria"


@pytest.mark.parametrize("estado, tipo", [(401, "autenticacion"), (403, "autenticacion"), (400, "peticion_invalida")])
def test_permanentes_por_estado(estado, tipo):
    falla = clasificar(_result_error(subtype="success", api_error_status=estado))
    assert not falla.transitoria and falla.tipo == tipo and falla.clase == "permanente"


def test_error_de_la_api_sin_estado_es_transitorio():
    assert clasificar(_result_error(subtype="success", terminal_reason="api_error")).tipo == "api"


@pytest.mark.parametrize("excepcion, transitoria, tipo", [
    (CLIConnectionError("se cortó"), True, "conexion"),
    (ConnectionResetError("reset"), True, "conexion"),
    (TimeoutError(), True, "conexion"),
    (CLINotFoundError(), False, "configuracion"),  # Subclase de CLIConnectionError: no se reintenta
    (RuntimeError("Falta ANTHROPIC_API_KEY. Copia .env.example"), False, "configuracion"),
    (KeyError("algo"), False, "desconocido"),  # Lo que no se entiende no se reintenta
    (_result_error(subtype="error_during_execution"), False, "desconocido"),
])
def test_clasificar_excepciones(excepcion, transitoria, tipo):
    falla = clasificar(excepcion)
    assert (falla.transitoria, falla.tipo) == (transitoria, tipo)


def test_falla_de_resultado():
    assert falla_de_resultado(False, "success", None, "ok") is None
    for fin in FINES_INCOMPLETOS:  # Un tope no es una falla: es una corrida incompleta
        assert falla_de_resultado(True, fin, None, "") is None
    assert falla_de_resultado(True, "success", 529, "API Error: overloaded").tipo == "servidor"
    assert falla_de_resultado(True, "success", None, "API Error").transitoria
    assert not falla_de_resultado(True, "error_during_execution", None, "x").transitoria


# ---- Errores de herramienta en la corrida ----

def _error_herramienta(tool_use_id: str, tipo: str) -> UserMessage:
    texto = json.dumps({"error": {"tipo": tipo, "reintentable": False, "mensaje": "x"}})
    return UserMessage(content=[ToolResultBlock(tool_use_id=tool_use_id, content=[{"type": "text", "text": texto}],
                                                is_error=True)])


def _uso(tool_use_id: str, herramienta: str) -> AssistantMessage:
    return AssistantMessage(content=[ToolUseBlock(id=tool_use_id, name=f"mcp__andina_investigacion__{herramienta}",
                                                  input={})], model="haiku", message_id=f"m-{tool_use_id}")


def test_procesar_cuenta_errores_por_herramienta_y_tipo():
    corrida = probar.recoger([
        _uso("1", "entregas_tarde"), _error_herramienta("1", "no_disponible"),
        _uso("2", "entregas_tarde"), _error_herramienta("2", "no_disponible"),
        _uso("3", "tasa_devoluciones"), _error_herramienta("3", "validacion"),
        _uso("4", "informes_calidad"),
        UserMessage(content=[ToolResultBlock(tool_use_id="4", content="no es JSON", is_error=True)]),
    ])
    assert corrida.errores_herramienta == 4
    assert corrida.errores_por_herramienta == {"entregas_tarde": {"no_disponible": 2},
                                               "tasa_devoluciones": {"validacion": 1},
                                               "informes_calidad": {"desconocido": 1}}


# ---- correr(): tope, error de la API, excepción (cliente falso, sin CLI) ----

def _resultado(subtype: str, *, is_error: bool, estado: int | None = None, texto: str = "{}") -> ResultMessage:
    return ResultMessage(subtype=subtype, duration_ms=1, duration_api_ms=1, is_error=is_error, num_turns=3,
                         session_id="s-1", total_cost_usd=0.01, result=texto, api_error_status=estado)


def _cliente_falso(mensajes, excepcion=None):
    class Cliente:
        def __init__(self, options=None):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def query(self, texto):
            pass

        async def receive_response(self):
            for m in mensajes:
                yield m
            if excepcion is not None:
                raise excepcion
    return Cliente


def _correr(monkeypatch, mensajes, excepcion=None):
    monkeypatch.setattr(probar, "ClaudeSDKClient", _cliente_falso(mensajes, excepcion))
    monkeypatch.setattr(probar, "opciones", lambda *a, **k: None)
    return asyncio.run(probar.correr("datos", "encargo"))


def test_correr_con_tope_devuelve_la_corrida_incompleta(monkeypatch):
    for fin in FINES_INCOMPLETOS:  # El tope llega como ResultMessage y después, a veces, como ResultError
        corrida = _correr(monkeypatch, [_resultado(fin, is_error=True)], _result_error(subtype=fin))
        assert corrida.fin == fin and corrida.costo_usd == 0.01


def test_correr_con_error_de_la_api_lanza_la_falla_clasificada(monkeypatch):
    with pytest.raises(FallaCorrida) as e:
        _correr(monkeypatch, [_resultado("success", is_error=True, estado=429, texto="API Error: rate limit")])
    assert e.value.transitoria and e.value.tipo == "limite_de_tasa"
    with pytest.raises(FallaCorrida) as e:
        _correr(monkeypatch, [], CLIConnectionError("se cortó"))
    assert e.value.tipo == "conexion"
    with pytest.raises(FallaCorrida) as e:
        _correr(monkeypatch, [_resultado("success", is_error=True, estado=401)], _result_error(api_error_status=401))
    assert not e.value.transitoria and e.value.tipo == "autenticacion"


# ---- El investigador debe decir lo que no pudo buscar ----

F = fuente_id("tasa_devoluciones(agrupar_por='mes')")
NUM = {"descripcion": "devoluciones", "origen": "medido", "conteo": 12, "base": 340, "tasa": 0.0353}


def _salida(no_cubierto: list[str]) -> str:
    return json.dumps({"hallazgos": [{"afirmacion": "Algo.", "numeros": [NUM], "fuentes": [F]}],
                       "no_cubierto": [{"texto": t, "fuentes": []} for t in no_cubierto]})


def test_herramienta_con_error_no_reportada_falla():
    with pytest.raises(ErrorSalidaSubagente) as e:
        validar("datos", _salida([]), fuentes_vistas={F}, errores_herramienta={"entregas_tarde": {"no_disponible": 3}})
    assert e.value.fallas == ["la herramienta entregas_tarde falló 3 veces (no_disponible); dilo en no_cubierto, con su "
                              "nombre, no concluyas que no hay datos: no se pudo buscar."]
    assert tipo_de_falla(e.value.fallas[0]) == "cobertura"


def test_herramienta_con_error_reportada_pasa():
    for texto in ("entregas_tarde no respondió: no se midieron las entregas.", "La herramienta Entregas Tarde falló."):
        assert validar("datos", _salida([texto]), fuentes_vistas={F},
                       errores_herramienta={"entregas_tarde": {"no_disponible": 3}})


def test_un_error_de_validacion_no_exige_nada():
    """Decisión del usuario: un filtro mal escrito y corregido es del modelo, no "no pude buscar"."""
    assert validar("datos", _salida([]), fuentes_vistas={F}, errores_herramienta={"tasa_devoluciones": {"validacion": 2}})
    assert verificar_errores_reportados({"no_cubierto": []}, {"x": {"transitorio": 1, "interno": 1}})


# ---- El informe muestra el alcance cuando hay cobertura ----

def test_informe_con_cobertura_necesita_el_alcance():
    cobertura = ["tickets: falló (permanente, autenticacion) y no se pudo hacer: tickets."]
    with pytest.raises(ErrorSalidaSubagente) as e:
        validar("redaccion", "# Informe\n\nTexto.", cobertura=cobertura)
    assert "Alcance de esta investigación" in e.value.fallas[0] and tipo_de_falla(e.value.fallas[0]) == "cobertura"
    con = "# Informe\n\nTexto.\n\n## Alcance de esta investigación\n\nNo se pudieron leer los tickets."
    assert validar("redaccion", con, cobertura=cobertura) == con
    assert validar("redaccion", "# Informe\n\nTexto.", cobertura=[]) and verificar_alcance("# I", None) == []
