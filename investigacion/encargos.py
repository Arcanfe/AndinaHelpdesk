"""El encargo (brief) de cada subagente (etapa 5.2, bitácora #72).

Un subagente no sabe nada más que lo que trae su encargo (no ve la conversación del coordinador), así que el encargo
lleva todo: la pregunta, el período, en qué fijarse, el formato de salida y, para síntesis y redacción, los hallazgos
que reciben. Lo arma el código, siempre con las mismas secciones, para que nunca falte una.

Desde la #77, todo encargo trae la fecha del análisis (la fecha de corte de los datos, leída de la base) y la sección
de fuentes de síntesis y redacción trae solo los fuente_id citados en lo que reciben.
Desde la 5.3 (#81): `enfoque` (dos encargos enfocados para datos), `verificacion` (lo que pide la revisión para la
segunda vuelta) y el encargo de `revision`.
"""

import json
from dataclasses import dataclass, field
from datetime import date

from .salidas import fuentes_de, fuentes_de_sintesis
from .subagentes import INVESTIGADORES, SUBAGENTES, UNICO

RECEPTORES = ("sintesis", "revision", "redaccion")  # Reciben hallazgos en vez de investigar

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

FORMATO_REVISION = {
    "verificaciones": [{
        "subagente": "datos o tickets",
        "motivo": "Qué afirmación o número de los hallazgos te hace dudar, con su fuente_id.",
        "encargo": "Qué medir, con qué filtros o grupo, frente a qué comparación y en qué período.",
    }],
}

_INSTRUCCION_FORMATO = {
    "datos": "Responde SOLO con un JSON con esta forma (los valores son un ejemplo):",
    "tickets": "Responde SOLO con un JSON con esta forma (los valores son un ejemplo):",
    "sintesis": "Responde SOLO con un JSON con esta forma (los valores son un ejemplo):",
    UNICO: ("Responde SOLO con un JSON con esta forma (los valores son un ejemplo). Las `fuentes` son los `fuente_id` "
            "de tus consultas, copiados tal como llegan:"),
    "revision": ("Responde SOLO con un JSON con esta forma (los valores son un ejemplo). `verificaciones` lleva de "
                 "cero a dos elementos; vacía si nada merece otra medición:"),
    "redaccion": (
        "Responde SOLO con el informe en Markdown: un título (`# …`) y las secciones respuesta corta, causas, "
        "contradicciones entre fuentes y lo que no se pudo comprobar. Cada afirmación con su `fuente_id` entre "
        "corchetes, y al final una sección de fuentes con la consulta completa de cada id (de \"Fuentes citadas\")."
    ),
}
_FORMATO = {"datos": FORMATO_INVESTIGADOR, "tickets": FORMATO_INVESTIGADOR, "sintesis": FORMATO_SINTESIS,
            UNICO: FORMATO_SINTESIS, "revision": FORMATO_REVISION}  # 5.6: el único devuelve lo mismo que la síntesis
_CON_ORIGEN = ("datos", "tickets", "sintesis", UNICO)  # Los formatos con números (la regla de origen)

_REGLA_ORIGEN = (
    "Un número que declara un texto (un informe, un ticket) va con `origen: \"declarado\"` y, si el texto no da el "
    "conteo ni la base, con `conteo` y `base` en null: no lo conviertas en conteos. Un número que cuentas con una "
    "herramienta va con `origen: \"medido\"`, con su conteo y, si das una tasa, su base."
)

SECCIONES = ("## Pregunta", "## Período", "## Fecha del análisis", "## En qué fijarte", "## Formato de salida")
SECCION_HALLAZGOS = "## Hallazgos que recibes"
SECCION_FUENTES = "## Fuentes citadas"  # fuente_id → consulta completa, para síntesis y redacción (#74)
SECCION_PRACTICAS = "## Cómo investigar"
SECCION_ENFOQUE = "## Enfoque"
SECCION_VERIFICACION = "## Verificación pedida"
SECCION_COBERTURA = "## Cobertura de la investigación"  # 5.5 (#86): lo que no se pudo hacer, para síntesis y redacción
CON_COBERTURA = ("sintesis", "redaccion")

