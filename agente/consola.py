"""Chat de consola del agente (Claude Agent SDK + servidor MCP andina). Como chat.py, pero por la puerta MCP.

Uso:  python -m agente
Comandos:
  /nuevo              reinicia la conversación (y la identidad verificada)
  /sesiones           lista las conversaciones guardadas
  /reanudar <nombre>  sigue una conversación guardada (hay que verificar la identidad otra vez)
  /bifurcar <nombre>  empieza una conversación nueva desde una guardada, sin cambiar la original
  /salir              termina
"""

import asyncio
import json
import sys
from dataclasses import dataclass, field
from typing import Callable

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeSDKClient,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
    get_session_info,
)

from asistente.arranque import ErrorArranque, comprobar_arranque

from .configuracion import (
    CARPETA_TRABAJO,
    ConfiguracionInsegura,
    comprobar_herramientas,
    crear_opciones,
    inspeccionar,
)
from .hooks import RUTA_AUDITORIA
from .sesiones import ErrorSesiones, NombreInvalido, RegistroSesiones

AYUDA = "Comandos: /nuevo, /sesiones, /reanudar <nombre>, /bifurcar <nombre>, /salir."
AVISO_IDENTIDAD = "La identidad no se reanuda: hay que verificarla de nuevo."


@dataclass
class Conversacion:
    """Una conversación abierta en la consola. Por defecto, una nueva."""

    nombre: str | None = None  # Solo si se reanudó: conserva su nombre
    origen: str | None = None  # Solo si se bifurcó: nombre de la original
    reanudar: str | None = None  # session_id del que parte
    session_id: str | None = None  # El suyo; se conoce con la primera respuesta
    mensajes: list[str] = field(default_factory=list)  # Lo que escribió el cliente desde que se abrió
    cortada: bool = True  # False cuando termina con un comando: solo entonces se puede preguntar el nombre

    def opciones(self):
        return crear_opciones(reanudar=self.reanudar, bifurcar=self.origen is not None, mensajes=self.mensajes)


async def leer(texto: str) -> str:
    return (await asyncio.to_thread(input, texto)).strip()


@dataclass
class Respuesta:
    """Lo que contestó el agente en un turno."""

    texto: str
    es_error: bool = False
    costo_usd: float = 0.0  # Acumulado de la conversación, según el SDK


def mostrar_herramienta(nombre: str, entrada: dict) -> None:
    print(f"  [herramienta] {nombre}({json.dumps(entrada, ensure_ascii=False)})")


async def enviar(
    cliente: ClaudeSDKClient,
    conversacion: Conversacion,
    mensaje: str,
    al_usar_herramienta: Callable[[str, dict], None] = mostrar_herramienta,
) -> Respuesta:
    """Envía un mensaje y espera la respuesta completa. La usan la consola y `evals/conversaciones.py`.

    Vuelve a comprobar las herramientas en cada turno.
    """
    conversacion.mensajes.append(mensaje)  # Antes de enviarlo: lo lee el hook de reverificación
    await cliente.query(mensaje)
    textos: list[str] = []
    respuesta = Respuesta("")
    async for m in cliente.receive_response():
        if isinstance(m, SystemMessage) and m.subtype == "init":
            # Llega antes de que el modelo responda: si algo cambió, se corta aquí.
            comprobar_herramientas(m.data.get("tools", []), m.data.get("mcp_servers", []))
        elif isinstance(m, AssistantMessage):
            for bloque in m.content:
                if isinstance(bloque, ToolUseBlock):
                    al_usar_herramienta(bloque.name, bloque.input)
                elif isinstance(bloque, TextBlock) and bloque.text.strip():
                    textos.append(bloque.text.strip())
        elif isinstance(m, ResultMessage):
            conversacion.session_id = m.session_id  # En una bifurcación, el id nuevo
            respuesta.costo_usd = m.total_cost_usd or respuesta.costo_usd
            if m.is_error:
                respuesta.es_error = True
                textos.append(f"(Error: {m.result or m.subtype})")
    respuesta.texto = " ".join(textos) or "(Sin respuesta.)"
    return respuesta


async def responder(cliente: ClaudeSDKClient, conversacion: Conversacion, mensaje: str) -> None:
    """Envía un mensaje del cliente y muestra la respuesta."""
    respuesta = await enviar(cliente, conversacion, mensaje)
    print(f"Asistente: {respuesta.texto}\n")


def historial_existe(session_id: str) -> bool:
    """El SDK borra los historiales viejos (30 días por defecto): el nombre puede seguir y la conversación no."""
    return get_session_info(session_id, directory=str(CARPETA_TRABAJO)) is not None


