"""Acceso a los reembolsos. Solo guarda y lee; las reglas de negocio se validan antes de llegar aquí."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from base_datos import a_pesos, conectar


@dataclass(frozen=True)
class Reembolso:
    numero_pedido: str
    monto: Decimal
    motivo: str
    fecha: datetime


class RepositorioReembolsos(Protocol):
    def registrar(self, reembolso: Reembolso) -> None: ...

    def obtener_por_pedido(self, numero_pedido: str) -> list[Reembolso]: ...


class RepositorioReembolsosEnMemoria:
    def __init__(self):
        self._reembolsos: list[Reembolso] = []

    def registrar(self, reembolso: Reembolso) -> None:
        self._reembolsos.append(reembolso)

    def obtener_por_pedido(self, numero_pedido: str) -> list[Reembolso]:
        return [r for r in self._reembolsos if r.numero_pedido == numero_pedido]


class RepositorioReembolsosSQL:
    def __init__(self, ruta: Path):
        self._ruta = ruta

    def registrar(self, reembolso: Reembolso) -> None:
        with conectar(self._ruta) as con:
            con.execute(
                "INSERT INTO reembolsos (pedido_numero, monto, motivo, fecha) VALUES (?, ?, ?, ?)",
                (
                    reembolso.numero_pedido,
                    a_pesos(reembolso.monto),
                    reembolso.motivo,
                    reembolso.fecha.isoformat(timespec="seconds"),
                ),
            )

    def obtener_por_pedido(self, numero_pedido: str) -> list[Reembolso]:
        with conectar(self._ruta) as con:
            filas = con.execute(
                "SELECT pedido_numero, monto, motivo, fecha FROM reembolsos WHERE pedido_numero = ? ORDER BY id",
                (numero_pedido,),
            ).fetchall()
        return [
            Reembolso(f["pedido_numero"], Decimal(f["monto"]), f["motivo"], datetime.fromisoformat(f["fecha"]))
            for f in filas
        ]
