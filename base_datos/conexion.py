"""Conexión a la base de datos SQLite."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path


class ErrorBaseDatos(RuntimeError):
    """La base de datos no existe o no está lista para usarse."""


@contextmanager
def conectar(ruta: Path) -> Iterator[sqlite3.Connection]:
    """Abre una conexión, confirma los cambios al terminar (o los deshace si hay error) y la cierra."""
    if not ruta.exists():
        raise ErrorBaseDatos(f"No existe la base de datos {ruta.name}. Créala con: python scripts/seed.py")
    # mode=rw: si el archivo no existe, falla en vez de crear una base vacía.
    conexion = sqlite3.connect(f"{ruta.resolve().as_uri()}?mode=rw", uri=True)
    try:
        conexion.row_factory = sqlite3.Row
        conexion.execute("PRAGMA foreign_keys = ON")  # SQLite las ignora si no se activan
        with conexion:
            yield conexion
    finally:
        conexion.close()


def verificar(ruta: Path) -> None:
    """Falla con un mensaje claro si la base de datos no se puede usar."""
    try:
        with conectar(ruta) as con:
            con.execute("SELECT 1 FROM pedidos LIMIT 1")
            con.execute("SELECT 1 FROM reembolsos LIMIT 1")
            con.execute("SELECT handoff FROM tickets LIMIT 1")  # Esquema de la etapa 3.5 (bitácora #49)
            con.execute("SELECT 1 FROM intentos_verificacion LIMIT 1")  # Esquema de la etapa 4.2 (bitácora #56)
    except sqlite3.Error as e:
        raise ErrorBaseDatos(
            f"La base de datos {ruta.name} no está lista ({e}). Recréala con: python scripts/seed.py"
        ) from e


def a_pesos(monto: Decimal) -> int:
    """Convierte un monto a pesos enteros, que es como se guarda. Nunca redondea en silencio."""
    if monto != monto.to_integral_value():
        raise ValueError(f"El monto {monto} tiene centavos; se esperan pesos enteros.")
    return int(monto)
