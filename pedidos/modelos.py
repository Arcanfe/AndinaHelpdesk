from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum


class EstadoPedido(str, Enum):
    PENDIENTE = "pendiente"
    PAGADO = "pagado"
    ENVIADO = "enviado"
    ENTREGADO = "entregado"
    CANCELADO = "cancelado"
    DEVUELTO = "devuelto"


@dataclass(frozen=True)
class Cliente:
    """Quien hizo el pedido. Es la persona que contacta al helpdesk."""

    id: int
    nombre: str
    email: str
    telefono: str | None = None


@dataclass(frozen=True)
class ItemPedido:
    producto: str
    cantidad: int
    precio_unitario: Decimal
    es_retornable: bool = True  # Dato del producto (p. ej. False si es personalizado)

    @property
    def subtotal(self) -> Decimal:
        return self.precio_unitario * self.cantidad


@dataclass(frozen=True)
class Pedido:
    numero: str  # Código visible para el cliente, p. ej. "PED-0001"
    cliente: Cliente
    fecha: date
    estado: EstadoPedido
    items: tuple[ItemPedido, ...] = field(default_factory=tuple)
    metodo_pago: str | None = None
    pagado: bool = False  # Si el pago se recibió (#60). Cancelar no lo cambia: lo pagado sigue pagado.
    direccion_envio: str | None = None
    numero_guia: str | None = None  # Seguimiento de la transportadora
    fecha_entrega_estimada: date | None = None
    fecha_entrega: date | None = None  # Fecha real de entrega

    @property
    def total(self) -> Decimal:
        return sum((item.subtotal for item in self.items), Decimal("0"))
