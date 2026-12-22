"""Sesiones del agente (etapa 3.6, bitácora #50): se reanuda la memoria, nunca la identidad. Sin API ni CLI.

Que un proceso MCP nuevo empieza sin verificar se prueba con el servidor real en `tests/test_servidor_mcp.py`.
"""

import asyncio
import json
import subprocess
from pathlib import Path

import pytest
from claude_agent_sdk import ResultMessage

import config
from agente import consola
from agente.configuracion import HERRAMIENTAS_AGENTE, MATCHER_CONFIRMACION, crear_opciones
from agente.hooks import HERRAMIENTA_VERIFICAR, Auditoria, crear_hook_reverificacion
from agente.sesiones import MAX_NOMBRE, RUTA_SESIONES, ErrorSesiones, NombreInvalido, RegistroSesiones

RAIZ = Path(__file__).resolve().parent.parent
ID_A = "11111111-1111-4111-8111-111111111111"
ID_B = "22222222-2222-4222-8222-222222222222"
MARTA = {"email": "marta.salazar@example.com", "numero_pedido": "PED-0008"}


@pytest.fixture
def registro(tmp_path):
    return RegistroSesiones(tmp_path / "registros" / "sesiones.json")


RECURSOS = "ListMcpResourcesTool|ReadMcpResourceTool"


def matchers(opciones) -> list[str]:
    return [m.matcher for m in opciones.hooks["PreToolUse"]]


def hook_de(opciones, matcher: str):
    """El callback PreToolUse de ese matcher (por nombre, no por posición)."""
    (m,) = [m for m in opciones.hooks["PreToolUse"] if m.matcher == matcher]
    return m.hooks[0]


# --- Opciones ---

def test_conversacion_normal_no_reanuda_ni_bifurca():
    opciones = crear_opciones(api_key="sk-falsa")
    assert opciones.resume is None
    assert opciones.fork_session is False
    assert matchers(opciones) == [MATCHER_CONFIRMACION, RECURSOS]


@pytest.mark.parametrize("bifurcar", [False, True])
def test_opciones_al_reanudar_y_al_bifurcar(bifurcar):
    opciones = crear_opciones(api_key="sk-falsa", reanudar=ID_A, bifurcar=bifurcar, mensajes=[])
    assert opciones.resume == ID_A
    assert opciones.fork_session is bifurcar
    assert opciones.continue_conversation is False
    # La confirmación (reembolso y cancelación) sigue, y se suma la reverificación, que también falla cerrado
    assert matchers(opciones) == [MATCHER_CONFIRMACION, RECURSOS, HERRAMIENTA_VERIFICAR]
    assert all(m.on_failure == "block" for m in opciones.hooks["PreToolUse"])


def test_reanudar_no_cambia_el_minimo_privilegio():
    normal = crear_opciones(api_key="sk-falsa")
    reanudada = crear_opciones(api_key="sk-falsa", reanudar=ID_A, bifurcar=True, mensajes=[])
    distintos = {c for c in vars(normal) if getattr(normal, c) != getattr(reanudada, c)}
    assert distintos == {"resume", "fork_session", "hooks"}
    assert reanudada.allowed_tools == list(HERRAMIENTAS_AGENTE)


def test_bifurcar_exige_el_origen():
    with pytest.raises(ValueError, match="origen"):
        crear_opciones(api_key="sk-falsa", bifurcar=True)


# --- Registro de nombres ---

def test_guardar_buscar_y_listar(registro):
    assert registro.listar() == []
    registro.guardar("envio-tarde", ID_A)
    registro.guardar("Envio-Tarde-B", ID_B, origen="envio-tarde")
    assert registro.buscar("ENVIO-tarde").session_id == ID_A
    assert [(s.nombre, s.origen) for s in registro.listar()] == [
        ("envio-tarde", None), ("envio-tarde-b", "envio-tarde"),
    ]


def test_solo_guarda_el_id_la_fecha_y_el_origen(registro):
    registro.guardar("a", ID_A)
    assert set(json.loads(registro.ruta.read_text(encoding="utf-8"))["a"]) == {"session_id", "fecha", "origen"}


def test_nombre_inexistente(registro):
    with pytest.raises(ErrorSesiones, match="No hay una conversación guardada con el nombre 'nada'"):
        registro.buscar("nada")


@pytest.mark.parametrize("nombre", ["", "-a", "con espacio", "ana@example.com", "../fuera", "a" * (MAX_NOMBRE + 1)])
def test_nombre_invalido(registro, nombre):
    with pytest.raises(NombreInvalido):
        registro.guardar(nombre, ID_A)
    assert not registro.ruta.exists()


def test_un_nombre_no_pisa_otra_conversacion(registro):
    registro.guardar("a", ID_A)
    with pytest.raises(NombreInvalido, match="Ya hay otra"):
        registro.guardar("a", ID_B)
    assert registro.buscar("a").session_id == ID_A


