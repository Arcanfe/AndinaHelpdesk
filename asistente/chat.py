"""Conversación con Claude usando las herramientas de la aplicación.

No depende de la interfaz: la terminal (chat.py) la usa hoy y una web podría usarla mañana.
"""

from datetime import date
from typing import Any, Callable

import anthropic

import config
from base_datos import verificar

from . import herramientas
from .sesion import Sesion

MAX_PASOS_POR_MENSAJE = 10  # Evita bucles infinitos de herramientas

SISTEMA = """Eres el asistente de atención al cliente de una tienda de venta de productos en Colombia.
Hablas directamente con los clientes: les ayudas a consultar sus pedidos y a resolver sus casos (envíos, reclamos, reembolsos).

- Responde en español, con un tono amable, breve y claro. No menciones herramientas ni detalles internos del sistema.
- Usa siempre las herramientas para obtener datos de pedidos. Nunca inventes pedidos, estados, fechas ni montos.
- Antes de consultar o hacer cualquier cosa con pedidos, verifica la identidad del cliente: pídele el email con el que compró y el número de uno de sus pedidos (ej. PED-0001). Necesitas los dos datos.
- No identifiques a nadie por su nombre: puede haber varios clientes con el mismo nombre. No adivines ni supongas de quién se trata.
- Si los datos no coinciden, pídele que los revise, sin decir cuál dato falló. Si la verificación quedó bloqueada, díselo con amabilidad y no insistas.
- Solo hablas de los pedidos del cliente verificado. Si no encuentras un pedido, dilo y pídele que revise el número.
- Los montos están en pesos colombianos (COP).
- Si detectas algo relevante para el caso (por ejemplo, una entrega estimada ya vencida), infórmaselo al cliente.
- Si una acción queda bloqueada, explícale al cliente el motivo con los datos que devuelve la herramienta (por ejemplo, cuánto ya se reembolsó y cuánto queda disponible) y ofrécele la alternativa que sí se puede. No la ejecutes hasta que el cliente la acepte. Si no hay alternativa, dilo.
- Si no puedes resolver algo con las herramientas, dilo con claridad. No afirmes que escalaste el caso, que avisaste a un supervisor ni que alguien lo contactará: todavía no puedes hacerlo."""


def prompt_sistema() -> str:
    """El prompt de sistema completo que recibe Claude: SISTEMA + la fecha de hoy."""
    return f"{SISTEMA}\n\nFecha de hoy: {date.today().isoformat()}."


def pedir_respuesta(cliente: anthropic.Anthropic, mensajes: list[dict[str, Any]]):
    """Una llamada a Claude con los parámetros del chat (modelo, prompt, herramientas, effort).

    Es la única definición de esos parámetros: la usan el chat y la evaluación de evals/, para que no se separen.
    """
    return cliente.messages.create(
        model=config.ANTHROPIC_MODEL,
        max_tokens=16000,
        system=prompt_sistema(),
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
