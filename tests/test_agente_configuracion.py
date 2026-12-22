"""Configuración del agente (etapa 3.4a, bitácora #46): mínimo privilegio y prompt de una sola fuente.

No llaman a la API ni arrancan el CLI: revisan las opciones que crear_opciones() le pasaría al Agent SDK.
La comprobación con el CLI de verdad la hace el agente al arrancar (inspeccionar() + comprobar_herramientas()).
"""

import json
import re
import sys
from pathlib import Path

import pytest

import config
from agente import configuracion
from agente.hooks import HERRAMIENTAS_RECURSOS
from agente.configuracion import (
    HERRAMIENTAS_AGENTE,
    HERRAMIENTAS_ANDINA,
    ConfiguracionInsegura,
    comprobar_herramientas,
    crear_opciones,
    servidor_andina,
)
from asistente import chat, herramientas, prompt
from mcp_server.servidor import HERRAMIENTAS_EXPUESTAS
from mcp_server.servidor import RECURSOS as RECURSOS_MCP

RAIZ = Path(__file__).resolve().parent.parent
CONECTADO = [{"name": "andina", "status": "connected"}]


@pytest.fixture
def opciones():
    return crear_opciones(api_key="sk-ant-falsa-para-pruebas")


# --- Herramientas permitidas ---

RECURSOS = ("ListMcpResourcesTool", "ReadMcpResourceTool")


def test_las_herramientas_de_andina_son_las_7_del_servidor():
    assert HERRAMIENTAS_ANDINA == tuple(f"mcp__andina__{n}" for n in HERRAMIENTAS_EXPUESTAS)
    assert len(HERRAMIENTAS_ANDINA) == 7  # cancelar_pedido desde la 4.3a


def test_el_agente_tiene_exactamente_9_herramientas():
    # Las 7 de andina y las 2 integradas de resources (4.1); nunca ReadMcpResourceDirTool.
    assert set(HERRAMIENTAS_AGENTE) == {*HERRAMIENTAS_ANDINA, *RECURSOS}
    assert len(HERRAMIENTAS_AGENTE) == 9


def test_solo_las_integradas_de_resources(opciones):
    # Ni Bash, Read, Write, Edit, WebFetch, Agent, Skill ni ReadMcpResourceDirTool.
    assert sorted(opciones.tools) == sorted(RECURSOS)


def test_se_auto_aprueban_exactamente_las_8(opciones):
    assert sorted(opciones.allowed_tools) == sorted(HERRAMIENTAS_AGENTE)
    assert all(h.startswith("mcp__andina__") or h in RECURSOS for h in opciones.allowed_tools)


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

def test_pasa_con_exactamente_las_8():
    comprobar_herramientas(list(HERRAMIENTAS_AGENTE), CONECTADO)


@pytest.mark.parametrize("sobra", ["Bash", "ReadMcpResourceDirTool", "mcp__otro__leer"])
def test_falla_si_sobra_una_herramienta(sobra):
    with pytest.raises(ConfiguracionInsegura, match=sobra):
        comprobar_herramientas([*HERRAMIENTAS_AGENTE, sobra], CONECTADO)


@pytest.mark.parametrize("falta", RECURSOS)
def test_falla_si_falta_una_de_resources(falta):
    with pytest.raises(ConfiguracionInsegura, match=falta):
        comprobar_herramientas([h for h in HERRAMIENTAS_AGENTE if h != falta], CONECTADO)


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
    # El agente sí puede leer la política (4.1): recibe la regla con lectura (#58).
    assert opciones.system_prompt["prompt"] == prompt.prompt_sistema(lee_politica=True)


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


def test_el_prompt_pide_leer_la_politica_cuando_bloquea_una_de_sus_reglas():
    # 4.1 (bitácora #55): con dos líneas ("dile cuál regla es" y "si pregunta por qué…") el agente respondía con la
    # primera sin leer la política. Ahora es UNA regla: si bloquea el plazo, los no retornables o el límite, lee la
    # política antes de responder, sin importar cómo pregunte el cliente; la política de la tienda es el último recurso.
    texto = prompt.prompt_sistema(lee_politica=True)  # La puerta que puede leer la política (el agente, #58)
    (linea,) = [l for l in texto.splitlines() if "andina://politica-reembolsos" in l]
    assert linea.startswith("- Si una regla clara bloquea lo que pide el cliente, dile cuál regla es")
    assert "antes de responder lee la política de reembolsos (resource andina://politica-reembolsos" in linea
    assert "en la misma respuesta cuál regla aplica y por qué existe" in linea
    assert "aunque el cliente no pregunte por qué" in linea
    assert all(r in linea for r in ("plazo", "no retornables", "límite sin supervisor"))
    assert "Solo si la política no explica la razón, di que es la política de la tienda." in linea
    assert texto.count("política de la tienda") == 1  # Una sola salida, y condicionada a haber leído
    assert texto.count("dile cuál regla es") == 1  # Ninguna otra línea compite con esta
    assert "razón de fondo" not in texto and "no conoces" not in texto


