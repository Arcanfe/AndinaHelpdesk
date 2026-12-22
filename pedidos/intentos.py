"""Intentos fallidos de verificación por email (etapa 4.2, bitácora #56).

Se guarda solo el HMAC-SHA256 del email normalizado y cuándo falló: nunca el email en texto ni el número de pedido.
Con una llave secreta (no un SHA-256 simple), quien tenga la base no puede comprobar si un email conocido aparece.
Cuándo se bloquea un email (cuántos fallos, en qué ventana) lo decide `asistente/herramientas.py`.
"""

import hashlib
import hmac
from datetime import datetime
from pathlib import Path
from typing import Protocol

from base_datos import conectar


def normalizar_email(email: str) -> str:
    """Minúsculas y sin espacios (en ningún lugar): ' Ana.Gomez@Example.com ' → 'ana.gomez@example.com'."""
    return "".join(email.split()).lower()


def hash_email(email: str, clave: str) -> str:
    """HMAC-SHA256 del email normalizado, en hexadecimal (64 caracteres). El único lugar donde se calcula."""
    if not clave:
        raise ValueError("Falta la llave para calcular el hash del email.")
    return hmac.new(clave.encode("utf-8"), normalizar_email(email).encode("utf-8"), hashlib.sha256).hexdigest()


class RepositorioIntentos(Protocol):
    def registrar(self, email_hash: str, momento: datetime) -> None: ...

    def contar_posteriores(self, email_hash: str, limite: datetime) -> int:
        """Fallos de ese email con fecha_hora estrictamente posterior a `limite`."""
        ...


class RepositorioIntentosEnMemoria:
    def __init__(self):
        self._intentos: list[tuple[str, datetime]] = []

    def registrar(self, email_hash: str, momento: datetime) -> None:
        self._intentos.append((email_hash, momento.replace(microsecond=0)))

    def contar_posteriores(self, email_hash: str, limite: datetime) -> int:
        return sum(1 for h, m in self._intentos if h == email_hash and m > limite)


class RepositorioIntentosSQL:
    def __init__(self, ruta: Path):
        self._ruta = ruta

    def registrar(self, email_hash: str, momento: datetime) -> None:
        with conectar(self._ruta) as con:
            con.execute(
                "INSERT INTO intentos_verificacion (email_hash, fecha_hora) VALUES (?, ?)",
                (email_hash, momento.isoformat(timespec="seconds")),
            )

    def contar_posteriores(self, email_hash: str, limite: datetime) -> int:
        # Mismo formato ISO que al registrar: la comparación de textos ordena igual que la de fechas.
        with conectar(self._ruta) as con:
            (cantidad,) = con.execute(
                "SELECT COUNT(*) FROM intentos_verificacion WHERE email_hash = ? AND fecha_hora > ?",
                (email_hash, limite.isoformat(timespec="seconds")),
            ).fetchone()
        return cantidad
