"""Tickets escalados a una persona (etapa 3.5, bitácora #49).

El handoff (lo que necesita la persona que recibe el caso) se valida al crearlo: ningún repositorio guarda uno
inválido, venga de la herramienta o de otra parte. Las reglas de cuándo escalar viven en `asistente/herramientas.py`.
"""

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from base_datos import conectar

CATEGORIAS_ESCALADO = (
    "solicitud_cliente",
    "supera_autoridad",
    "fuera_de_politica",
    "identidad_no_verificable",
    "sin_avance",
)
MAX_TEXTO = 2000  # Largo máximo de resumen, intentado y sugerencia
MAX_CONTACTO = 200
VERSION_HANDOFF = 1


class HandoffInvalido(ValueError):
    """El handoff no cumple el formato: no se guarda."""


def numero_ticket(id_: int) -> str:
    """Número del ticket ante el cliente: TCK-0004."""
    return f"TCK-{id_:04d}"


@dataclass(frozen=True)
class Handoff:
    categoria: str
    resumen: str  # Lo que pidió el cliente
    intentado: str  # Lo que ya se hizo
    sugerencia: str  # Siguiente paso sugerido para la persona
    identidad_verificada: bool
    cliente_id: int | None = None  # Solo verificado: el de la sesión
    pedido: str | None = None  # Solo verificado: un pedido del cliente, enlazado en la base
    pedido_declarado: str | None = None  # Solo no verificado: lo que dijo el cliente, sin comprobar
    contacto: str | None = None  # Lo que escribió el cliente; obligatorio sin identidad verificada
    fecha: datetime = field(default_factory=datetime.now)

    def __post_init__(self):
        if self.categoria not in CATEGORIAS_ESCALADO:
            raise HandoffInvalido(
                f"La categoría '{self.categoria}' no es válida. Las válidas son: {', '.join(CATEGORIAS_ESCALADO)}."
            )
        for campo in ("resumen", "intentado", "sugerencia"):
            valor = getattr(self, campo)
            if not isinstance(valor, str) or not valor.strip():
                raise HandoffInvalido(f"El dato '{campo}' no puede estar vacío.")
            if len(valor) > MAX_TEXTO:
                raise HandoffInvalido(f"El dato '{campo}' es demasiado largo (máximo {MAX_TEXTO} caracteres).")
        if self.contacto is not None and (not self.contacto.strip() or len(self.contacto) > MAX_CONTACTO):
            raise HandoffInvalido(f"El contacto no puede estar vacío ni pasar de {MAX_CONTACTO} caracteres.")
        if self.identidad_verificada:
            if self.cliente_id is None or self.pedido_declarado is not None:
                raise HandoffInvalido("Un handoff verificado lleva el cliente de la sesión y no un pedido declarado.")
        else:
            if self.cliente_id is not None or self.pedido is not None:
                raise HandoffInvalido("Un handoff sin identidad verificada no puede llevar datos de la base.")
            if self.contacto is None:
                raise HandoffInvalido("Sin identidad verificada se necesita un contacto declarado por el cliente.")

    def a_dict(self) -> dict[str, Any]:
        """El JSON que se guarda en el ticket. Sin datos de la base más allá de los ids que ya enlaza el ticket."""
        return {
            "version": VERSION_HANDOFF,
            "categoria": self.categoria,
            "resumen": self.resumen.strip(),
            "intentado": self.intentado.strip(),
            "sugerencia": self.sugerencia.strip(),
            "identidad_verificada": self.identidad_verificada,
            "cliente_id": self.cliente_id,
            "pedido": self.pedido,
            "pedido_declarado": self.pedido_declarado,
            "contacto_declarado": self.contacto.strip() if self.contacto else None,
            "fecha": self.fecha.isoformat(timespec="seconds"),
        }

    def a_json(self) -> str:
        return json.dumps(self.a_dict(), ensure_ascii=False)


class RepositorioTickets(Protocol):
    def registrar_escalado(self, handoff: Handoff) -> int: ...

    def obtener(self, id_: int) -> dict[str, Any] | None: ...


class RepositorioTicketsEnMemoria:
    def __init__(self):
        self._tickets: list[dict[str, Any]] = []

    def registrar_escalado(self, handoff: Handoff) -> int:
        id_ = len(self._tickets) + 1
        self._tickets.append({"id": id_, **_fila(handoff)})
        return id_

    def obtener(self, id_: int) -> dict[str, Any] | None:
        return next((t for t in self._tickets if t["id"] == id_), None)


class RepositorioTicketsSQL:
    def __init__(self, ruta: Path):
        self._ruta = ruta

    def registrar_escalado(self, handoff: Handoff) -> int:
        fila = _fila(handoff)
        with conectar(self._ruta) as con:
            cursor = con.execute(
                "INSERT INTO tickets (cliente_id, pedido_numero, categoria, estado, descripcion, fecha, "
                "identidad_verificada, contacto_declarado, handoff) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                tuple(fila.values()),
            )
            return cursor.lastrowid

    def obtener(self, id_: int) -> dict[str, Any] | None:
        with conectar(self._ruta) as con:
            fila = con.execute("SELECT * FROM tickets WHERE id = ?", (id_,)).fetchone()
        return dict(fila) if fila else None


def _fila(handoff: Handoff) -> dict[str, Any]:
    """Columnas de la tabla tickets para un escalado, en el orden del INSERT."""
    datos = handoff.a_dict()
    return {
        "cliente_id": handoff.cliente_id,
        "pedido_numero": handoff.pedido,
        "categoria": handoff.categoria,
        "estado": "escalado",
        "descripcion": datos["resumen"],
        "fecha": datos["fecha"],
        "identidad_verificada": int(handoff.identidad_verificada),
        "contacto_declarado": datos["contacto_declarado"],
        "handoff": handoff.a_json(),
    }
