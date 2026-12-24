"""Línea base de un solo agente (etapa 5.6, bitácora #88).

Un subagente, `unico` (Haiku), con todas las herramientas de investigación y un encargo completo (lo de datos, lo de
tickets y lo de la síntesis), que devuelve el formato de la síntesis para que el corrector (`evals/investigacion.py`)
lo califique igual que al coordinador. Sin coordinador, sin revisión y sin informe.

Tiene el mismo trato que un paso del coordinador (decisión del usuario): se corre con `_Coordinador._paso`, así que
lleva la misma validación y verificación de números, un reintento en la misma conversación si la salida es inválida,
uno si la falla de la API es transitoria, y `incompleto` si termina por un tope. Todo queda en
registros/investigacion/<fecha-hora>-unico/, con la misma forma que una corrida del coordinador (un solo paso).
`correr` se inyecta: las pruebas usan un subagente falso, sin API.
"""

import time
from datetime import datetime
from pathlib import Path

from mcp_investigacion.consultas import fecha_de_corte

from . import probar
from .coordinador import (ESPERA_TRANSITORIA_S, TOPE_INVESTIGACION_USD, Correr, Investigacion, Paso, _Coordinador,
                          guardar_investigacion)
from .encargos import EN_QUE_FIJARSE_PRUEBA
from .probar import REGISTROS
from .subagentes import UNICO


async def investigar_unico(pregunta: str, periodo: tuple[str, str], *, correr: Correr = probar.correr,
                           hoy: str | None = None, tope_usd: float = TOPE_INVESTIGACION_USD,
                           carpeta: Path | None = None, espera: float = ESPERA_TRANSITORIA_S) -> Investigacion:
    """Corre el único y lo registra. Su tope es el de una investigación completa: es él solo."""
    carpeta = carpeta or REGISTROS / f"{datetime.now():%Y-%m-%d_%H%M%S}-{UNICO}"
    carpeta.mkdir(parents=True, exist_ok=True)
    inv = Investigacion(pregunta=pregunta, periodo=periodo, hoy=hoy or fecha_de_corte(), tope_usd=tope_usd,
                        carpeta=carpeta, tipo=UNICO)
    coordinador = _Coordinador(inv, correr, espera)
    paso = Paso(clave=UNICO, subagente=UNICO, vuelta=None)
    inv.pasos.append(paso)
    inicio = time.monotonic()
    try:
        # Un fallo, un fin incompleto o una salida inválida quedan en el paso y en la cobertura, como en el coordinador
        await coordinador._paso(paso, coordinador._encargo(UNICO, EN_QUE_FIJARSE_PRUEBA[UNICO]), tope_usd)
    finally:
        guardar_investigacion(inv, inicio)
    return inv
