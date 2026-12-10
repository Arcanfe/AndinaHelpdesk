"""Configuración central del proyecto, leída desde variables de entorno / archivo .env.

Ningún otro módulo debe leer os.environ directamente: todo pasa por aquí.
"""

import os

from dotenv import load_dotenv

load_dotenv()

ANTHROPIC_API_KEY: str | None = os.getenv("ANTHROPIC_API_KEY") or None
ANTHROPIC_MODEL: str = os.getenv("ANTHROPIC_MODEL") or "claude-haiku-5-5"


def requerir_api_key() -> str:
    """Devuelve la llave de Claude o falla con un mensaje claro si no está configurada."""
    if not ANTHROPIC_API_KEY:
        raise RuntimeError(
            "Falta ANTHROPIC_API_KEY. Copia .env.example como .env y coloca tu llave."
        )
    return ANTHROPIC_API_KEY
