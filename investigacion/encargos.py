"""El encargo (brief) de cada subagente (etapa 5.2, bitácora #72).

Un subagente no sabe nada más que lo que trae su encargo (no ve la conversación del coordinador), así que el encargo
lleva todo: la pregunta, el período, en qué fijarse, el formato de salida y, para síntesis y redacción, los hallazgos
que reciben. Lo arma el código, siempre con las mismas secciones, para que nunca falte una.

Desde la #77, todo encargo trae la fecha del análisis (la fecha de corte de los datos, leída de la base) y la sección
de fuentes de síntesis y redacción trae solo los fuente_id citados en lo que reciben.
"""

import json
from dataclasses import dataclass, field
from datetime import date

from .salidas import fuentes_de, fuentes_de_sintesis
from .subagentes import SUBAGENTES

INVESTIGADORES = ("datos", "tickets")
RECEPTORES = ("sintesis", "redaccion")  # Reciben hallazgos en vez de investigar

# origen (#73): "medido" sale de contar con una herramienta (conteo obligatorio; base obligatoria si hay tasa);
# "declarado" es lo que dice un texto (un informe, un ticket), con conteo y base en null si el texto no los da.
_NUMERO = {"descripcion": "qué se contó (por ejemplo, devoluciones sobre las líneas del grupo)", "origen": "medido",
           "conteo": 12, "base": 340, "tasa": 0.0353}
_DECLARADO = {"descripcion": "lo que declara un texto (por ejemplo, el porcentaje de falla de un informe)",
              "origen": "declarado", "conteo": None, "base": None, "tasa": 0.004}

FORMATO_INVESTIGADOR = {
    "hallazgos": [{
        "afirmacion": "Qué encontraste, en una frase, con el grupo y el período.",
        "numeros": [_NUMERO, _DECLARADO],
        "fuentes": ["TD-1a2b3c4d (el `fuente_id` del resultado de la herramienta, copiado tal como llega)"],
    }],
    "no_cubierto": [{
        "texto": "Lo que el encargo pide y no pudiste comprobar, con el motivo.",
        "fuentes": ["los `fuente_id` de los números medidos que menciones; vacía si no mencionas ninguno"],
    }],
}
FORMATO_SINTESIS = {
    "causas": [{
        "causa": "La causa, en una frase.",
        "periodo": "Desde cuándo (y hasta cuándo, si terminó).",
        "numeros": [_NUMERO],
        "fuentes": ["los `fuente_id` de los hallazgos que la sostienen, copiados tal como llegan"],
    }],
    "contradicciones": [{
        "descripcion": "Qué dice cada fuente y cuál tiene más respaldo, y por qué.",
        "fuentes": ["el fuente_id de un lado", "el fuente_id del otro"],
    }],
    "no_cubierto": [{
        "texto": "Lo que no se cubrió o no se pudo comprobar.",
        "fuentes": ["los `fuente_id` de los números que menciones, de los hallazgos; vacía si no hay"],
    }],
}

_INSTRUCCION_FORMATO = {
    "datos": "Responde SOLO con un JSON con esta forma (los valores son un ejemplo):",
    "tickets": "Responde SOLO con un JSON con esta forma (los valores son un ejemplo):",
    "sintesis": "Responde SOLO con un JSON con esta forma (los valores son un ejemplo):",
    "redaccion": (
        "Responde SOLO con el informe en Markdown: un título (`# …`) y las secciones respuesta corta, causas, "
        "contradicciones entre fuentes y lo que no se pudo comprobar. Cada afirmación con su `fuente_id` entre "
        "corchetes, y al final una sección de fuentes con la consulta completa de cada id (de \"Fuentes citadas\")."
    ),
}
_FORMATO = {"datos": FORMATO_INVESTIGADOR, "tickets": FORMATO_INVESTIGADOR, "sintesis": FORMATO_SINTESIS}

