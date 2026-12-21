"""Configuración del agente (etapa 3.4a, bitácora #46): mínimo privilegio y prompt de una sola fuente.

No llaman a la API ni arrancan el CLI: revisan las opciones que crear_opciones() le pasaría al Agent SDK.
La comprobación con el CLI de verdad la hace el agente al arrancar (inspeccionar() + comprobar_herramientas()).
"""

import json
import sys
from pathlib import Path

import pytest

import config
from agente import configuracion
from agente.configuracion import (
    HERRAMIENTAS_AGENTE,
    ConfiguracionInsegura,
    comprobar_herramientas,
    crear_opciones,
    servidor_andina,
)
from asistente import chat, prompt
from mcp_server.servidor import HERRAMIENTAS_EXPUESTAS

RAIZ = Path(__file__).resolve().parent.parent
CONECTADO = [{"name": "andina", "status": "connected"}]


@pytest.fixture
def opciones():
    return crear_opciones(api_key="sk-ant-falsa-para-pruebas")


# --- Herramientas permitidas ---

def test_las_herramientas_del_agente_son_las_6_de_andina():
    assert HERRAMIENTAS_AGENTE == tuple(f"mcp__andina__{n}" for n in HERRAMIENTAS_EXPUESTAS)
    assert len(HERRAMIENTAS_AGENTE) == 6


def test_ninguna_herramienta_integrada(opciones):
    assert opciones.tools == []  # [] = ninguna integrada (Bash, Read, Write, Edit, WebFetch, Agent, Skill...)


def test_solo_se_auto_aprueban_las_de_andina(opciones):
    assert opciones.allowed_tools == list(HERRAMIENTAS_AGENTE)
    assert all(h.startswith("mcp__andina__") for h in opciones.allowed_tools)


def test_nunca_bypass_permissions(opciones):
    assert opciones.permission_mode != "bypassPermissions"


def test_solo_el_servidor_andina(opciones):
    assert set(opciones.mcp_servers) == {"andina"}
    assert opciones.strict_mcp_config is True  # ignora .mcp.json del proyecto, MCP del usuario, plugins y conectores


# --- Sin configuraciones del proyecto ni del usuario ---

def test_no_carga_configuraciones_de_archivos(opciones):
    assert opciones.setting_sources == []  # ni usuario, ni proyecto (CLAUDE.md, .claude/), ni local
    assert opciones.skills == []
    assert opciones.agents == {}
    assert opciones.env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"


def test_trabaja_fuera_del_proyecto(opciones):
    cwd = Path(opciones.cwd).resolve()
    assert RAIZ not in (cwd, *cwd.parents), f"El agente corre dentro del proyecto: {cwd}"
    assert not (cwd / "CLAUDE.md").exists()
    assert not (cwd / ".claude").exists()


# --- Modelo y llave ---

def test_modelo_desde_config(opciones):
    assert opciones.model == config.ANTHROPIC_MODEL


def test_la_llave_sale_de_config(monkeypatch):
    monkeypatch.setattr(config, "requerir_api_key", lambda: "sk-ant-de-config")
    assert crear_opciones().env["ANTHROPIC_API_KEY"] == "sk-ant-de-config"


# --- El servidor es el de .mcp.json ---

def test_servidor_igual_que_en_mcp_json():
    entrada = json.loads((RAIZ / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["andina"]
    servidor = servidor_andina()
    assert servidor["type"] == entrada["type"]
    assert servidor["args"] == entrada["args"]
    assert servidor["env"]["PYTHONPATH"] == str(RAIZ)


def test_sin_andina_python_usa_el_python_del_agente(monkeypatch):
    monkeypatch.delenv("ANDINA_PYTHON", raising=False)
    assert servidor_andina()["command"] == sys.executable


def test_con_andina_python_usa_ese_interprete(monkeypatch):
    monkeypatch.setenv("ANDINA_PYTHON", "C:/venv/Scripts/python.exe")
    assert servidor_andina()["command"] == "C:/venv/Scripts/python.exe"


# --- Comprobación al arrancar ---

def test_pasa_con_exactamente_las_5():
    comprobar_herramientas(list(HERRAMIENTAS_AGENTE), CONECTADO)


def test_falla_si_sobra_una_integrada():
    with pytest.raises(ConfiguracionInsegura, match="Bash"):
        comprobar_herramientas([*HERRAMIENTAS_AGENTE, "Bash"], CONECTADO)


def test_falla_si_falta_una():
    with pytest.raises(ConfiguracionInsegura, match="procesar_reembolso"):
        comprobar_herramientas([h for h in HERRAMIENTAS_AGENTE if "reembolso" not in h], CONECTADO)


def test_falla_si_andina_no_esta_conectado():
    with pytest.raises(ConfiguracionInsegura, match="failed"):
        comprobar_herramientas(list(HERRAMIENTAS_AGENTE), [{"name": "andina", "status": "failed"}])


def test_falla_si_hay_otro_servidor():
    with pytest.raises(ConfiguracionInsegura, match="google_drive"):
        comprobar_herramientas(list(HERRAMIENTAS_AGENTE), [*CONECTADO, {"name": "google_drive", "status": "connected"}])


# --- Prompt de una sola fuente ---

def test_el_agente_usa_el_prompt_compartido(opciones):
    assert opciones.system_prompt["prompt"] == prompt.prompt_sistema()


def test_una_conversacion_reanudada_usa_el_prompt_actual(opciones):
    # Por defecto seguiría con el prompt grabado al empezar: reglas viejas y "Fecha de hoy" congelada (bitácora #50)
    assert opciones.system_prompt["type"] == "custom"
    assert opciones.system_prompt["snapshot"] is False


def test_el_chat_usa_la_misma_funcion():
    assert chat.prompt_sistema is prompt.prompt_sistema
    assert configuracion.prompt_sistema is prompt.prompt_sistema


def test_el_texto_del_prompt_esta_en_un_solo_archivo():
    # Se busca la primera línea del prompt (sin escribirla aquí, para que esta prueba no cuente como copia).
    frase = prompt.SISTEMA.splitlines()[0]
    archivos = [
        p.relative_to(RAIZ).as_posix()
        for p in RAIZ.rglob("*.py")
        if ".venv" not in p.parts and frase in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert archivos == ["asistente/prompt.py"], archivos


def test_el_prompt_pide_confirmar_el_reembolso():
    assert "Antes de usar procesar_reembolso" in prompt.SISTEMA
    assert "confirmación explícita" in prompt.SISTEMA
