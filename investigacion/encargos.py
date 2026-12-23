"""El encargo (brief) de cada subagente (etapa 5.2, bitácora #72).

Un subagente no sabe nada más que lo que trae su encargo (no ve la conversación del coordinador), así que el encargo
lleva todo: la pregunta, el período, en qué fijarse, el formato de salida y, para síntesis y redacción, los hallazgos
que reciben. Lo arma el código, siempre con las mismas secciones, para que nunca falte una.
"""

import json
from dataclasses import dataclass, field
from datetime import date

from .subagentes import SUBAGENTES

INVESTIGADORES = ("datos", "tickets")
RECEPTORES = ("sintesis", "redaccion")  # Reciben hallazgos en vez de investigar

_NUMERO = {"descripcion": "qué se contó (por ejemplo, devoluciones sobre las líneas del grupo)", "conteo": 12,
           "base": 340, "tasa": 0.0353}

FORMATO_INVESTIGADOR = {
    "hallazgos": [{
        "afirmacion": "Qué encontraste, en una frase, con el grupo y el período.",
        "numeros": [_NUMERO],
        "fuentes": ["la `fuente` del resultado de la herramienta, copiada tal como llega"],
    }],
    "no_cubierto": ["Lo que el encargo pide y no pudiste comprobar, con el motivo."],
}
FORMATO_SINTESIS = {
    "causas": [{
        "causa": "La causa, en una frase.",
        "periodo": "Desde cuándo (y hasta cuándo, si terminó).",
        "numeros": [_NUMERO],
        "fuentes": ["fuentes de los hallazgos que la sostienen, copiadas tal como llegan"],
    }],
    "contradicciones": [{
        "descripcion": "Qué dice cada fuente y cuál tiene más respaldo, y por qué.",
        "fuentes": ["la fuente de un lado", "la fuente del otro"],
    }],
    "no_cubierto": ["Lo que no se cubrió o no se pudo comprobar."],
}

_INSTRUCCION_FORMATO = {
    "datos": "Responde SOLO con un JSON con esta forma (los valores son un ejemplo):",
    "tickets": "Responde SOLO con un JSON con esta forma (los valores son un ejemplo):",
    "sintesis": "Responde SOLO con un JSON con esta forma (los valores son un ejemplo):",
    "redaccion": (
        "Responde SOLO con el informe en Markdown: un título (`# …`) y las secciones respuesta corta, causas, "
        "contradicciones entre fuentes y lo que no se pudo comprobar. Cada afirmación con su fuente."
    ),
}
_FORMATO = {"datos": FORMATO_INVESTIGADOR, "tickets": FORMATO_INVESTIGADOR, "sintesis": FORMATO_SINTESIS}

SECCIONES = ("## Pregunta", "## Período", "## En qué fijarte", "## Formato de salida")
SECCION_HALLAZGOS = "## Hallazgos que recibes"


@dataclass(frozen=True)
class Encargo:
    subagente: str
    pregunta: str
    desde: str  # AAAA-MM-DD
    hasta: str
    en_que_fijarse: tuple[str, ...]
    hallazgos: dict | None = field(default=None)  # Síntesis: {investigador: salida}; redacción: la salida de síntesis


def _validar(e: Encargo) -> None:
    if e.subagente not in SUBAGENTES:
        raise ValueError(f"No existe el subagente '{e.subagente}'. Los válidos son: {', '.join(SUBAGENTES)}.")
    if not e.pregunta.strip():
        raise ValueError("El encargo necesita la pregunta.")
    try:
        desde, hasta = date.fromisoformat(e.desde), date.fromisoformat(e.hasta)
    except ValueError:
        raise ValueError(f"El período debe ir en AAAA-MM-DD; llegó {e.desde!r} a {e.hasta!r}.") from None
    if desde > hasta:
        raise ValueError(f"El período empieza ({e.desde}) después de terminar ({e.hasta}).")
    if not e.en_que_fijarse or not all(p.strip() for p in e.en_que_fijarse):
        raise ValueError("El encargo necesita al menos un punto en qué fijarse.")
    if e.subagente in RECEPTORES and not e.hallazgos:
        raise ValueError(f"{e.subagente} trabaja con hallazgos: el encargo debe traerlos.")
    if e.subagente in INVESTIGADORES and e.hallazgos:
        raise ValueError(f"{e.subagente} investiga por su cuenta: su encargo no lleva hallazgos de otros.")


def armar_encargo(e: Encargo) -> str:
    """El texto del encargo, en Markdown, con todas las secciones. Lanza ValueError si falta algo."""
    _validar(e)
    partes = [
        f"# Encargo para {e.subagente}",
        "Todo lo que sabes de esta investigación está en este encargo.",
        f"{SECCIONES[0]}\n{e.pregunta.strip()}",
        f"{SECCIONES[1]}\nDel {e.desde} al {e.hasta} (fecha del pedido, ambos incluidos).",
        f"{SECCIONES[2]}\n" + "\n".join(f"- {p.strip()}" for p in e.en_que_fijarse),
    ]
    formato = _INSTRUCCION_FORMATO[e.subagente]
    if e.subagente in _FORMATO:
        formato += "\n\n```json\n" + json.dumps(_FORMATO[e.subagente], ensure_ascii=False, indent=2) + "\n```"
    partes.append(f"{SECCIONES[3]}\n{formato}")
    if e.hallazgos:
        partes.append(f"{SECCION_HALLAZGOS}\n```json\n{json.dumps(e.hallazgos, ensure_ascii=False, indent=2)}\n```")
    return "\n\n".join(partes) + "\n"


# ---- Encargos de prueba (probar): realistas y sin pistas de las causas ----

PREGUNTA_PRUEBA = "¿Por qué subieron las devoluciones en diciembre de 2026?"
PERIODO_PRUEBA = ("2026-07-01", "2026-12-31")

EN_QUE_FIJARSE_PRUEBA: dict[str, tuple[str, ...]] = {
    "datos": (
        "Si subió la tasa de devolución o solo la cantidad, mes por mes.",
        "Qué proveedor, producto, transportadora o región cambió, desde cuándo y por qué motivo de devolución.",
        "Si las entregas tarde cambiaron en algún grupo.",
        "Si los informes de calidad de los proveedores coinciden con lo que muestran las devoluciones.",
    ),
    "tickets": (
        "Qué dicen los clientes en los tickets sobre productos defectuosos y envíos retrasados.",
        "Qué productos, transportadoras y regiones se repiten, y desde cuándo.",
        "Si la cantidad de tickets de cada tipo cambió entre períodos.",
    ),
    "sintesis": (
        "Qué causas sostienen los hallazgos, con sus números y desde cuándo.",
        "Si alguna fuente contradice a otra.",
        "Qué quedó sin cubrir.",
    ),
    "redaccion": (
        "Que quien lea el informe entienda la respuesta en el primer párrafo.",
        "Que cada número lleve su conteo y su fuente.",
    ),
}


def encargo_de_prueba(subagente: str, hallazgos: dict | None = None) -> Encargo:
    return Encargo(subagente=subagente, pregunta=PREGUNTA_PRUEBA, desde=PERIODO_PRUEBA[0], hasta=PERIODO_PRUEBA[1],
                   en_que_fijarse=EN_QUE_FIJARSE_PRUEBA[subagente], hallazgos=hallazgos)