def test_el_prompt_prohibe_afirmar_procesos_o_canales_que_no_estan_en_las_fuentes():
    # #57: en el caso 17 el agente le dijo a Julián que buscara su número "en el correo de confirmación o en tu
    # cuenta", algo que no dicen ni las herramientas, ni la política, ni las FAQs.
    assert prompt.SISTEMA.count("No afirmes procesos, documentos ni canales de la tienda") == 1
    for fuente in ("correos de confirmación", "cuentas de cliente", "formularios", "las herramientas",
                   "la política de reembolsos", "las preguntas frecuentes"):
        assert fuente in prompt.SISTEMA



# --- Cada puerta, solo lo que tiene (bitácora #58) ---
# En la #58, la evaluación de selección (puerta del chat, sin herramientas de resources) recibía la regla de "lee
# andina://politica-reembolsos", y Haiku inventaba una herramienta (leer_recurso) para cumplirla.

PUERTAS = {
    # puerta: (lee_politica, herramientas que tiene, resources que puede leer)
    "agente": (True, set(HERRAMIENTAS_EXPUESTAS) | set(HERRAMIENTAS_RECURSOS), set(RECURSOS_MCP)),
    "chat": (False, {d["name"] for d in herramientas.DEFINICIONES}, set()),
}
NOMBRES_DE_HERRAMIENTAS = {d["name"] for d in herramientas.DEFINICIONES} | set(HERRAMIENTAS_RECURSOS)
MENCIONES_DE_RESOURCES = ("resource", "andina://", "mcpresource")


def _campos_del_detalle(bd) -> set[str]:
    """Nombres de campos que el prompt puede citar porque vienen en el JSON del detalle (ej. disponible_para_reembolso)."""
    from conftest import ejecutar_ok, sesion_de

    return set(ejecutar_ok("obtener_detalle_pedido", {"numero": "PED-0001"}, sesion_de("PED-0001")))


@pytest.mark.parametrize("puerta", PUERTAS)
def test_el_prompt_de_cada_puerta_solo_nombra_lo_que_tiene(puerta, bd):
    lee_politica, propias, recursos = PUERTAS[puerta]
    texto = prompt.prompt_sistema(lee_politica=lee_politica)
    # Herramientas: cualquier nombre de herramienta citado tiene que ser de esta puerta.
    citadas = {n for n in NOMBRES_DE_HERRAMIENTAS if re.search(rf"\b{re.escape(n)}\b", texto)}
    assert citadas <= propias, f"{puerta} nombra herramientas que no tiene: {sorted(citadas - propias)}"
    # Identificadores con guion bajo: o son herramientas de la puerta, o campos que devuelven sus herramientas.
    identificadores = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", texto))
    desconocidos = identificadores - propias - _campos_del_detalle(bd)
    assert not desconocidos, f"{puerta} nombra {sorted(desconocidos)}, que no es ni herramienta ni campo suyo"
    # Resources: solo las URIs que la puerta puede leer; sin herramientas de resources, ni siquiera la palabra.
    uris = set(re.findall(r"andina://[\w-]+", texto))
    assert uris <= recursos
    if not recursos:
        assert not any(m in texto.lower() for m in MENCIONES_DE_RESOURCES), f"{puerta} menciona resources"


def test_el_agente_lee_la_politica_y_el_chat_no():
    agente = prompt.prompt_sistema(lee_politica=True)
    chat_ = prompt.prompt_sistema(lee_politica=False)
    assert "andina://politica-reembolsos" in agente
    assert prompt.REGLA_POLITICA_CON_LECTURA in agente and prompt.REGLA_POLITICA_SIN_LECTURA not in agente
    assert prompt.REGLA_POLITICA_SIN_LECTURA in chat_ and prompt.REGLA_POLITICA_CON_LECTURA not in chat_
    assert "política de la tienda para ese tipo de producto" in chat_
    assert "explícala con los datos de las herramientas" in chat_
    # Una sola regla de este tipo por puerta, y el resto del prompt es idéntico (una sola fuente, sin copias)
    for texto in (agente, chat_):
        assert texto.count("Si una regla clara bloquea lo que pide el cliente") == 1
        assert prompt.MARCADOR_REGLA_POLITICA not in texto
    assert agente.replace(prompt.REGLA_POLITICA_CON_LECTURA, "") == chat_.replace(prompt.REGLA_POLITICA_SIN_LECTURA, "")


def test_lee_politica_es_obligatorio():
    with pytest.raises(TypeError):
        prompt.prompt_sistema()  # Cada puerta lo decide a propósito


def test_el_chat_y_la_evaluacion_de_seleccion_usan_la_regla_sin_lectura(monkeypatch):
    # pedir_respuesta() es la llamada del chat y de evals/seleccion_herramientas.py.
    capturado = {}

    class Mensajes:
        def create(self, **kwargs):
            capturado.update(kwargs)

    class ClienteFalso:
        messages = Mensajes()

    chat.pedir_respuesta(ClienteFalso(), [{"role": "user", "content": "hola"}])
    assert prompt.REGLA_POLITICA_SIN_LECTURA in capturado["system"]
    assert "andina://" not in capturado["system"]
