"""Revisión incremental de un PR (etapa 6.5, bitácora #100): al revisar un commit nuevo, reportar solo lo nuevo.

El PR se revisa primero en c1 (`revisar_inicial`: el diff de la base a c1) y después en c2
(`revisar_incremental`: el diff ACUMULADO de la base a c2). Entre las dos, `estado.json` guarda los hallazgos
anteriores, cada uno con su huella (`HUELLA`).

Tres estrategias para la revisión 2, todas con una pasada y la variante `ejemplos` (#99):
- `filtro_codigo`: se revisa el acumulado completo y el código descarta los hallazgos cuya huella coincide con la de
  uno anterior;
- `en_prompt`: el revisor recibe los hallazgos anteriores (por stdin, como dato no confiable, `revisar(anteriores=)`)
  con la instrucción de reportar solo lo nuevo;
- `ambas`: en_prompt y, sobre lo que devuelva, el filtro.

Después de la revisión 2, cada hallazgo anterior queda `abierto` o `resuelto` (`actualizar_estado`), y los nuevos se
agregan como abiertos. Con el prompt (en_prompt y ambas), el estado lo decide el modelo: la salida trae `anteriores`
[{id, estado}], validada en código (cada id existe y no falta ninguno, con el reintento de la 6.1); la huella queda
solo como respaldo para un id que no venga clasificado. La estrategia por defecto es en_prompt (decisión del usuario,
#100): el filtro no evitó ningún repetido que el prompt no evitara y agrega el riesgo de esconder un error nuevo.
El revisor de un diff no cambia: este módulo solo lo llama.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Callable

from . import revisar as revisor
from .diff import textos_agregados

ESTRATEGIAS = ("filtro_codigo", "en_prompt", "ambas")
ESTRATEGIA_POR_DEFECTO = "en_prompt"
VARIANTE = "ejemplos"
ABIERTO, RESUELTO = "abierto", "resuelto"

# La huella de un hallazgo: con qué se reconoce el mismo hallazgo en un commit posterior, SIN el número de línea (las
# líneas se mueven cuando se agrega código arriba).
# - archivo: el del hallazgo;
# - categoria: la que le dio el revisor (otra categoría es otro hallazgo);
# - texto: el de la línea señalada, tal como está en el diff que se revisó, normalizado con `normalizar_linea()`:
#   sin los espacios del borde, con los espacios internos juntados en uno y sin un comentario final `# …`.
# Límites (decisión del usuario, normalización mínima): un reformateo que cambia algo más que espacios o el comentario
# (partir la línea, reescribir la expresión) da otra huella, así que el hallazgo queda `resuelto` y, si se reporta de
# nuevo, el filtro no lo reconoce (lo mide I5); y un arreglo en OTRA línea deja la huella intacta y el hallazgo
# `abierto`.
HUELLA = ("archivo", "categoria", "texto")


def _sin_comentario(texto: str) -> str:
    """Quita un comentario final `# …` que no esté dentro de un texto entre comillas."""
    comillas = None
    for i, c in enumerate(texto):
        if comillas:
            if c == comillas and texto[i - 1] != "\\":
                comillas = None
        elif c in "'\"":
            comillas = c
        elif c == "#":
            return texto[:i]
    return texto


def normalizar_linea(texto: str) -> str:
    return " ".join(_sin_comentario(texto).split())


def texto_de(hallazgo: dict, textos: dict[str, dict[int, str]]) -> str | None:
    """El texto normalizado de la línea que señala el hallazgo, en el diff de `textos`; None si no es agregada."""
    crudo = textos.get(hallazgo.get("archivo"), {}).get(hallazgo.get("linea"))
    return None if crudo is None else normalizar_linea(crudo)


def huella(hallazgo: dict, textos: dict[str, dict[int, str]]) -> dict:
    return {"archivo": hallazgo.get("archivo"), "categoria": hallazgo.get("categoria"),
            "texto": texto_de(hallazgo, textos)}


def misma_huella(a: dict, b: dict) -> bool:
    return all(a.get(k) == b.get(k) for k in HUELLA) and a.get("texto") is not None


# --- Estado entre revisiones -------------------------------------------------------------------------------------

def estado_inicial(hallazgos: list[dict], diff: str) -> dict:
    """El estado después de la revisión 1: cada hallazgo con su huella, abierto."""
    textos = textos_agregados(diff)
    return {"revision": 1, "hallazgos": [{**h, "id": f"A{i}", "huella": huella(h, textos), "revision": 1,
                                          "estado": ABIERTO} for i, h in enumerate(hallazgos, 1)]}


def _id(h: dict, i: int) -> str:
    return h.get("id") or f"A{i}"  # Un estado sin ids (antes del ajuste de la #100): por su posición


def actualizar_estado(estado: dict, diff: str, nuevos: list[dict], clasificacion: dict[str, str] | None = None) -> dict:
    """El estado después de una revisión más. Cada hallazgo anterior queda como lo clasificó el modelo
    (`clasificacion`: id → abierto/resuelto; `estado_por: "modelo"`) o, si no viene clasificado, por su huella
    (`estado_por: "huella"`): abierto si el texto sigue entre las líneas agregadas de su archivo en el diff acumulado,
    resuelto si ya no está (se borró o cambió). `linea_actual` es la primera línea con ese texto, si la hay. Los
    nuevos se agregan como abiertos, con ids que siguen la numeración."""
    textos = textos_agregados(diff)
    clasificacion = clasificacion or {}
    revision = estado["revision"] + 1
    anteriores = []
    for i, h in enumerate(estado["hallazgos"], 1):
        buscado = h["huella"]["texto"]
        lineas = sorted(n for n, t in textos.get(h["huella"]["archivo"], {}).items()
                        if buscado is not None and normalizar_linea(t) == buscado)
        ident = _id(h, i)
        if ident in clasificacion:
            nuevo_estado, por = clasificacion[ident], "modelo"
        else:
            nuevo_estado, por = (ABIERTO if lineas else RESUELTO), "huella"
        anteriores.append({**h, "id": ident, "estado": nuevo_estado, "estado_por": por,
                           "linea_actual": lineas[0] if lineas else None})
    agregados = [{**h, "id": f"A{len(anteriores) + i}", "huella": huella(h, textos), "revision": revision,
                  "estado": ABIERTO, "linea_actual": h["linea"]} for i, h in enumerate(nuevos, 1)]
    return {"revision": revision, "hallazgos": anteriores + agregados}


def para_el_prompt(estado: dict) -> list[dict]:
    """Los hallazgos anteriores tal como los recibe el revisor en `en_prompt`: id (con el que los clasifica), archivo,
    línea (en el commit donde se reportó), categoría, descripción y el texto de la línea. Ni la severidad ni la
    sugerencia: no hacen falta para reconocerlo."""
    return [{"id": _id(h, i), "archivo": h["archivo"], "linea": h["linea"], "categoria": h["categoria"],
             "descripcion": h["descripcion"], "texto_de_la_linea": h["huella"]["texto"]}
            for i, h in enumerate(estado["hallazgos"], 1)]


def filtrar(hallazgos: list[dict], estado: dict, diff: str) -> tuple[list[dict], list[dict]]:
    """(los que quedan, los descartados con la huella anterior que coincidió). Solo por huella: un hallazgo nuevo
    cerca de uno anterior queda, porque el número de línea no cuenta."""
    textos = textos_agregados(diff)
    quedan, descartados = [], []
    for h in hallazgos:
        propia = huella(h, textos)
        igual = next((a for a in estado["hallazgos"] if misma_huella(propia, a["huella"])), None)
        if igual is None:
            quedan.append(h)
        else:
            descartados.append({**h, "huella": propia, "coincide_con": {"linea": igual["linea"],
                                                                         "revision": igual["revision"]}})
    return quedan, descartados


# --- Las dos revisiones ------------------------------------------------------------------------------------------

def _escribir(carpeta: Path, nombre: str, datos: dict) -> None:
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / nombre).write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")


def revisar_inicial(diff: str, carpeta: Path, *, ejecutar: Callable = subprocess.run,
                    revisar_fn: Callable = revisor.revisar, variante: str = VARIANTE,
                    tope: float = revisor.TOPE_USD) -> tuple[dict, dict]:
    """Revisión 1 (base → c1): una pasada. Devuelve (resultado, estado) y escribe `estado.json` en `carpeta`."""
    r = revisar_fn(diff, carpeta, ejecutar=ejecutar, variante=variante, tope=tope)
    estado = estado_inicial(r["hallazgos"], diff)
    _escribir(carpeta, "estado.json", estado)
    return r, estado


def revisar_incremental(diff: str, estado: dict, carpeta: Path, *, estrategia: str = ESTRATEGIA_POR_DEFECTO,
                        ejecutar: Callable = subprocess.run, revisar_fn: Callable = revisor.revisar,
                        variante: str = VARIANTE, tope: float = revisor.TOPE_USD) -> dict:
    """Revisión siguiente sobre el diff ACUMULADO, con `estado` (el de la revisión anterior). La llamada al revisor va
    en `carpeta/revision`; aquí quedan `resultado.json` (lo reportado, lo crudo y lo descartado) y `estado.json`."""
    if estrategia not in ESTRATEGIAS:
        raise ValueError(f"Estrategia desconocida: {estrategia}; las válidas son {', '.join(ESTRATEGIAS)}.")
    con_prompt = estrategia in ("en_prompt", "ambas")
    con_filtro = estrategia in ("filtro_codigo", "ambas")
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / "diff.diff").write_text(diff, encoding="utf-8")
    _escribir(carpeta, "estado_anterior.json", estado)
    otros = {"anteriores": para_el_prompt(estado)} if con_prompt else {}
    try:
        r = revisar_fn(diff, carpeta / "revision", ejecutar=ejecutar, variante=variante, tope=tope, **otros)
    except revisor.FallaRevision as falla:
        _escribir(carpeta, "falla.json", falla.a_dict() | {"estrategia": estrategia, "variante": variante,
                                                           "llamadas": max(len(falla.historial or []), 1)})
        raise
    crudos = r["hallazgos"]
    reportados, descartados = filtrar(crudos, estado, diff) if con_filtro else (crudos, [])
    clasificacion = {a["id"]: a["estado"] for a in r.get("anteriores") or []} if con_prompt else None
    nuevo = actualizar_estado(estado, diff, reportados, clasificacion)
    resultado = {**r, "hallazgos": reportados, "crudos": crudos, "descartados": descartados,
                 "estrategia": estrategia, "variante": variante, "llamadas": len(r.get("historial") or []) or 1,
                 "estado_anterior": estado, "estado_pr": nuevo}
    _escribir(carpeta, "resultado.json", resultado)
    _escribir(carpeta, "estado.json", nuevo)
    return resultado


def estimar_costo(diff_c1: str, diff_c2: str, estrategia: str) -> tuple[float, float]:
    """(mínimo, máximo) de la revisión 2 de una estrategia; la de c1 se estima aparte (se comparte entre estrategias).
    En en_prompt y ambas, los hallazgos anteriores suman unos 1.500 caracteres de entrada."""
    extra = "x" * (1500 + len(revisor.INCREMENTAL)) if estrategia in ("en_prompt", "ambas") else ""
    return revisor.estimar_costo(diff_c2 + extra, VARIANTE)