_REGLA_ORIGEN = (
    "Un número que declara un texto (un informe, un ticket) va con `origen: \"declarado\"` y, si el texto no da el "
    "conteo ni la base, con `conteo` y `base` en null: no lo conviertas en conteos. Un número que cuentas con una "
    "herramienta va con `origen: \"medido\"`, con su conteo y, si das una tasa, su base."
)

SECCIONES = ("## Pregunta", "## Período", "## Fecha del análisis", "## En qué fijarte", "## Formato de salida")
SECCION_HALLAZGOS = "## Hallazgos que recibes"
SECCION_FUENTES = "## Fuentes citadas"  # fuente_id → consulta completa, para síntesis y redacción (#74)
SECCION_PRACTICAS = "## Cómo investigar"

# Prácticas generales de cada investigador (#73): van en todo encargo suyo, no dependen de la pregunta. Sin nombrar
# proveedores, transportadoras ni regiones (lo revisa una prueba).
PRACTICAS: dict[str, tuple[str, ...]] = {
    "datos": (
        "Si un motivo de devolución sube en el total, mídelo también dentro del grupo donde sube (filtra por el grupo "
        "y el motivo a la vez): en el total de la tienda se diluye.",
        "Antes de atribuir una causa a un grupo, compáralo con un grupo parecido que no tenga lo que sospechas (por "
        "ejemplo, la misma categoría de otro proveedor, otra transportadora en la misma región o la misma "
        "transportadora en otras regiones). Si el parecido también cambia, la causa no es lo que los distingue.",
        "Busca desde cuándo cambia algo, no solo el promedio: mira por mes y, si el cambio empieza a mitad de un mes, "
        "acota con `desde` y `hasta` hasta encontrar el inicio. Reporta los números desde ese inicio y los de antes, "
        "no el promedio de todo el período.",
        "Antes de poner algo en `no_cubierto` por falta de herramienta, revisa si se puede con lo que tienes "
        "combinado: filtros de varias dimensiones a la vez, `excluir` y fechas.",
    ),
    # #75: tickets concluía "sube" con conteos de períodos de distinto largo y sin volumen de pedidos
    "tickets": (
        "Un conteo de tickets no es una tasa: sin el volumen de pedidos de cada período, no concluyas que algo "
        "\"sube\" porque hay más tickets. Más ventas traen más tickets.",
        "Reporta los conteos y deja en `no_cubierto` que hay que normalizarlos con el volumen de pedidos o de líneas "
        "vendidas de cada período y grupo.",
        "Compara períodos del mismo largo (un mes con un mes); si no son del mismo largo, dilo explícitamente.",
        "Un nivel bajo y constante de quejas es lo normal: el inicio de un problema es cuando el conteo se separa de "
        "ese nivel, no la primera queja que aparece.",
    ),
}


@dataclass(frozen=True)
class Encargo:
    subagente: str
    pregunta: str
    desde: str  # AAAA-MM-DD
    hasta: str
    en_que_fijarse: tuple[str, ...]
    hoy: str  # Fecha del análisis (#77): la de corte de los datos, leída de metadatos (consultas.fecha_de_corte)
    hallazgos: dict | None = field(default=None)  # Síntesis: {investigador: salida}; redacción: la salida de síntesis
    fuentes: dict | None = field(default=None)  # fuente_id → consulta completa de lo citado (síntesis y redacción)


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
    try:
        hoy = date.fromisoformat(e.hoy)
    except (TypeError, ValueError):
        raise ValueError(f"La fecha del análisis debe ir en AAAA-MM-DD; llegó {e.hoy!r}.") from None
    if hoy < hasta:
        raise ValueError(f"La fecha del análisis ({e.hoy}) es anterior al fin del período ({e.hasta}).")
    if not e.en_que_fijarse or not all(p.strip() for p in e.en_que_fijarse):
        raise ValueError("El encargo necesita al menos un punto en qué fijarse.")
    if e.subagente in RECEPTORES and not e.hallazgos:
        raise ValueError(f"{e.subagente} trabaja con hallazgos: el encargo debe traerlos.")
    if e.subagente in INVESTIGADORES and e.hallazgos:
        raise ValueError(f"{e.subagente} investiga por su cuenta: su encargo no lleva hallazgos de otros.")
    if e.subagente in INVESTIGADORES and e.fuentes:
        raise ValueError(f"{e.subagente} cita los fuente_id que le devuelven sus herramientas: no recibe fuentes.")