# Encargos enfocados de datos para la primera vuelta del coordinador (5.3, #81): uno pregunta qué grupo explica la
# subida y el otro mira las entregas. Generales, sin nombrar proveedores, transportadoras, regiones ni meses.
ENFOQUES: dict[str, dict[str, str]] = {
    "datos": {
        "que_cambio": (
            "Encuentra qué proveedor, producto o grupo explica la subida de la tasa de devolución. Compáralo con un "
            "control parecido (la misma categoría de otro proveedor, por ejemplo) y mide el total sin ese grupo, con "
            "`excluir`, para ver cuánto de la subida explica."
        ),
        "entregas": (
            "Encuentra dónde suben las entregas tarde (qué transportadora, qué región, la combinación de las dos y "
            "desde cuándo). Después mide si las devoluciones por \"llegó tarde\" suben DENTRO de ese grupo frente a "
            "antes y frente al resto, no en el total de la tienda, donde se diluyen."
        ),
    },
}
EN_QUE_FIJARSE_ENFOQUE: dict[str, tuple[str, ...]] = {
    "que_cambio": (
        "Si subió la tasa de devolución o solo la cantidad, mes por mes.",
        "Qué proveedor o producto cambió, desde cuándo y por qué motivo de devolución, frente a un control parecido.",
        "Cuánto queda de la subida al excluir ese grupo.",
        "Si los informes de calidad de los proveedores coinciden con lo que muestran las devoluciones.",
    ),
    "entregas": (
        "En qué transportadora y región suben las entregas tarde, y desde cuándo.",
        "Si las devoluciones por llegó tarde suben dentro de ese grupo, frente a antes y frente al resto.",
    ),
}
EN_QUE_FIJARSE_VERIFICACION = (
    "Lo que pide la verificación, con números medidos (conteo, base y tasa) y sus fuentes.",
    "Si el resultado confirma o contradice el hallazgo que la motivó, y por qué.",
)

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
        # 5.4 (#83): sumas a mano mal hechas en las corridas reales (#80)
        "No sumes filas a mano: si necesitas el total de un rango, consulta ese rango y usa `total`.",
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
        # 5.4 (#83, decisión del usuario)
        "Lo que cuentes leyendo los textos de buscar_tickets va como `declarado`; los conteos `medido` salen de "
        "contar_tickets (o del `total` de una búsqueda).",
    ),
}
PRACTICAS[UNICO] = PRACTICAS["datos"] + PRACTICAS["tickets"]  # 5.6: el único hace el trabajo de los dos


@dataclass(frozen=True)
class Encargo:
    subagente: str
    pregunta: str
    desde: str  # AAAA-MM-DD
    hasta: str
    en_que_fijarse: tuple[str, ...]
    hoy: str  # Fecha del análisis (#77): la de corte de los datos, leída de metadatos (consultas.fecha_de_corte)
    # Síntesis y revisión: {investigador o paso: salida}; redacción: la salida de síntesis
    hallazgos: dict | None = field(default=None)
    fuentes: dict | None = field(default=None)  # fuente_id → consulta completa de lo citado (receptores)
    enfoque: str | None = field(default=None)  # 5.3: "que_cambio" o "entregas" (solo datos)
    verificacion: str | None = field(default=None)  # 5.3: lo que pide la revisión (solo investigadores, vuelta dos)
    cobertura: tuple[str, ...] | None = field(default=None)  # 5.5: limitaciones del coordinador (síntesis y redacción)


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
    if e.subagente in (*INVESTIGADORES, UNICO) and e.hallazgos:
        raise ValueError(f"{e.subagente} investiga por su cuenta: su encargo no lleva hallazgos de otros.")
    if e.subagente in (*INVESTIGADORES, UNICO) and e.fuentes:
        raise ValueError(f"{e.subagente} cita los fuente_id que le devuelven sus herramientas: no recibe fuentes.")
    if e.enfoque is not None and e.enfoque not in ENFOQUES.get(e.subagente, {}):
        validos = ", ".join(ENFOQUES.get(e.subagente, {})) or "ninguno"
        raise ValueError(f"Enfoque '{e.enfoque}' no existe para {e.subagente} (válidos: {validos}).")
    if e.verificacion is not None and (e.subagente not in INVESTIGADORES or not e.verificacion.strip()):
        raise ValueError(f"La verificación es para un investigador ({', '.join(INVESTIGADORES)}) y no puede ir "
                         f"vacía; llegó para {e.subagente}.")
    if e.cobertura and e.subagente not in CON_COBERTURA:
        raise ValueError(f"La cobertura es para {' y '.join(CON_COBERTURA)}; llegó para {e.subagente}.")


