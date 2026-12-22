"""Cancelación de pedidos (etapa 4.3a, bitácora #58). Solo guarda; las reglas se validan antes de llegar aquí.

Cancelar un pedido pagado son dos cambios: el estado del pedido y el reembolso del total. Van juntos o no va ninguno:
la versión SQL los hace en una sola transacción.
"""

from dataclasses import replace
from pathlib import Path
from typing import Protocol

from base_datos import a_pesos, conectar

from .modelos import EstadoPedido, Pedido
from .reembolsos import Reembolso, RepositorioReembolsosEnMemoria


class EstadoCambiado(Exception):
    """El pedido ya no está en el estado con el que se validó: otro cambio llegó antes. No se registró nada."""


class RepositorioCancelaciones(Protocol):
    def cancelar(self, numero: str, estado_esperado: EstadoPedido, reembolso: Reembolso | None) -> None:
        """Pasa el pedido a 'cancelado' solo si sigue en `estado_esperado` y, si se indica, registra el reembolso.

        Lanza EstadoCambiado si el pedido ya no estaba en `estado_esperado`.
        """
        ...


class RepositorioCancelacionesEnMemoria:
    """Para pruebas sin base: cambia el estado en una lista de pedidos y registra en un repositorio de reembolsos."""

    def __init__(self, pedidos: list[Pedido], reembolsos: RepositorioReembolsosEnMemoria):
        self._pedidos = pedidos
        self._reembolsos = reembolsos

    def cancelar(self, numero: str, estado_esperado: EstadoPedido, reembolso: Reembolso | None) -> None:
        indice = next((i for i, p in enumerate(self._pedidos) if p.numero == numero), None)
        if indice is None or self._pedidos[indice].estado != estado_esperado:
            raise EstadoCambiado(numero)
        self._pedidos[indice] = replace(self._pedidos[indice], estado=EstadoPedido.CANCELADO)
        if reembolso is not None:
            self._reembolsos.registrar(reembolso)


class RepositorioCancelacionesSQL:
    def __init__(self, ruta: Path):
        self._ruta = ruta

    def cancelar(self, numero: str, estado_esperado: EstadoPedido, reembolso: Reembolso | None) -> None:
        # conectar() abre una transacción: confirma al salir sin error y deshace TODO si algo falla, también el
        # UPDATE si el INSERT del reembolso falla.
        with conectar(self._ruta) as con:
            cursor = con.execute(
                "UPDATE pedidos SET estado = ? WHERE numero = ? AND estado = ?",
                (EstadoPedido.CANCELADO.value, numero, estado_esperado.value),
            )
            if cursor.rowcount != 1:
                # El estado cambió entre la validación y este momento: la excepción deshace la transacción.
                raise EstadoCambiado(numero)
            if reembolso is not None:
                con.execute(
                    "INSERT INTO reembolsos (pedido_numero, monto, motivo, fecha) VALUES (?, ?, ?, ?)",
                    (
                        reembolso.numero_pedido,
                        a_pesos(reembolso.monto),
                        reembolso.motivo,
                        reembolso.fecha.isoformat(timespec="seconds"),
                    ),
                )
