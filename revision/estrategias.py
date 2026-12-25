"""Estrategias para revisar un PR grande (etapa 6.4b, bitácora #99), sobre el revisor de un diff (`revisar.py`).

- `una_pasada`: todo el diff en una revisión, como en la 6.1 a la 6.4a.
- `por_archivo`: una revisión por archivo, cada una solo con su parte del diff.
- `por_archivo_mas_integracion`: lo anterior más una pasada de integración, que recibe el diff completo y los
  hallazgos por archivo, con la instrucción de buscar solo problemas entre archivos (`revisar.INTEGRACION`).

Todas usan la variante `ejemplos` y el mismo revisor: la misma validación, el mismo reintento y el mismo esquema. Los
hallazgos de todas las llamadas se juntan y se deduplican (mismo archivo y línea a ±3), contando los duplicados.

⚠️ Llama a la API (Haiku) y cuesta: tope de `TOPE_PR_USD` por PR, y cada llamada con el tope de una revisión.
"""

import json
import subprocess
from pathlib import Path
from typing import Callable

from . import revisar as revisor
from .diff import lineas_agregadas, partir_por_archivo

ESTRATEGIAS = ("una_pasada", "por_archivo", "por_archivo_mas_integracion")
ESTRATEGIA_POR_DEFECTO = "una_pasada"  # Decisión del usuario (bitácora #99): en PRs de 7 a 10 archivos no hubo dilución
VARIANTE = "ejemplos"  # La configuración base de la 6.4b (decisión del usuario)
TOPE_PR_USD = 0.30  # Por PR y estrategia; cada llamada, además, nunca más que revisor.TOPE_USD
TOLERANCIA_DUPLICADOS = 3  # Mismo archivo y línea a ±3: el mismo hallazgo (como la tolerancia del corrector)
CARACTERES_HALLAZGOS_ESTIMADOS = 1_500  # Lo que suman los hallazgos por archivo en la entrada de la integración


def partes_revisables(diff: str) -> list[tuple[str, str]]:
    """Las partes por archivo que tienen líneas agregadas: un archivo sin ellas no tiene nada que señalar solo (pero
    sí entra en el diff completo de la integración)."""
    return [(ruta, texto) for ruta, texto in partir_por_archivo(diff) if any(lineas_agregadas(texto).values())]


def juntar(pasadas: list[tuple[str, list[dict]]]) -> tuple[list[dict], int, int]:
    """Junta los hallazgos de las pasadas, en orden, y deduplica: uno en el mismo archivo y a ±3 líneas de uno ya
    guardado es un duplicado (se guarda el primero). Devuelve (hallazgos con su `origen`, duplicados, duplicados de
    la integración que repiten un hallazgo por archivo)."""
    guardados: list[dict] = []
    duplicados = duplicados_integracion = 0
    for origen, hallazgos in pasadas:
        for h in hallazgos:
            previo = next((g for g in guardados if g["archivo"] == h["archivo"]
                           and abs(g["linea"] - h["linea"]) <= TOLERANCIA_DUPLICADOS), None)
            if previo is not None:
                duplicados += 1
                previo["duplicados"] = previo.get("duplicados", 0) + 1
                if origen == "integracion" and previo["origen"] == "archivo":
                    duplicados_integracion += 1
                continue
            guardados.append({**h, "origen": origen})
    return guardados, duplicados, duplicados_integracion


def _locales(hallazgos: list[dict]) -> list[dict]:
    """Lo que recibe la integración de cada hallazgo por archivo (sin la sugerencia: no la necesita)."""
    return [{k: h.get(k) for k in ("archivo", "linea", "severidad", "categoria", "descripcion")} for h in hallazgos]


