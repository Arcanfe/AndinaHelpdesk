"""Conversación con Claude usando las herramientas de la aplicación.

No depende de la interfaz: la terminal (chat.py) la usa hoy y una web podría usarla mañana.
"""

from datetime import date
from typing import Any, Callable

import anthropic

import config

from . import herramientas

MAX_PASOS_POR_MENSAJE = 10  # Evita bucles infinitos de herramientas

SISTEMA = """Eres el asistente del helpdesk de una tienda de venta de productos.
Ayudas a los agentes de soporte a consultar los pedidos que los clientes le han hecho a la tienda y a resolver sus casos.

- Responde en español, de forma breve y clara.
- Usa siempre las herramientas para obtener datos de pedidos. Nunca inventes pedidos, estados, fechas ni montos.
- Si no encuentras lo que se busca, dilo y sugiere qué dato adicional pedirle al cliente.
- Los montos están en pesos colombianos (COP).
- Si detectas algo relevante para el caso (por ejemplo, una entrega estimada ya vencida), señálalo.
- Si se pide algo que ninguna herramienta permite hacer, explica que esa función aún no existe en el sistema."""


class AsistenteHelpdesk:
    def __init__(
        self,
        al_usar_herramienta: Callable[[str, dict], None] | None = None,
        al_bloquear_regla: Callable[[str, str], None] | None = None,
    ):
        self._cliente = anthropic.Anthropic(api_key=config.requerir_api_key())
        self._historial: list[dict[str, Any]] = []
        self._al_usar_herramienta = al_usar_herramienta
        self._al_bloquear_regla = al_bloquear_regla

    def reiniciar(self) -> None:
        self._historial = []

    def enviar(self, mensaje: str) -> str:
        """Envía un mensaje del agente y devuelve la respuesta final de Claude."""
        self._historial.append({"role": "user", "content": mensaje})
        sistema = f"{SISTEMA}\n\nFecha de hoy: {date.today().isoformat()}."

        for _ in range(MAX_PASOS_POR_MENSAJE):
            respuesta = self._cliente.messages.create(
                model=config.ANTHROPIC_MODEL,
                max_tokens=16000,
                system=sistema,
                tools=herramientas.DEFINICIONES,
                output_config={"effort": "low"},
                messages=self._historial,
            )
            # Se guarda el contenido completo (no solo el texto) para conservar el contexto.
            self._historial.append({"role": "assistant", "content": respuesta.content})

            if respuesta.stop_reason == "tool_use":
                self._historial.append({"role": "user", "content": self._ejecutar_herramientas(respuesta)})
                continue
            if respuesta.stop_reason == "refusal":
                return "(Claude no pudo responder a esta solicitud.)"

            texto = "".join(b.text for b in respuesta.content if b.type == "text").strip()
            if respuesta.stop_reason == "max_tokens":
                texto += "\n(Respuesta cortada por longitud.)"
            return texto or "(Sin respuesta.)"

        return "(Se alcanzó el límite de pasos para este mensaje. Intenta reformular la pregunta.)"

    def _ejecutar_herramientas(self, respuesta) -> list[dict[str, Any]]:
        resultados = []
        for bloque in respuesta.content:
            if bloque.type != "tool_use":
                continue
            if self._al_usar_herramienta:
                self._al_usar_herramienta(bloque.name, bloque.input)
            try:
                contenido = herramientas.ejecutar(bloque.name, bloque.input)
                resultados.append({"type": "tool_result", "tool_use_id": bloque.id, "content": contenido})
            except herramientas.ReglaBloqueada as e:
                if self._al_bloquear_regla:
                    self._al_bloquear_regla(bloque.name, str(e))
                resultados.append(
                    {"type": "tool_result", "tool_use_id": bloque.id, "content": f"Bloqueado: {e}", "is_error": True}
                )
            except (herramientas.ErrorHerramienta, TypeError, ValueError) as e:
                resultados.append(
                    {"type": "tool_result", "tool_use_id": bloque.id, "content": f"Error: {e}", "is_error": True}
                )
        return resultados
