"""Pedidos guardados en SQLite. Cumple la misma interfaz que el repositorio en memoria."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from base_datos import conectar

from .modelos import Cliente, EstadoPedido, ItemPedido, Pedido


class RepositorioPedidosSQL:
    def __init__(self, ruta: Path):
        self._ruta = ruta

    def obtener_todos(self) -> list[Pedido]:
        # Dos consultas en total, no una por pedido (evita el problema "N+1").
        with conectar(self._ruta) as con:
            filas = con.execute(
                """
                SELECT p.*, c.nombre, c.email, c.telefono
                FROM pedidos p
                JOIN clientes c ON c.id = p.cliente_id
                ORDER BY p.numero
                """
            ).fetchall()
            filas_items = con.execute(
                """
                SELECT i.pedido_numero, pr.nombre, i.cantidad, i.precio_unitario, pr.es_retornable
                FROM items_pedido i
                JOIN productos pr ON pr.id = i.producto_id
                ORDER BY i.id
                """
            ).fetchall()

        items: dict[str, list[ItemPedido]] = defaultdict(list)
        for f in filas_items:
            items[f["pedido_numero"]].append(
                ItemPedido(
                    f["nombre"], f["cantidad"], Decimal(f["precio_unitario"]), bool(f["es_retornable"])
                )
            )

        return [
            Pedido(
                numero=f["numero"],
                cliente=Cliente(f["cliente_id"], f["nombre"], f["email"], f["telefono"]),
                fecha=date.fromisoformat(f["fecha"]),
                estado=EstadoPedido(f["estado"]),
                items=tuple(items[f["numero"]]),
                metodo_pago=f["metodo_pago"],
                pagado=bool(f["pagado"]),
                direccion_envio=f["direccion_envio"],
                numero_guia=f["numero_guia"],
                fecha_entrega_estimada=(
                    date.fromisoformat(f["fecha_entrega_estimada"]) if f["fecha_entrega_estimada"] else None
                ),
                fecha_entrega=date.fromisoformat(f["fecha_entrega"]) if f["fecha_entrega"] else None,
            )
            for f in filas
        ]
