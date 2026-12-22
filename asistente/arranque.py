"""Comprobación al arrancar (fallar rápido, bitácora #57).

El servidor MCP y el agente la llaman antes de atender: si la base local tiene un esquema viejo o falta la llave del
hash de emails, se detienen con un mensaje claro, en vez de fallar a mitad de una conversación con un cliente.
"""

from pathlib import Path

import config
from base_datos import ErrorBaseDatos, verificar


class ErrorArranque(RuntimeError):
    """Falta algo para atender: la base no coincide con esquema.sql o falta una configuración."""


def comprobar_arranque(ruta: Path | None = None) -> None:
    """Falla con ErrorArranque si la base no tiene todas las tablas y columnas de esquema.sql o falta la llave."""
    ruta = ruta or config.RUTA_BD
    if not ruta.exists():
        raise ErrorArranque(f"No existe la base {ruta.name}: corre python scripts/seed.py")
    try:
        verificar(ruta)
    except ErrorBaseDatos as e:
        raise ErrorArranque(str(e)) from e
    try:
        config.requerir_clave_intentos()
    except RuntimeError as e:
        raise ErrorArranque(str(e)) from e
