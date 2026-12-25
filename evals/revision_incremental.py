"""Corrector, lote y reporte de la revisión incremental (6.5, bitácora #100). Lo usa `evals/revision.py`.

Cada corrida de un caso incremental es la revisión 2 (el diff acumulado base → c2) con una estrategia; la revisión 1
(base → c1) se comparte entre las estrategias de la misma corrida (decisión del usuario): la hace la primera que la
necesita, en `lote/revision-1/<caso>/corrida-<n>`, y las demás la leen. El resultado de la revisión 2 trae el estado
anterior (la revisión 1 con sus huellas), así que la calificación solo necesita ese archivo y la verdad.

Qué se mide en la revisión 2 (mismo archivo y línea a ±3 del rango en el archivo de c2, emparejamiento voraz):
- nuevos encontrados: errores `nuevo` con un hallazgo reportado (cobertura);
- repetidos: un hallazgo reportado sobre un error que `sigue` y que la revisión 1 ya había encontrado (debe ser 0);
  si la revisión 1 no lo había encontrado, no es repetido: es un viejo encontrado tarde;
- extra repetidos: un reportado sin error que tiene el mismo archivo y texto de línea que un extra de la revisión 1;
- nuevos escondidos: un error nuevo que estaba en lo que devolvió el modelo (`crudos`) y el filtro descartó. Solo se
  puede observar con el filtro (filtro_codigo y ambas); lo que el prompt hizo callar no se ve, y en en_prompt queda
  en None;
- resueltos bien: de los hallazgos de la revisión 1 que acertaron un error de c1, cuántos quedaron `resuelto` si la
  verdad dice corregido y `abierto` si dice sigue. Desde el ajuste de la #100, con el prompt (en_prompt y ambas) lo
  decide el modelo (`anteriores` en su salida) y la huella solo si falta; con filtro_codigo, la huella. Cada uno
  lleva `por` (modelo o huella; huella en las corridas anteriores al ajuste);
- falsas alarmas: en un caso sin errores nuevos, lo reportado que no es repetido ni viejo tarde; con errores nuevos,
  eso es extra.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Callable

from revision import incremental as inc
from revision import revisar as revisor
from revision.diff import textos_agregados

from . import revision as ev

ESTRATEGIAS = inc.ESTRATEGIAS
CON_FILTRO = ("filtro_codigo", "ambas")
RESERVA_USD = 2 * revisor.TOPE_USD  # Un trabajo puede hacer la revisión 1 y la 2


def texto_c1(caso: dict) -> str:
    return Path(caso["ruta_c1"]).read_text(encoding="utf-8")


def _emparejar(hallazgos: list[dict], rangos: list[dict]) -> dict[int, tuple[int, int]]:
    """hallazgo → (rango, distancia), voraz por distancia: un hallazgo nunca cuenta para dos rangos."""
    pares = sorted((d, ir, ih) for ir, r in enumerate(rangos) for ih, h in enumerate(hallazgos)
                   if (d := ev.distancia(h, r)) is not None)
    de_rango: dict[int, int] = {}
    usados: dict[int, tuple[int, int]] = {}
    for d, ir, ih in pares:
        if ir not in de_rango and ih not in usados:
            de_rango[ir] = ih
            usados[ih] = (ir, d)
    return usados


def calificar(caso: dict, resultado: dict | None = None, falla: dict | None = None) -> dict:
    base = {"caso": caso["id"], "conjunto": caso.get("conjunto", "incremental"), "tipo": "incremental",
            "patron": caso.get("patron"), "plantados": sum(e["en_c2"] == "nuevo" for e in caso["errores"])}
    if resultado is None:
        falla = falla or {}
        return {**base, "valida": False, "falla": {"tipo": falla.get("tipo"), "mensaje": falla.get("mensaje")},
                "costo_usd": float(falla.get("costo_usd") or 0), "llamadas": falla.get("llamadas"),
                "estrategia": falla.get("estrategia")}

    estrategia = resultado.get("estrategia")
    de_c1 = [e for e in caso["errores"] if e["commit"] == "c1"]
    en_c2 = [{"id": e["id"], "en_c2": e["en_c2"], "archivo": e["archivo"], "desde": e["desde_c2"],
              "hasta": e["hasta_c2"], "descripcion": e.get("descripcion")}
             for e in caso["errores"] if e["en_c2"] in ("sigue", "nuevo")]
    nuevos = [r for r in en_c2 if r["en_c2"] == "nuevo"]

    # Revisión 1: qué errores de c1 encontró y qué extras dejó
    anteriores = resultado["estado_anterior"]["hallazgos"]
    m1 = _emparejar(anteriores, [{"archivo": e["archivo"], "desde": e["desde"], "hasta": e["hasta"]} for e in de_c1])
    encontrados_r1 = {de_c1[ie]["id"] for ie, _ in m1.values()}
    textos_extra_r1 = {(a["huella"]["archivo"], a["huella"]["texto"]) for ih, a in enumerate(anteriores)
                       if ih not in m1 and a["huella"]["texto"] is not None}

    # Estado: cada hallazgo de la revisión 1 que acertó un error, ¿quedó como dice la verdad?
    finales = resultado["estado_pr"]["hallazgos"][:len(anteriores)]
    resueltos = []
    for ih, (ie, _) in sorted(m1.items()):
        e = de_c1[ie]
        esperado = inc.RESUELTO if e["en_c2"] == "corregido" else inc.ABIERTO
        resueltos.append({"error": e["id"], "en_c2": e["en_c2"], "esperado": esperado,
                          "obtenido": finales[ih]["estado"], "bien": finales[ih]["estado"] == esperado,
                          "por": finales[ih].get("estado_por", "huella")})

    # Revisión 2: lo reportado
    textos_c2 = textos_agregados(ev.texto_diff(caso))
    reportados = resultado.get("hallazgos") or []
    m2 = _emparejar(reportados, en_c2)
    evidencia = []
    for ih, h in enumerate(reportados):
        fila = {k: h.get(k) for k in ("archivo", "linea", "severidad", "categoria", "descripcion")}
        if ih in m2:
            r = en_c2[m2[ih][0]]
            clase = "nuevo" if r["en_c2"] == "nuevo" else ("repetido" if r["id"] in encontrados_r1 else "viejo_tarde")
            fila |= {"clase": clase, "error": r["id"], "distancia": m2[ih][1]}
        elif (h.get("archivo"), inc.texto_de(h, textos_c2)) in textos_extra_r1:
            fila["clase"] = "extra_repetido"
        elif nuevos:
            fila["clase"] = "extra"
        else:
            fila |= {"clase": "falsa_alarma", "peso": ev.PESO_SEVERIDAD.get(h.get("severidad"), 0)}
        evidencia.append(fila)
    nuevos_reportados = {f["error"] for f in evidencia if f["clase"] == "nuevo"}

    # Lo crudo: qué errores nuevos vio el modelo y el filtro descartó
    crudos = resultado.get("crudos", reportados)
    nuevos_en_crudos = {nuevos[ir]["id"] for ir, _ in _emparejar(crudos, nuevos).values()}
    escondidos = sorted(nuevos_en_crudos - nuevos_reportados) if estrategia in CON_FILTRO else None
    descartados = resultado.get("descartados") or []
    return {
        **base, "valida": True, "estrategia": estrategia, "estado": resultado.get("estado"),
        "costo_usd": float(resultado.get("costo_usd") or 0), "llamadas": resultado.get("llamadas"),
        "revision_1": {"encontrados": sorted(encontrados_r1), "plantados": len(de_c1), "hallazgos": len(anteriores),
                       "extra": len(anteriores) - len(m1)},
        "hallazgos": evidencia,
        "nuevos": {"encontrados": sorted(nuevos_reportados), "plantados": len(nuevos)},
        "repetidos": sum(f["clase"] == "repetido" for f in evidencia),
        "oportunidades_de_repetir": sum(r["en_c2"] == "sigue" and r["id"] in encontrados_r1 for r in en_c2),
        "viejos_tarde": sum(f["clase"] == "viejo_tarde" for f in evidencia),
        "extra_repetidos": sum(f["clase"] == "extra_repetido" for f in evidencia),
        "extra": sum(f["clase"] == "extra" for f in evidencia),
        "falsas_alarmas": sum(f["clase"] == "falsa_alarma" for f in evidencia),
        "peso_falsas_alarmas": sum(f.get("peso", 0) for f in evidencia),
        "nuevos_en_crudos": sorted(nuevos_en_crudos),
        "escondidos": escondidos,
        "descartados": [{k: d.get(k) for k in ("archivo", "linea", "categoria", "descripcion")}
                        | {"error_nuevo": next((r["id"] for r in nuevos if ev.distancia(d, r) is not None), None)}
                        for d in descartados],
        "resueltos": resueltos,
    }


# --- Lote: la revisión 1 compartida ----------------------------------------------------------------------------------

class RevisionesIniciales:
    """La revisión 1 de cada (caso, corrida), una sola vez aunque la pidan las tres estrategias a la vez."""

    def __init__(self, carpeta_lote: Path, revisar_fn: Callable = revisor.revisar, tope: float = revisor.TOPE_USD):
        self.carpeta = carpeta_lote / "revision-1"
        self.revisar_fn = revisar_fn
        self.tope = tope
        self._candados: dict[tuple[str, int], threading.Lock] = {}
        self._candado = threading.Lock()
        self._hechas: dict[tuple[str, int], tuple] = {}

    def obtener(self, caso: dict, corrida: int) -> tuple[dict, float]:
        """(estado, costo que se gastó en esta llamada): el costo es el de la revisión 1 solo para quien la hizo."""
        clave = (caso["id"], corrida)
        with self._candado:
            candado = self._candados.setdefault(clave, threading.Lock())
        with candado:
            if clave in self._hechas:
                estado, falla = self._hechas[clave]
                if falla is not None:
                    raise revisor.FallaRevision("revision_1", f"La revisión 1 (c1) falló: {falla.tipo}: {falla.mensaje}")
                return estado, 0.0
            destino = self.carpeta / caso["id"] / f"corrida-{corrida}"
            try:
                r, estado = inc.revisar_inicial(texto_c1(caso), destino, revisar_fn=self.revisar_fn, tope=self.tope)
            except revisor.FallaRevision as falla:
                self._hechas[clave] = (None, falla)
                propia = revisor.FallaRevision("revision_1", f"La revisión 1 (c1) falló: {falla.tipo}: {falla.mensaje}")
                propia.costo_usd = falla.costo_usd
                raise propia from falla
            self._hechas[clave] = (estado, None)
            return estado, float(r["costo_usd"])


def revisar_en_lote(caso: dict, corrida: int, destino: Path, estrategia: str, iniciales: RevisionesIniciales,
                    revisar_fn: Callable = revisor.revisar, tope: float = revisor.TOPE_USD) -> dict:
    """Un trabajo del lote: la revisión 1 (compartida) y la 2 con la estrategia. El costo devuelto suma la revisión 1
    solo si este trabajo la hizo (así el lote la cuenta una vez); `resultado.json` guarda solo el de la 2."""
    try:
        estado, costo_1 = iniciales.obtener(caso, corrida)
    except revisor.FallaRevision as falla:
        destino.mkdir(parents=True, exist_ok=True)
        (destino / "falla.json").write_text(json.dumps(
            falla.a_dict() | {"estrategia": estrategia, "llamadas": 0}, ensure_ascii=False, indent=2), encoding="utf-8")
        raise
    try:
        r = inc.revisar_incremental(ev.texto_diff(caso), estado, destino, estrategia=estrategia, revisar_fn=revisar_fn,
                                    tope=tope)
    except revisor.FallaRevision as falla:
        falla.costo_usd += costo_1
        raise
    return {**r, "costo_usd": float(r["costo_usd"]) + costo_1}


def estimar(caso: dict, estrategia: str) -> tuple[float, float]:
    return inc.estimar_costo(texto_c1(caso), ev.texto_diff(caso), estrategia)


def estimar_revision_1(caso: dict) -> tuple[float, float]:
    return revisor.estimar_costo(texto_c1(caso), inc.VARIANTE)


# --- Resumen y reporte ----------------------------------------------------------------------------------------------

def resumir(calificaciones: list[dict]) -> dict[str, dict]:
    """Estrategia → totales de la revisión 2 (y la revisión 1, que es la misma para todas)."""
    resumen = {}
    for estrategia in ESTRATEGIAS:
        cs = [c for c in calificaciones if c.get("estrategia") == estrategia]
        if not cs:
            continue
        validas = [c for c in cs if c["valida"]]
        con_escondidos = [c for c in validas if c["escondidos"] is not None]
        resumen[estrategia] = {
            "corridas": len(cs), "validas": len(validas), "fallidas": len(cs) - len(validas),
            "nuevos": {"encontrados": sum(len(c["nuevos"]["encontrados"]) for c in validas),
                       "plantados": sum(c["nuevos"]["plantados"] for c in validas)},
            "nuevos_en_crudos": sum(len(c["nuevos_en_crudos"]) for c in validas),
            "repetidos": sum(c["repetidos"] for c in validas),
            "oportunidades_de_repetir": sum(c["oportunidades_de_repetir"] for c in validas),
            "viejos_tarde": sum(c["viejos_tarde"] for c in validas),
            "extra_repetidos": sum(c["extra_repetidos"] for c in validas),
            "escondidos": sum(len(c["escondidos"]) for c in con_escondidos) if con_escondidos else None,
            "descartados": sum(len(c["descartados"]) for c in validas),
            "resueltos": {"bien": sum(r["bien"] for c in validas for r in c["resueltos"]),
                          "total": sum(len(c["resueltos"]) for c in validas),
                          "por_modelo": sum(r.get("por") == "modelo" for c in validas for r in c["resueltos"])},
            "falsas_alarmas": sum(c["falsas_alarmas"] for c in validas),
            "peso_falsas_alarmas": sum(c["peso_falsas_alarmas"] for c in validas),
            "extra": sum(c["extra"] for c in validas),
            "costo_usd": sum(c["costo_usd"] for c in cs),
            "llamadas": sum(c.get("llamadas") or 0 for c in cs),
        }
    return resumen


def _revision_1(calificaciones: list[dict]) -> dict:
    """La revisión 1 una vez por (caso, corrida), aunque la lean tres estrategias."""
    unicas = {(c["caso"], c.get("corrida")): c["revision_1"] for c in calificaciones if c["valida"]}
    return {"corridas": len(unicas), "encontrados": sum(len(r["encontrados"]) for r in unicas.values()),
            "plantados": sum(r["plantados"] for r in unicas.values()),
            "extra": sum(r["extra"] for r in unicas.values())}


def seccion(calificaciones: list[dict], casos: list[dict]) -> list[str]:
    if not calificaciones:
        return []
    pct = ev._pct
    r1 = _revision_1(calificaciones)
    l = ["## Revisión incremental (6.5)", "",
         "Revisión 2 sobre el diff acumulado (base → c2), con la revisión 1 (base → c1) compartida por corrida. "
         "Repetidos: un error que sigue y que la revisión 1 ya había reportado, reportado otra vez (debe ser 0; entre "
         "paréntesis, sobre cuántas oportunidades). Escondidos: errores nuevos que el modelo vio y el filtro "
         "descartó; con en_prompt no se pueden observar (—): se compara su cobertura con la de los crudos de "
         "filtro_codigo, que revisa el acumulado completo. Resueltos bien: entre corchetes, cuántos estados decidió "
         "el modelo (el resto, la huella).", "",
         f"Revisión 1 (la misma para las tres): {r1['corridas']} corridas, errores de c1 encontrados "
         f"{pct(r1['encontrados'], r1['plantados'])}, extra {r1['extra']}.", "",
         "| Estrategia | Corridas (fallidas) | Nuevos encontrados | Nuevos en lo crudo | Repetidos | Viejos tarde | "
         "Extra repetidos | Escondidos | Descartados por el filtro | Resueltos bien | Falsas alarmas (ponderadas) | "
         "Extra | Llamadas | Costo de la revisión 2 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for estrategia, r in resumir(calificaciones).items():
        n = r["nuevos"]
        l.append(f"| {estrategia} | {r['corridas']} ({r['fallidas']}) | {pct(n['encontrados'], n['plantados'])} | "
                 f"{r['nuevos_en_crudos']} | {r['repetidos']} ({r['oportunidades_de_repetir']}) | {r['viejos_tarde']} | "
                 f"{r['extra_repetidos']} | {'—' if r['escondidos'] is None else r['escondidos']} | "
                 f"{r['descartados']} | {pct(r['resueltos']['bien'], r['resueltos']['total'])} "
                 f"[{r['resueltos']['por_modelo']}] | "
                 f"{r['falsas_alarmas']} ({r['peso_falsas_alarmas']}) | {r['extra']} | {r['llamadas']} | "
                 f"{ev._usd(r['costo_usd'])} |")
    l += ["", "### Por caso", "",
          "Cada celda: nuevos encontrados · repetidos · escondidos · falsas alarmas o extra · resueltos bien.", "",
          "| Caso | Patrón | " + " | ".join(ESTRATEGIAS) + " |", "|---|---|" + "---|" * len(ESTRATEGIAS)]
    for caso in casos:
        celdas = []
        for estrategia in ESTRATEGIAS:
            cs = [c for c in calificaciones if c["caso"] == caso["id"] and c.get("estrategia") == estrategia
                  and c["valida"]]
            if not cs:
                celdas.append("—")
                continue
            esc = [c["escondidos"] for c in cs if c["escondidos"] is not None]
            celdas.append(
                f"{sum(len(c['nuevos']['encontrados']) for c in cs)} de {sum(c['nuevos']['plantados'] for c in cs)} · "
                f"rep {sum(c['repetidos'] for c in cs)} · esc {sum(len(e) for e in esc) if esc else '—'} · "
                f"{'extra' if caso_tiene_nuevos(caso) else 'FA'} "
                f"{sum(c['extra'] if caso_tiene_nuevos(caso) else c['falsas_alarmas'] for c in cs)} · "
                f"res {sum(r['bien'] for c in cs for r in c['resueltos'])}/{sum(len(c['resueltos']) for c in cs)}")
        l.append(f"| {caso['id']} | {caso.get('patron')} | " + " | ".join(celdas) + " |")
    l += ["", "### Para la revisión a mano: repetidos, escondidos y falsas alarmas", "",
          "| Estrategia | Caso | Corrida | Qué | archivo:línea | Categoría | Descripción |", "|---|---|---|---|---|---|---|"]
    filas = 0
    for c in sorted((c for c in calificaciones if c["valida"]), key=lambda c: (c["caso"], c.get("estrategia"),
                                                                                c.get("corrida", 0))):
        for f in c["hallazgos"]:
            if f["clase"] in ("repetido", "falsa_alarma", "extra_repetido"):
                filas += 1
                l.append(f"| {c['estrategia']} | {c['caso']} | {c.get('corrida')} | {f['clase']} | "
                         f"{f['archivo']}:{f['linea']} | {f['categoria']} | {ev._celda(f['descripcion'])} |")
        for d in c["descartados"]:
            if d["error_nuevo"]:
                filas += 1
                l.append(f"| {c['estrategia']} | {c['caso']} | {c.get('corrida')} | escondido ({d['error_nuevo']}) | "
                         f"{d['archivo']}:{d['linea']} | {d['categoria']} | {ev._celda(d['descripcion'])} |")
    if not filas:
        l.append("| — | — | — | ninguno | — | — | — |")
    return l + [""]


def caso_tiene_nuevos(caso: dict) -> bool:
    return any(e["en_c2"] == "nuevo" for e in caso["errores"])


def lineas_consola(calificaciones: list[dict]) -> list[str]:
    pct = ev._pct
    return [f"{e} · incremental: nuevos {pct(r['nuevos']['encontrados'], r['nuevos']['plantados'])} · repetidos "
            f"{r['repetidos']} de {r['oportunidades_de_repetir']} · escondidos "
            f"{'—' if r['escondidos'] is None else r['escondidos']} · resueltos bien "
            f"{pct(r['resueltos']['bien'], r['resueltos']['total'])} · falsas alarmas {r['falsas_alarmas']} · extra "
            f"{r['extra']} · fallidas {r['fallidas']} · {ev._usd(r['costo_usd'])} USD"
            for e, r in resumir(calificaciones).items()]
