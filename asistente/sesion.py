"""Sesión de una conversación: quién es el cliente verificado. Vive en el código, nunca la envía Claude.

Cada puerta crea la suya y la pasa a `herramientas.ejecutar()`:
- chat: una por conversación (`AsistenteHelpdesk`; `/nuevo` crea otra);
- servidor MCP: una por proceso (cada cliente MCP arranca su propio servidor por stdio).
"""

from dataclasses import dataclass, field

MAX_INTENTOS_VERIFICACION = 3
MAX_ESCALADOS_POR_SESION = 3  # escalar_a_humano se permite sin identidad: el límite frena el abuso (bitácora #49)


@dataclass
class Sesion:
    cliente_id: int | None = None
    nombre: str | None = None
    intentos_fallidos: int = 0
    # Tickets escalados en esta sesión: caso → número de ticket. Un caso es un pedido o, sin pedido, el cliente o el
    # contacto. Evita dos tickets para el mismo caso (bitácora #51).
    escalados: dict[tuple[str, str], str] = field(default_factory=dict)

    @property
    def verificada(self) -> bool:
        return self.cliente_id is not None

    @property
    def bloqueada(self) -> bool:
        """Tras MAX_INTENTOS_VERIFICACION fallos en toda la sesión (no se reinician), la verificación se bloquea."""
        return self.intentos_fallidos >= MAX_INTENTOS_VERIFICACION