def test_volver_a_guardar_la_misma_conserva_el_origen(registro):
    registro.guardar("a-b1", ID_B, origen="a")
    assert registro.guardar("a-b1", ID_B).origen == "a"


def test_nombre_automatico(registro):
    assert registro.nombre_libre() == "sesion-1"
    registro.guardar("sesion-1", ID_A)
    assert registro.nombre_libre() == "sesion-2"
    assert registro.nombre_libre("sesion-1") == "sesion-1-b1"
    registro.guardar(registro.nombre_libre("x" * MAX_NOMBRE), ID_B)  # recortado: sigue siendo válido


@pytest.mark.parametrize("contenido", ["{roto", "[]", '{"a": 1}', '{"a": {"otro": 1}}'])
def test_un_archivo_danado_se_avisa_y_no_se_sobrescribe(registro, contenido):
    registro.ruta.parent.mkdir()
    registro.ruta.write_text(contenido, encoding="utf-8")
    with pytest.raises(ErrorSesiones, match="No se pudo leer"):
        registro.listar()
    with pytest.raises(ErrorSesiones, match="No se pudo leer"):
        registro.guardar("b", ID_A)
    assert registro.ruta.read_text(encoding="utf-8") == contenido


def test_el_archivo_de_sesiones_esta_fuera_de_git():
    resultado = subprocess.run(["git", "check-ignore", "-q", str(RUTA_SESIONES)], cwd=RAIZ)
    assert resultado.returncode == 0


# --- Reverificación: solo con lo escrito después de reanudar ---

def verificar(mensajes, entrada=MARTA, herramienta=HERRAMIENTA_VERIFICAR, auditoria=None) -> dict:
    datos = {"hook_event_name": "PreToolUse", "session_id": ID_A, "tool_name": herramienta, "tool_input": entrada}
    return asyncio.run(crear_hook_reverificacion(mensajes, auditoria)(datos, "toolu_1", {"signal": None}))


def es_bloqueo(resultado: dict) -> bool:
    return resultado.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


@pytest.mark.parametrize("mensajes", [
    [],
    ["¿Cómo va mi pedido?"],
    ["Mi correo es marta.salazar@example.com"],  # falta el pedido
    ["Es el PED-0008"],  # falta el email
    ["otra.marta.salazar@example.com, PED-0008"],  # otro email que contiene al esperado
    ["marta.salazar@example.com, PED-0080"],  # otro pedido
    ["marta.salazar@example.com y tengo otro: ana.8@example.com"],  # el 8 es de un email
])
def test_datos_que_el_cliente_no_repitio_bloquean(mensajes):
    assert es_bloqueo(verificar(mensajes))


@pytest.mark.parametrize("mensajes", [
    ["Marta.Salazar@Example.com, pedido PED-0008."],
    ["mi correo es marta.salazar@example.com.", "el ped 8"],
    ["marta.salazar@example.com", "8"],
])
def test_datos_escritos_de_nuevo_pasan(mensajes):
    assert verificar(mensajes) == {}


def test_la_reverificacion_no_toca_otras_herramientas():
    assert verificar([], herramienta="mcp__andina__buscar_pedidos") == {}


def test_el_bloqueo_se_audita_con_el_email_enmascarado(tmp_path):
    auditoria = Auditoria(tmp_path / "auditoria.log")
    verificar(["hola"], auditoria=auditoria)
    linea = auditoria.ruta.read_text(encoding="utf-8")
    assert json.loads(linea)["evento"] == "reverificacion_bloqueada"
    assert "marta.salazar" not in linea


# --- Consola, con un cliente del SDK falso ---

class ClienteFalso:
    """Responde sin modelo. El session_id sale de las opciones, como en el SDK: igual al reanudar, nuevo al bifurcar."""

    conexiones: list = []

    def __init__(self, options):
        self.opciones = options
        self.conexiones.append(options)
        n = len(self.conexiones)
        nuevo = f"{n:08d}-0000-4000-8000-000000000000"
        self.session_id = options.resume if options.resume and not options.fork_session else nuevo

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def query(self, mensaje):
        if mensaje == "falla":
            raise ConnectionError("se cayó")

    async def receive_response(self):
        yield ResultMessage(
            subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1, session_id=self.session_id
        )


