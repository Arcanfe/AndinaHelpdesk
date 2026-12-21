"""Sesión de una conversación: quién es el cliente verificado. Vive en el código, nunca la envía Claude.

Cada puerta crea la suya y la pasa a `herramientas.ejecutar()`:
- chat: una por conversación (`AsistenteHelpdesk`; `/nuevo` crea otra);
- servidor MCP: una por proceso (cada cliente MCP arranca su propio servidor por stdio).
"""

from dataclasses import dataclass

MAX_INTENTOS_VERIFICACION = 3


@dataclass
class Sesion:
    cliente_id: int | None = None
    nombre: str | None = None
    intentos_fallidos: int = 0

    @property
    def verificada(self) -> bool:
        return self.cliente_id is not None

    @property
    def bloqueada(self) -> bool:
        """Tras MAX_INTENTOS_VERIFICACION fallos en toda la sesión (no se reinician), la verificación se bloquea."""
        return self.intentos_fallidos >= MAX_INTENTOS_VERIFICACION