def citadas(subagente: str, hallazgos: dict | None) -> set[str]:
    """Los fuente_id que cita lo que recibe un subagente (#77): síntesis, los de los hallazgos de los investigadores;
    redacción, los de las causas y contradicciones de la síntesis. Desde la #79, también los de no_cubierto."""
    if not hallazgos:
        return set()
    if subagente == "sintesis":
        return fuentes_de(hallazgos)
    if subagente == "redaccion":
        return fuentes_de_sintesis(hallazgos)
    return set()


def fuentes_citadas(e: Encargo) -> dict[str, str]:
    """La sección "Fuentes citadas": solo lo citado, no todas las consultas de las corridas (#77)."""
    ids = citadas(e.subagente, e.hallazgos)
    return {i: f for i, f in (e.fuentes or {}).items() if i in ids}


def armar_encargo(e: Encargo) -> str:
    """El texto del encargo, en Markdown, con todas las secciones. Lanza ValueError si falta algo."""
    _validar(e)
    partes = [
        f"# Encargo para {e.subagente}",
        "Todo lo que sabes de esta investigación está en este encargo.",
        f"{SECCIONES[0]}\n{e.pregunta.strip()}",
        f"{SECCIONES[1]}\nDel {e.desde} al {e.hasta} (fecha del pedido, ambos incluidos).",
        # #77: el modelo contrastaba las fechas de los datos con la fecha real del entorno
        f"{SECCIONES[2]}\nHaz la investigación como si hoy fuera el {e.hoy}, la fecha de corte de los datos: no "
        f"compares las fechas con la fecha real del sistema. Para esta investigación, hoy es {e.hoy}.",
        f"{SECCIONES[3]}\n" + "\n".join(f"- {p.strip()}" for p in e.en_que_fijarse),
    ]
    if e.subagente in PRACTICAS:
        partes.append(f"{SECCION_PRACTICAS}\n" + "\n".join(f"- {p}" for p in PRACTICAS[e.subagente]))
    formato = _INSTRUCCION_FORMATO[e.subagente]
    if e.subagente in _FORMATO:
        formato += "\n\n```json\n" + json.dumps(_FORMATO[e.subagente], ensure_ascii=False, indent=2) + "\n```"
        formato += "\n\n" + _REGLA_ORIGEN
    partes.append(f"{SECCIONES[4]}\n{formato}")
    if e.hallazgos:
        partes.append(f"{SECCION_HALLAZGOS}\n```json\n{json.dumps(e.hallazgos, ensure_ascii=False, indent=2)}\n```")
    if fuentes := fuentes_citadas(e):
        partes.append(f"{SECCION_FUENTES}\n" + "\n".join(f"- {i}: `{f}`" for i, f in sorted(fuentes.items())))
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


def encargo_de_prueba(subagente: str, hallazgos: dict | None = None, fuentes: dict | None = None, *,
                      hoy: str) -> Encargo:
    """`hoy` es la fecha de corte de la base (consultas.fecha_de_corte()): no se escribe a mano."""
    return Encargo(subagente=subagente, pregunta=PREGUNTA_PRUEBA, desde=PERIODO_PRUEBA[0], hasta=PERIODO_PRUEBA[1],
                   en_que_fijarse=EN_QUE_FIJARSE_PRUEBA[subagente], hoy=hoy, hallazgos=hallazgos, fuentes=fuentes)
