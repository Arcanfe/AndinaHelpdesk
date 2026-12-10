"""Consultas de pedidos para los agentes del helpdesk."""

from datetime import date

from .modelos import EstadoPedido, Pedido
from .repositorio import RepositorioPedidos, RepositorioPedidosEnMemoria

_repositorio_por_defecto: RepositorioPedidos = RepositorioPedidosEnMemoria()


def obtener_pedido(
    numero: str, *, repositorio: RepositorioPedidos | None = None
) -> Pedido | None:
    """Devuelve el pedido con ese número (sin distinguir mayúsculas) o None si no existe."""
    repo = repositorio or _repositorio_por_defecto
    numero = numero.strip().upper()
    return next((p for p in repo.obtener_todos() if p.numero.upper() == numero), None)


def consultar_pedidos(
    *,
    texto: str | None = None,
    estado: EstadoPedido | str | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    repositorio: RepositorioPedidos | None = None,
) -> list[Pedido]:
    """Busca pedidos combinando los filtros indicados (todos deben cumplirse).

    - texto: el dato que el cliente le da al agente. Se busca de forma parcial y
      sin distinguir mayúsculas en número de pedido, nombre, email y teléfono.
    - estado: EstadoPedido o su valor en texto ("enviado", ...).
    - desde / hasta: rango de fechas del pedido, inclusivo.

    Sin filtros devuelve todos. Orden: más reciente primero.
    """
    repo = repositorio or _repositorio_por_defecto
    if isinstance(estado, str):
        estado = EstadoPedido(estado.strip().lower())
    texto = texto.strip().lower() if texto else None

    resultado = [
        p
        for p in repo.obtener_todos()
        if (texto is None or _coincide_texto(p, texto))
        and (estado is None or p.estado == estado)
        and (desde is None or p.fecha >= desde)
        and (hasta is None or p.fecha <= hasta)
    ]
    return sorted(resultado, key=lambda p: p.fecha, reverse=True)


def _coincide_texto(pedido: Pedido, texto: str) -> bool:
    c = pedido.cliente
    campos = (pedido.numero, c.nombre, c.email, c.telefono or "")
    return any(texto in campo.lower() for campo in campos)
