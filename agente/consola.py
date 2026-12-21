"""Chat de consola del agente (Claude Agent SDK + servidor MCP andina). Como chat.py, pero por la puerta MCP.

Uso:  python -m agente
Comandos:  /nuevo  reinicia la conversación (y la identidad verificada)  |  /salir  termina
"""

import asyncio
import json
import sys

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeSDKClient,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
)

from .configuracion import ConfiguracionInsegura, comprobar_herramientas, crear_opciones, inspeccionar
from .hooks import RUTA_AUDITORIA


async def responder(cliente: ClaudeSDKClient, mensaje: str) -> None:
    """Envía un mensaje del cliente y muestra la respuesta. Vuelve a comprobar las herramientas en cada turno."""
    await cliente.query(mensaje)
    textos: list[str] = []
    async for m in cliente.receive_response():
        if isinstance(m, SystemMessage) and m.subtype == "init":
            # Llega antes de que el modelo responda: si algo cambió, se corta aquí.
            comprobar_herramientas(m.data.get("tools", []), m.data.get("mcp_servers", []))
        elif isinstance(m, AssistantMessage):
            for bloque in m.content:
                if isinstance(bloque, ToolUseBlock):
                    print(f"  [herramienta] {bloque.name}({json.dumps(bloque.input, ensure_ascii=False)})")
                elif isinstance(bloque, TextBlock) and bloque.text.strip():
                    textos.append(bloque.text.strip())
        elif isinstance(m, ResultMessage) and m.is_error:
            textos.append(f"(Error: {m.result or m.subtype})")
    print(f"Asistente: {' '.join(textos) or '(Sin respuesta.)'}\n")


async def conversar() -> int:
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
    print("Helpdesk de pedidos — agente (Agent SDK + MCP andina). Escribe /nuevo para reiniciar o /salir para terminar.\n")

    while True:
        # Cada conexión arranca su propio proceso del servidor MCP: una Sesion nueva (identidad e intentos, #45).
        async with ClaudeSDKClient(options=crear_opciones()) as cliente:
            while True:
                try:
                    mensaje = (await asyncio.to_thread(input, "Tú: ")).strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    return 0
                if not mensaje:
                    continue
                if mensaje == "/salir":
                    return 0
                if mensaje == "/nuevo":
                    print("(Conversación reiniciada: hay que volver a verificar la identidad)\n")
                    break
                try:
                    await responder(cliente, mensaje)
                except ConfiguracionInsegura as e:
                    print(f"Error: {e}")
                    return 1


def main() -> None:
    sys.exit(asyncio.run(conversar()))