def abrir_guardada(registro: RegistroSesiones, comando: str, nombre: str) -> Conversacion:
    """La conversación para /reanudar o /bifurcar. Lanza ErrorSesiones si no se puede abrir."""
    if not nombre:
        raise ErrorSesiones(f"Falta el nombre: {comando} <nombre>. Usa /sesiones para verlos.")
    guardada = registro.buscar(nombre)
    if not historial_existe(guardada.session_id):
        raise ErrorSesiones(f"El historial de '{guardada.nombre}' ya no está en este equipo: no se puede recuperar.")
    if comando == "/bifurcar":
        return Conversacion(origen=guardada.nombre, reanudar=guardada.session_id)
    return Conversacion(nombre=guardada.nombre, reanudar=guardada.session_id)


def mostrar_sesiones(registro: RegistroSesiones) -> None:
    sesiones = registro.listar()
    if not sesiones:
        print("(No hay conversaciones guardadas)\n")
        return
    for s in sesiones:
        origen = f"  (desde {s.origen})" if s.origen else ""
        print(f"  {s.nombre}  {s.fecha.replace('T', ' ')}{origen}")
    print()


async def atender(cliente: ClaudeSDKClient, conversacion: Conversacion, registro: RegistroSesiones) -> Conversacion | None:
    """Atiende una conversación hasta que termina. Devuelve la siguiente, o None para salir."""
    while True:
        try:
            mensaje = await leer("Tú: ")
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if not mensaje:
            continue
        comando, _, argumento = mensaje.partition(" ")
        siguiente: Conversacion | None = None
        if comando in ("/sesiones", "/reanudar", "/bifurcar"):
            try:
                if comando == "/sesiones":
                    mostrar_sesiones(registro)
                    continue
                siguiente = abrir_guardada(registro, comando, argumento.strip())
            except ErrorSesiones as e:
                print(f"{e}\n")  # La conversación actual sigue abierta
                continue
        elif mensaje == "/nuevo":
            siguiente = Conversacion()
        elif mensaje != "/salir":
            await responder(cliente, conversacion, mensaje)
            continue
        conversacion.cortada = False
        return siguiente


async def guardar(conversacion: Conversacion, registro: RegistroSesiones) -> None:
    """Guarda el session_id con un nombre corto. Sin mensajes no hay nada que guardar."""
    if conversacion.session_id is None:
        return
    try:
        nombre = conversacion.nombre or registro.nombre_libre(conversacion.origen)
        preguntar = conversacion.nombre is None and not conversacion.cortada
        while True:
            elegido = nombre
            if preguntar:
                try:
                    elegido = await leer(f"Nombre corto para guardarla, sin datos del cliente (Enter = {nombre}): ") or nombre
                except (EOFError, KeyboardInterrupt):
                    preguntar = False
            try:
                guardada = registro.guardar(elegido, conversacion.session_id, conversacion.origen)
            except NombreInvalido as e:
                if not preguntar:
                    raise
                print(e)
                continue
            print(f"(Conversación guardada como '{guardada.nombre}')")
            return
    except ErrorSesiones as e:
        print(f"No se guardó la conversación (session_id {conversacion.session_id}). {e}")


def anunciar(conversacion: Conversacion) -> None:
    if conversacion.origen:
        print(f"\n(Conversación nueva desde '{conversacion.origen}'; la original no cambia. {AVISO_IDENTIDAD})\n")
    elif conversacion.nombre:
        print(f"\n(Conversación '{conversacion.nombre}' reanudada. {AVISO_IDENTIDAD})\n")
    else:
        print("\n(Conversación reiniciada: hay que volver a verificar la identidad)\n")


async def conversar(registro: RegistroSesiones | None = None) -> int:
    registro = registro or RegistroSesiones()
    # Fallar rápido (#57): sin base al día o sin la llave, el servidor MCP fallaría a mitad de la charla.
    try:
        comprobar_arranque()
    except ErrorArranque as e:
        print(f"Error: {e}")
        return 1
    try:
        opciones = crear_opciones()
    except RuntimeError as e:  # Falta ANTHROPIC_API_KEY
        print(e)
        return 1

    print("Comprobando la configuración del agente…")
    herramientas, servidores = await inspeccionar(opciones)
    try:
        comprobar_herramientas(herramientas, servidores)
    except ConfiguracionInsegura as e:
        print(f"Error: {e}")
        return 1
    print(f"OK: solo ve las {len(herramientas)} herramientas de andina.")
    print(f"Auditoría de herramientas: {RUTA_AUDITORIA}\n")
    print(f"Helpdesk de pedidos — agente (Agent SDK + MCP andina).\n{AYUDA}\n")

    conversacion: Conversacion | None = Conversacion()
    while conversacion is not None:
        actual = conversacion
        try:
            # Cada conexión arranca su propio proceso del servidor MCP: una Sesion nueva (identidad e intentos, #45).
            # También al reanudar o bifurcar: vuelve el historial, no la identidad (#50).
            async with ClaudeSDKClient(options=actual.opciones()) as cliente:
                conversacion = await atender(cliente, actual, registro)
        except ConfiguracionInsegura as e:
            print(f"Error: {e}")
            return 1
        finally:
            await guardar(actual, registro)
        if conversacion is not None:
            anunciar(conversacion)
    return 0


def main() -> None:
    sys.exit(asyncio.run(conversar()))