def citadas(subagente: str, hallazgos: dict | None) -> set[str]:
    """Los fuente_id que cita lo que recibe un subagente (#77): síntesis, los de los hallazgos de los investigadores;
    redacción, los de las causas y contradicciones de la síntesis. Desde la #79, también los de no_cubierto."""
    if not hallazgos:
        return set()
    if subagente in ("sintesis", "revision"):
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
    if e.enfoque:
        partes.append(f"{SECCION_ENFOQUE}\n{ENFOQUES[e.subagente][e.enfoque]}")
    if e.subagente == UNICO:  # 5.6: los dos enfoques de la primera vuelta del coordinador, en el mismo encargo
        partes.append(f"{SECCION_ENFOQUE}\n" + "\n".join(f"- {t}" for t in ENFOQUES["datos"].values()))
    if e.verificacion:
        partes.append(f"{SECCION_VERIFICACION}\nEsta es una segunda medición que pidió la revisión de los hallazgos. "
                      f"Concéntrate en esto:\n\n{e.verificacion.strip()}")
    if e.subagente in PRACTICAS:
        partes.append(f"{SECCION_PRACTICAS}\n" + "\n".join(f"- {p}" for p in PRACTICAS[e.subagente]))
    formato = _INSTRUCCION_FORMATO[e.subagente]
    if e.subagente in _FORMATO:
        formato += "\n\n```json\n" + json.dumps(_FORMATO[e.subagente], ensure_ascii=False, indent=2) + "\n```"
        if e.subagente in _CON_ORIGEN:
            formato += "\n\n" + _REGLA_ORIGEN
    partes.append(f"{SECCIONES[4]}\n{formato}")
    if e.hallazgos:
        partes.append(f"{SECCION_HALLAZGOS}\n```json\n{json.dumps(e.hallazgos, ensure_ascii=False, indent=2)}\n```")
    if fuentes := fuentes_citadas(e):
        partes.append(f"{SECCION_FUENTES}\n" + "\n".join(f"- {i}: `{f}`" for i, f in sorted(fuentes.items())))
    if e.cobertura:
        partes.append(f"{SECCION_COBERTURA}\nLo que no se pudo hacer en esta investigación (pasos que fallaron o "
                      "quedaron incompletos, herramientas que no respondieron, topes). Donde no se pudo buscar, no hay "
                      "evidencia de que algo no exista:\n" + "\n".join(f"- {c.strip()}" for c in e.cobertura))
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
    "revision": (
        "Afirmaciones de que algo no se puede medir o no explica la pregunta.",
        "Efectos medidos en todo el universo y no en el grupo donde algo cambia.",
        "Números que no cuadran entre hallazgos.",
    ),
    "redaccion": (
        "Que quien lea el informe entienda la respuesta en el primer párrafo.",
        "Que cada número lleve su conteo y su fuente.",
    ),
}
# 5.6 (#88): el único recibe lo de datos y tickets y lo que se le pide a la síntesis
EN_QUE_FIJARSE_PRUEBA[UNICO] = (EN_QUE_FIJARSE_PRUEBA["datos"] + EN_QUE_FIJARSE_PRUEBA["tickets"]
                                + EN_QUE_FIJARSE_PRUEBA["sintesis"])


def encargo_de_prueba(subagente: str, hallazgos: dict | None = None, fuentes: dict | None = None, *,
                      hoy: str) -> Encargo:
    """`hoy` es la fecha de corte de la base (consultas.fecha_de_corte()): no se escribe a mano."""
    return Encargo(subagente=subagente, pregunta=PREGUNTA_PRUEBA, desde=PERIODO_PRUEBA[0], hasta=PERIODO_PRUEBA[1],
                   en_que_fijarse=EN_QUE_FIJARSE_PRUEBA[subagente], hoy=hoy, hallazgos=hallazgos, fuentes=fuentes)