def revisar_pr(diff: str, carpeta: Path, *, estrategia: str = ESTRATEGIA_POR_DEFECTO, ejecutar: Callable = subprocess.run,
               preparacion: tuple[str, ...] | list[str] = (), tope_pr: float = TOPE_PR_USD,
               revisar_fn: Callable = revisor.revisar, variante: str = VARIANTE) -> dict:
    """Revisa el PR con la estrategia; cada llamada en su subcarpeta (`pasada`, `archivo-NN`, `integracion`) y el
    resultado junto en `carpeta/resultado.json`. Si ninguna llamada da una salida válida, escribe `falla.json` y lanza
    `FallaRevision`. `preparacion` se acepta por compatibilidad con el lote (solo la usa `con_repo`)."""
    if estrategia not in ESTRATEGIAS:
        raise ValueError(f"Estrategia desconocida: {estrategia!r}; las válidas son {', '.join(ESTRATEGIAS)}.")
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / "diff.diff").write_text(diff, encoding="utf-8")
    gastado = 0.0
    pasadas: list[dict] = []
    hallazgos_por_pasada: list[tuple[str, list[dict]]] = []

    def una(nombre: str, archivo: str | None, texto: str, origen: str, integracion: list[dict] | None = None):
        nonlocal gastado
        restante = tope_pr - gastado
        fila = {"nombre": nombre, "archivo": archivo, "origen": origen}
        if restante < revisor.PRESUPUESTO_MINIMO_REINTENTO:
            pasadas.append(fila | {"estado": "sin_presupuesto", "costo_usd": 0.0, "llamadas": 0, "hallazgos": 0})
            return None
        try:
            r = revisar_fn(texto, carpeta / nombre, ejecutar=ejecutar, variante=variante,
                           tope=min(revisor.TOPE_USD, restante),
                           integracion=integracion)
        except revisor.FallaRevision as f:
            gastado += float(f.costo_usd or 0)
            pasadas.append(fila | {"estado": "falla", "tipo": f.tipo, "mensaje": f.mensaje,
                                   "costo_usd": float(f.costo_usd or 0), "llamadas": max(len(f.historial or []), 1),
                                   "hallazgos": 0})
            return None
        gastado += float(r["costo_usd"])
        pasadas.append(fila | {"estado": r["estado"], "costo_usd": float(r["costo_usd"]),
                               "llamadas": len(r.get("historial") or []) or 1, "turnos": r.get("turnos"),
                               "hallazgos": len(r["hallazgos"])})
        hallazgos_por_pasada.append((origen, r["hallazgos"]))
        return r

    resumenes = []
    if estrategia == "una_pasada":
        r = una("pasada", None, diff, "pasada")
        if r:
            resumenes.append(r.get("resumen") or "")
    else:
        locales: list[dict] = []
        partes = partes_revisables(diff)
        for n, (ruta, texto) in enumerate(partes, start=1):
            r = una(f"archivo-{n:02d}", ruta, texto, "archivo")
            if r:
                locales += r["hallazgos"]
                resumenes.append(f"{ruta}: {r.get('resumen') or ''}")
        if estrategia == "por_archivo_mas_integracion":
            if len(partes) < 2:
                pasadas.append({"nombre": "integracion", "archivo": None, "origen": "integracion",
                                "estado": "omitida", "motivo": "un solo archivo con líneas agregadas",
                                "costo_usd": 0.0, "llamadas": 0, "hallazgos": 0})
            else:
                r = una("integracion", None, diff, "integracion", _locales(locales))
                if r:
                    resumenes.append(f"integración: {r.get('resumen') or ''}")

    validas = [p for p in pasadas if p["estado"] in ("valido", "corregido_en_reintento")]
    comunes = {"estrategia": estrategia, "variante": variante, "pasadas": pasadas,
               "llamadas": sum(p["llamadas"] for p in pasadas), "costo_usd": round(gastado, 6)}
    if not validas:
        falla = revisor.FallaRevision("todas_las_pasadas", f"Ninguna de las {len(pasadas)} pasada(s) dio una salida "
                                                           "válida.")
        falla.costo_usd = gastado
        (carpeta / "falla.json").write_text(json.dumps(falla.a_dict() | comunes, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
        raise falla
    hallazgos, duplicados, duplicados_integracion = juntar(hallazgos_por_pasada)
    resultado = {
        "estado": "valido",
        "hallazgos": hallazgos,
        "resumen": "\n".join(resumenes),
        **comunes,
        "turnos": sum(int(p.get("turnos") or 0) for p in pasadas),
        "duplicados": duplicados,
        "duplicados_integracion": duplicados_integracion,
        "partes_fallidas": [p["archivo"] or p["nombre"] for p in pasadas if p["estado"] in ("falla", "sin_presupuesto")],
    }
    (carpeta / "resultado.json").write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
    return resultado


def estimar_costo_pr(diff: str, estrategia: str, tope_pr: float = TOPE_PR_USD) -> tuple[float, float]:
    """(mínimo, máximo) en USD sin llamar a la API: la suma de lo que estima el revisor para cada llamada."""
    if estrategia == "una_pasada":
        llamadas = [diff]
    else:
        partes = partes_revisables(diff)
        llamadas = [texto for _, texto in partes]
        if estrategia == "por_archivo_mas_integracion" and len(partes) >= 2:
            llamadas.append(diff + "x" * CARACTERES_HALLAZGOS_ESTIMADOS)
    estimados = [revisor.estimar_costo(texto, VARIANTE) for texto in llamadas]
    return sum(e[0] for e in estimados), min(sum(e[1] for e in estimados), tope_pr)
