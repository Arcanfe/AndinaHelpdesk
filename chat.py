"""Chat en terminal para probar las funciones del helpdesk conversando con Claude.

Uso:  python chat.py
Comandos:  /nuevo  reinicia la conversación  |  /salir  termina
"""

import json
import sys

import anthropic

from asistente import AsistenteHelpdesk


def mostrar_herramienta(nombre: str, entrada: dict) -> None:
    print(f"  [herramienta] {nombre}({json.dumps(entrada, ensure_ascii=False)})")


def mostrar_bloqueo(nombre: str, motivo: str) -> None:
    print(f"  [regla] BLOQUEADO {nombre}: {motivo}")


def main() -> None:
    try:
        asistente = AsistenteHelpdesk(
            al_usar_herramienta=mostrar_herramienta, al_bloquear_regla=mostrar_bloqueo
        )
    except RuntimeError as e:
        print(e)
        sys.exit(1)

    print("Helpdesk de pedidos — chat con Claude. Escribe /nuevo para reiniciar o /salir para terminar.\n")
    while True:
        try:
            mensaje = input("Tú: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not mensaje:
            continue
        if mensaje == "/salir":
            break
        if mensaje == "/nuevo":
            asistente.reiniciar()
            print("(Conversación reiniciada)\n")
            continue

        try:
            print(f"Asistente: {asistente.enviar(mensaje)}\n")
        except anthropic.AuthenticationError:
            print("Error: la llave de la API no es válida. Revisa ANTHROPIC_API_KEY en .env\n")
            break
        except anthropic.RateLimitError:
            print("Error: se alcanzó el límite de uso de la API. Espera un momento e intenta de nuevo.\n")
        except anthropic.APIConnectionError:
            print("Error: no hay conexión con la API de Claude. Revisa tu internet.\n")
        except anthropic.APIStatusError as e:
            print(f"Error de la API ({e.status_code}): {e.message}\n")


if __name__ == "__main__":
    main()
