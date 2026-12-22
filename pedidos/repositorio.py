"""Acceso a los pedidos.

Hoy los pedidos viven en memoria. Cuando exista la base de datos, basta con
crear otra clase que cumpla `RepositorioPedidos` (p. ej. RepositorioPedidosSQL)
y pasarla al servicio; la lógica de consulta no cambia.
"""

from datetime import date
from decimal import Decimal
from typing import Protocol

from .modelos import Cliente, EstadoPedido, ItemPedido, Pedido


class RepositorioPedidos(Protocol):
    def obtener_todos(self) -> list[Pedido]: ...


class RepositorioPedidosEnMemoria:
    def __init__(self, pedidos: list[Pedido] | None = None):
        self._pedidos = list(pedidos) if pedidos is not None else _datos_de_ejemplo()

    def obtener_todos(self) -> list[Pedido]:
        return list(self._pedidos)


def _datos_de_ejemplo() -> list[Pedido]:
    ana = Cliente(1, "Ana Gómez", "ana.gomez@example.com", "+57 300 111 2233")
    carlos = Cliente(2, "Carlos Ruiz", "carlos.ruiz@example.com", "+57 310 444 5566")
    lucia = Cliente(3, "Lucía Martínez", "lucia.m@example.com")

    return [
        Pedido(
            numero="PED-0001",
            cliente=ana,
            fecha=date(2026, 11, 28),
            estado=EstadoPedido.ENTREGADO,
            items=(
                ItemPedido("Teclado mecánico", 1, Decimal("250000")),
                ItemPedido("Mouse inalámbrico", 2, Decimal("80000")),
            ),
            metodo_pago="Tarjeta de crédito",
            pagado=True,
            direccion_envio="Cra 10 #20-30, Bogotá",
            numero_guia="GUIA-778899",
            fecha_entrega_estimada=date(2026, 12, 2),
            fecha_entrega=date(2026, 12, 1),
        ),
        Pedido(
            numero="PED-0002",
            cliente=carlos,
            fecha=date(2026, 12, 3),
            estado=EstadoPedido.ENVIADO,
            items=(ItemPedido("Monitor 27\"", 1, Decimal("1200000")),),
            metodo_pago="PSE",
            pagado=True,
            direccion_envio="Calle 50 #45-12, Medellín",
            numero_guia="GUIA-112233",
            fecha_entrega_estimada=date(2026, 12, 6),  # Ya vencida: caso típico de reclamo
        ),
        Pedido(
            numero="PED-0003",
            cliente=ana,
            fecha=date(2026, 12, 7),
            estado=EstadoPedido.PENDIENTE,
            items=(ItemPedido("Cable HDMI", 3, Decimal("25000")),),
            metodo_pago="Contraentrega",
            pagado=False,
            direccion_envio="Cra 10 #20-30, Bogotá",
        ),
        Pedido(
            numero="PED-0004",
            cliente=lucia,
            fecha=date(2026, 12, 8),
            estado=EstadoPedido.CANCELADO,
            items=(ItemPedido("Audífonos", 1, Decimal("350000")),),
            metodo_pago="Tarjeta de crédito",
            pagado=True,
            direccion_envio="Av. 6N #15-40, Cali",
        ),
        Pedido(
            numero="PED-0005",
            cliente=carlos,
            fecha=date(2026, 11, 20),
            estado=EstadoPedido.ENTREGADO,
            items=(ItemPedido("Silla ergonómica", 1, Decimal("1500000")),),
            metodo_pago="Tarjeta de crédito",
            pagado=True,
            direccion_envio="Calle 50 #45-12, Medellín",
            numero_guia="GUIA-445566",
            fecha_entrega_estimada=date(2026, 11, 25),
            fecha_entrega=date(2026, 11, 26),  # Llegó un día tarde
        ),
    ]
