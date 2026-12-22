"""Conversación con Claude usando las herramientas de la aplicación.

No depende de la interfaz: la terminal (chat.py) la usa hoy y una web podría usarla mañana.
"""

from typing import Any, Callable

import anthropic

import config
from base_datos import verificar

from . import herramientas
from .prompt import prompt_sistema  # Una sola fuente del prompt, compartida con el agente (agente/)
from .sesion import Sesion

MAX_PASOS_POR_MENSAJE = 10  # Evita bucles infinitos de herramientas


def pedir_respuesta(cliente: anthropic.Anthropic, mensajes: list[dict[str, Any]]):
    """Una llamada a Claude con los parámetros del chat (modelo, prompt, herramientas, effort).

    Es la única definición de esos parámetros: la usan el chat y la evaluación de evals/, para que no se separen.
    """
    return cliente.messages.create(
        model=config.ANTHROPIC_MODEL,
        max_tokens=16000,
        system=prompt_sistema(lee_politica=False),  # El chat no tiene herramientas de resources (#58)
        tools=herramientas.DEFINICIONES,
        output_config={"effort": "low"},
        messages=mensajes,
    )


class AsistenteHelpdesk:
    def __init__(
        self,
        al_usar_herramienta: Callable[[str, dict], None] | None = None,
        al_bloquear_regla: Callable[[str, str], None] | None = None,
    ):
        verificar(config.RUTA_BD)
        self._cliente = anthropic.Anthropic(api_key=config.requerir_api_key())
        self._historial: list[dict[str, Any]] = []
        self._sesion = Sesion()  # Una por conversación: quién es el cliente verificado
        self._al_usar_herramienta = al_usar_herramienta
        self._al_bloquear_regla = al_bloquear_regla

    def reiniciar(self) -> None:
        self._historial = []
        self._sesion = Sesion()  # Conversación nueva: hay que volver a verificar

    def enviar(self, mensaje: str) -> str:
        """Envía un mensaje del cliente y devuelve la respuesta final de Claude."""
        self._historial.append({"role": "user", "content": mensaje})

        for _ in range(MAX_PASOS_POR_MENSAJE):
            respuesta = pedir_respuesta(self._cliente, self._historial)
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
                contenido = herramientas.ejecutar(bloque.name, bloque.input, self._sesion)
                resultados.append({"type": "tool_result", "tool_use_id": bloque.id, "content": contenido})
            except herramientas.ErrorHerramienta as e:
                # Mismo JSON de error que el servidor MCP: {"error": {"tipo", "reintentable", "mensaje"}}.
                if isinstance(e, herramientas.ReglaBloqueada) and self._al_bloquear_regla:
                    self._al_bloquear_regla(bloque.name, str(e))
                resultados.append(
                    {"type": "tool_result", "tool_use_id": bloque.id, "content": e.a_json(), "is_error": True}
                )
        return resultados
