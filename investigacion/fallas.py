"""Fallas de una corrida de subagente (etapa 5.5, bitácora #86). Puro: sin API.

Una corrida puede terminar de tres maneras que no son una salida inválida:
- **Excepción o error de la API** (conexión, límite de tasa, servidor, autenticación, configuración). `clasificar()` la
  convierte en una `FallaCorrida` transitoria (se reintenta una vez, tras una espera corta) o permanente (no se
  reintenta: repetir no cambia nada y gasta).
- **Fin por tope** de turnos o de presupuesto: la corrida es **incompleta**, no inválida (`FINES_INCOMPLETOS`).
- Los errores de herramienta dentro de la corrida no son fallas de la corrida: los cuenta `probar.procesar()` y los
  revisa la validación del investigador.
"""

from typing import Any

from claude_agent_sdk import CLIConnectionError, CLINotFoundError, ResultError

FINES_INCOMPLETOS = frozenset({"error_max_turns", "error_max_budget_usd"})

TRANSITORIA, PERMANENTE = "transitoria", "permanente"


class FallaCorrida(Exception):
    """Una corrida que no terminó por un error ajeno a su salida. `transitoria`: vale la pena reintentar."""

    def __init__(self, transitoria: bool, tipo: str, mensaje: str):
        self.transitoria, self.tipo, self.mensaje = transitoria, tipo, mensaje
        super().__init__(f"{self.clase} ({tipo}): {mensaje}")

    @property
    def clase(self) -> str:
        return TRANSITORIA if self.transitoria else PERMANENTE

    def a_dict(self) -> dict[str, Any]:
        return {"clase": self.clase, "tipo": self.tipo, "mensaje": self.mensaje}


def por_estado(estado: int | None, mensaje: str) -> FallaCorrida | None:
    """Por el estado HTTP de la llamada a la API que falló, o None si no lo dice."""
    if estado == 429:
        return FallaCorrida(True, "limite_de_tasa", mensaje)
    if estado is not None and 500 <= estado <= 599:  # También 529 (sobrecarga)
        return FallaCorrida(True, "servidor", mensaje)
    if estado in (401, 403):
        return FallaCorrida(False, "autenticacion", mensaje)
    if estado == 400:
        return FallaCorrida(False, "peticion_invalida", mensaje)
    return None


def _corto(texto: str, largo: int = 300) -> str:
    texto = " ".join(str(texto).split())
    return texto[:largo] + ("…" if len(texto) > largo else "")


def clasificar(e: BaseException) -> FallaCorrida:
    """Transitoria (conexión, 429, 5xx, error de la API sin estado) o permanente (autenticación, petición inválida,
    configuración y todo lo desconocido: no se gasta en reintentar lo que no se entiende)."""
    if isinstance(e, FallaCorrida):
        return e
    mensaje = _corto(e)
    if isinstance(e, ResultError):
        if (falla := por_estado(e.api_error_status, mensaje)) is not None:
            return falla
        if e.terminal_reason == "api_error":
            return FallaCorrida(True, "api", mensaje)
        return FallaCorrida(False, "desconocido", mensaje)
    if isinstance(e, CLINotFoundError):  # Antes que CLIConnectionError: es su subclase
        return FallaCorrida(False, "configuracion", mensaje)
    if isinstance(e, (CLIConnectionError, ConnectionError, TimeoutError)):
        return FallaCorrida(True, "conexion", mensaje)
    if isinstance(e, (RuntimeError, ValueError)) and ("ANTHROPIC_API_KEY" in mensaje or "config" in mensaje.lower()):
        return FallaCorrida(False, "configuracion", mensaje)
    return FallaCorrida(False, "desconocido", f"{type(e).__name__}: {mensaje}")


def falla_de_resultado(es_error: bool, fin: str | None, estado: int | None, texto: str) -> FallaCorrida | None:
    """Un ResultMessage con is_error que no es un fin por tope: un error de la API que terminó la corrida."""
    if not es_error or fin in FINES_INCOMPLETOS:
        return None
    mensaje = _corto(texto or f"la corrida terminó con error ({fin})")
    if (falla := por_estado(estado, mensaje)) is not None:
        return falla
    # subtype "success" con is_error: el bucle terminó, pero la última llamada a la API falló (SDK). Otro subtype
    # (error_during_execution, …) no dice por qué: desconocido, sin reintento.
    return FallaCorrida(True, "api", mensaje) if fin == "success" else FallaCorrida(False, "desconocido", mensaje)
