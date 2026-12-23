"""Configuración central del proyecto, leída desde variables de entorno / archivo .env.

Ningún otro módulo debe leer os.environ directamente: todo pasa por aquí.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ANTHROPIC_API_KEY: str | None = os.getenv("ANTHROPIC_API_KEY") or None
ANTHROPIC_MODEL: str = os.getenv("ANTHROPIC_MODEL") or "claude-haiku-5-5"
# Ruta de la base de datos. Por defecto andina.db en la raíz del proyecto.
# ANDINA_RUTA_BD (opcional) la cambia; la usan las pruebas para arrancar el servidor MCP con una base temporal.
RUTA_BD: Path = (
    Path(os.environ["ANDINA_RUTA_BD"]) if os.getenv("ANDINA_RUTA_BD") else Path(__file__).resolve().parent / "andina.db"
)

# Base de la investigación (Fase 5, 5.1): analitica.db en la raíz, de solo lectura para el servidor andina_investigacion.
# ANDINA_RUTA_ANALITICA (opcional) la cambia; la usan las pruebas para arrancar el servidor con una base temporal.
RUTA_ANALITICA: Path = (
    Path(os.environ["ANDINA_RUTA_ANALITICA"])
    if os.getenv("ANDINA_RUTA_ANALITICA")
    else Path(__file__).resolve().parent / "analitica.db"
)


# Llave secreta para el hash (HMAC) de los emails en los intentos fallidos de verificación (etapa 4.2, bitácora #56).
CLAVE_INTENTOS: str | None = os.getenv("ANDINA_CLAVE_INTENTOS") or None


def requerir_clave_intentos() -> str:
    """Devuelve la llave del hash de emails o falla con un mensaje claro si no está configurada."""
    if not CLAVE_INTENTOS:
        raise RuntimeError(
            "Falta ANDINA_CLAVE_INTENTOS en .env (ver .env.example). Genérala con: "
            'python -c "import secrets; print(secrets.token_hex(32))"'
        )
    return CLAVE_INTENTOS


def requerir_api_key() -> str:
    """Devuelve la llave de Claude o falla con un mensaje claro si no está configurada."""
    if not ANTHROPIC_API_KEY:
        raise RuntimeError(
            "Falta ANTHROPIC_API_KEY. Copia .env.example como .env y coloca tu llave."
        )
    return ANTHROPIC_API_KEY