@pytest.fixture
def usar_consola(monkeypatch, registro):
    """Corre la consola con estas entradas; al acabarse, la entrada estándar se cierra (EOF)."""
    monkeypatch.setattr(ClienteFalso, "conexiones", [])
    monkeypatch.setattr(consola, "ClaudeSDKClient", ClienteFalso)
    monkeypatch.setattr(consola, "historial_existe", lambda _: True)
    monkeypatch.setattr(config, "requerir_api_key", lambda: "sk-falsa")

    async def inspeccion(_):
        return list(HERRAMIENTAS_AGENTE), [{"name": "andina", "status": "connected"}]

    monkeypatch.setattr(consola, "inspeccionar", inspeccion)

    def correr(*entradas):
        pendientes = iter(entradas)

        def entrada(_=""):
            try:
                return next(pendientes)
            except StopIteration:
                raise EOFError from None

        monkeypatch.setattr("builtins.input", entrada)
        codigo = asyncio.run(consola.conversar(registro))
        assert next(pendientes, None) is None, "La consola terminó antes de leer todas las entradas"
        return codigo

    return correr


def test_al_salir_guarda_con_el_nombre_elegido(usar_consola, registro):
    assert usar_consola("hola", "/salir", "Con Tilde á", "envio") == 0  # el primero no vale: vuelve a preguntar
    assert [s.nombre for s in registro.listar()] == ["envio"]


def test_enter_usa_el_nombre_automatico(usar_consola, registro):
    usar_consola("hola", "/nuevo", "", "hola", "/salir", "")
    assert [s.nombre for s in registro.listar()] == ["sesion-1", "sesion-2"]


def test_sin_mensajes_no_guarda(usar_consola, registro):
    usar_consola("/nuevo", "/salir")
    assert registro.listar() == []


def test_si_la_consola_se_corta_guarda_sin_preguntar(usar_consola, registro):
    usar_consola("hola")
    assert [s.nombre for s in registro.listar()] == ["sesion-1"]


def test_si_el_sdk_falla_guarda_lo_que_habia(usar_consola, registro):
    with pytest.raises(ConnectionError):
        usar_consola("hola", "falla")
    assert [s.nombre for s in registro.listar()] == ["sesion-1"]


def test_reanudar_sigue_la_misma_sesion(usar_consola, registro, capsys):
    registro.guardar("envio", ID_A)
    usar_consola("/reanudar envio", "hola", "/salir")  # conserva el nombre: no pregunta
    _, reanudada = ClienteFalso.conexiones  # Conexión nueva = proceso MCP nuevo = sin verificar
    assert (reanudada.resume, reanudada.fork_session) == (ID_A, False)
    assert [(s.nombre, s.session_id) for s in registro.listar()] == [("envio", ID_A)]
    assert "La identidad no se reanuda" in capsys.readouterr().out


def test_bifurcar_no_cambia_la_original(usar_consola, registro):
    original = registro.guardar("envio", ID_A)
    usar_consola("/bifurcar envio", "hola", "/salir", "")
    _, copia = ClienteFalso.conexiones
    assert (copia.resume, copia.fork_session) == (ID_A, True)
    assert registro.buscar("envio") == original
    bifurcada = registro.buscar("envio-b1")
    assert bifurcada.origen == "envio"
    assert bifurcada.session_id != ID_A


def test_el_hook_ve_lo_que_se_escribe_en_la_consola(usar_consola, registro):
    registro.guardar("envio", ID_A)
    usar_consola("mi correo es marta.salazar@example.com, PED-0008", "/reanudar envio", "", "hola", "/salir")
    hook = hook_de(ClienteFalso.conexiones[1], HERRAMIENTA_VERIFICAR)
    datos = {"tool_name": HERRAMIENTA_VERIFICAR, "tool_input": MARTA}
    assert es_bloqueo(asyncio.run(hook(datos, None, None)))  # los datos son de la conversación anterior

    usar_consola("/reanudar envio", "marta.salazar@example.com, PED-0008", "/salir")
    hook = hook_de(ClienteFalso.conexiones[-1], HERRAMIENTA_VERIFICAR)
    assert asyncio.run(hook(datos, None, None)) == {}


@pytest.mark.parametrize("comando", ["/reanudar nada", "/bifurcar nada", "/reanudar"])
def test_un_nombre_que_no_sirve_no_cierra_la_conversacion(usar_consola, capsys, comando):
    usar_consola("hola", comando, "sigo aquí", "/salir", "")
    assert len(ClienteFalso.conexiones) == 1
    assert "nombre" in capsys.readouterr().out


def test_historial_borrado_se_avisa_y_no_cierra(usar_consola, registro, monkeypatch, capsys):
    registro.guardar("vieja", ID_A)
    monkeypatch.setattr(consola, "historial_existe", lambda _: False)
    usar_consola("/reanudar vieja", "/salir")
    assert len(ClienteFalso.conexiones) == 1
    assert "ya no está en este equipo" in capsys.readouterr().out


def test_sesiones_lista_nombres_sin_mostrar_ids(usar_consola, registro, capsys):
    registro.guardar("envio", ID_A)
    registro.guardar("envio-b1", ID_B, origen="envio")
    usar_consola("/sesiones", "/salir")
    salida = capsys.readouterr().out
    assert "envio-b1" in salida and "(desde envio)" in salida
    assert ID_A not in salida
