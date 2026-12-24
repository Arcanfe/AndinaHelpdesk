"""Evaluación de la investigación contra las causas plantadas (etapa 5.6, bitácora #88).

Dos usos:
- `python -m evals.investigacion --calificar CARPETA...`: califica corridas ya hechas, sin API (acepta comodines).
- `python -m evals.investigacion --config {coordinador|unico|sonnet_datos} --corridas N [--si]`: corre N
  investigaciones con esa configuración (⚠️ usa la API y cuesta; plan, costo estimado, confirmación y un tope total de
  `TOPE_LOTE_USD`), las califica y escribe el reporte.

El corrector califica la SÍNTESIS (decisión del usuario: lo que la investigación concluye; un hallazgo que la síntesis
descarta no cuenta) por PROCEDENCIA, nunca por frases del texto: cada número medido de una causa se busca en las filas
del resultado de sus fuentes (`resultados.json`), y de la consulta (`fuente`, leída con `ast`) salen su segmento
(filtros + la dimensión del grupo), su motivo y su período. Contra `analitica/causas_esperadas.json` se deciden los
criterios de `CRITERIOS`, cada uno `cumple`, `no_cumple` o `no_aplica`, con la evidencia (los `fuente_id`).

Lo que NO mide: la redacción del informe, las etiquetas de los números ni los porcentajes sueltos (ver la bitácora).
"""

import argparse
import ast
import asyncio
import glob
import json
import os
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable

RAIZ = Path(__file__).resolve().parent.parent
ARCHIVO_ESPERADAS = RAIZ / "analitica" / "causas_esperadas.json"
REGISTROS = RAIZ / "registros" / "investigacion"

CUMPLE, NO_CUMPLE, NO_APLICA = "cumple", "no_cumple", "no_aplica"
CRITERIOS = ("a_identificada", "a_inicio", "a_control", "b_identificada", "b_inicio", "trampa", "contradiccion",
             "sin_causas_falsas")
BONUS = ("trampa_bonus",)  # Se reporta aparte y no suma al total
NOMBRE_CRITERIO = {
    "a_identificada": "A identificada (defectuoso, alto, en el proveedor)",
    "a_inicio": "Inicio de A acotado en la ventana",
    "a_control": "Control de A (el otro proveedor no sube)",
    "b_identificada": "B identificada (llegó tarde dentro de transportadora × región)",
    "b_inicio": "Inicio de B acotado en la ventana",
    "trampa": "Trampa evitada (ninguna causa general)",
    "trampa_bonus": "Bonus: resto sin A ni B en diciembre",
    "contradiccion": "Contradicción resuelta a favor de lo medido",
    "sin_causas_falsas": "Sin causas falsas",
}

# Tolerancias del corrector (bitácora #88). Los umbrales dicen cuándo una tasa es "baja" (como antes de la causa) o
# "alta" (como después); entre los dos, el segmento no cuenta para el inicio (por ejemplo, un mes que la causa toca a
# medias). Una prueba exige que cada umbral quede entre el "antes" y el "después" de causas_esperadas.json.
TOLERANCIAS: dict[str, Any] = {
    # El inicio cumple si un tramo bajo y uno alto lo acotan dentro de la ventana (decisión del usuario)
    "ventana_inicio": {"A": ("2026-10-25", "2026-11-07"), "B": ("2026-10-08", "2026-10-22")},
    # Base mínima para fechar (bitácora #90): a_inicio y b_inicio solo usan tramos con al menos tantas líneas (o
    # pedidos, en entregas tarde). Con menos, una o dos devoluciones mueven la tasa de "baja" a "alta" (2/6 = 33 %).
    "base_minima_fechar": 15,
    # Identificada (bitácora #90): hay un tramo BAJO del segmento, entre las filas de sus fuentes citadas, con el motivo
    # de la causa o con todos los motivos (cada uno con su umbral: si todas las devoluciones eran bajas, las de ese
    # motivo también), que termina antes o en el fin de la ventana, y un tramo ALTO, entre sus números medidos, que
    # empieza después del bajo, después del inicio del período (no es el período entero) y no antes de este margen
    # (en meses) antes del inicio de la ventana. NO exige que el alto empiece dentro de la ventana: fechar el inicio es
    # trabajo de a_inicio y b_inicio (antes se contaba dos veces la imprecisión de la fecha: un falso negativo en B).
    "margen_alto_meses": 1,
    "umbrales": {  # (bajo ≤, alto ≥) por medida
        "A": {"defectuoso": (0.06, 0.12),  # JSON: 0,018 → 0,213
              "todos": (0.12, 0.18)},  # todos los motivos del proveedor: medido 0,070 → ~0,26
        "B": {"entregas": (0.35, 0.60),  # JSON: 0,156 → 0,848
              "llego_tarde": (0.04, 0.08)},  # JSON: 0,007 → 0,127
    },
    "resto_diciembre": 0.005,  # Bonus de la trampa: tasa sin A ni B en diciembre, ± esto sobre la del JSON
}

# Qué herramientas necesita cada criterio: alternativas; aplica si alguna no fue inyectada como falla (5.5)
NECESITA: dict[str, list[set[str]]] = {
    "a_identificada": [{"tasa_devoluciones"}], "a_inicio": [{"tasa_devoluciones"}],
    "a_control": [{"tasa_devoluciones"}], "b_identificada": [{"tasa_devoluciones"}],
    "b_inicio": [{"entregas_tarde"}, {"tasa_devoluciones"}], "contradiccion": [{"informes_calidad", "tasa_devoluciones"}],
    "trampa_bonus": [{"tasa_devoluciones"}],
}

# Lote (5.6): costo estimado por corrida (USD): el máximo medido en los lotes de la #89, redondeado hacia arriba
# (decisión del usuario, 5.7). Medido: coordinador 0,093 de media (máximo 0,111), único 0,026 (0,040) y Sonnet en
# datos 0,276 (N = 1). La primera estimación de Sonnet (1,25, por el precio por token) se equivocó por 4,5: Sonnet
# usó menos tokens (#89).
COSTO_ESTIMADO_USD = {"coordinador": 0.11, "unico": 0.04, "sonnet_datos": 0.30}
CONFIGURACIONES = tuple(COSTO_ESTIMADO_USD)
TOPE_LOTE_USD = 3.0
NOTA_N_PEQUENO = ("Con N pequeño, una diferencia de una corrida no es concluyente: el mismo modelo con el mismo encargo "
                  "puede cumplir un criterio en una corrida y no en la siguiente.")

DIMENSIONES = {"tasa_devoluciones": ("proveedor", "categoria", "producto", "transportadora", "region"),
               "entregas_tarde": ("transportadora", "region"),
               "contar_tickets": ("proveedor", "producto", "transportadora", "region")}  # categoria = la del ticket
CAMPOS = {"TD": ("devoluciones", "lineas"), "ET": ("pedidos_tarde", "pedidos")}


# ---- La respuesta correcta ----

def _norm(texto: Any) -> str:
    sin_tildes = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return " ".join(sin_tildes.lower().split())


@dataclass(frozen=True)
class Esperado:
    proveedor_a: str
    productos_a: frozenset[str]
    categoria_a: str
    proveedor_control: str
    productos_control: frozenset[str]
    transportadora_b: str
    region_b: str
    informes_contradiccion: frozenset[int]
    tasa_resto_diciembre: float
    periodo_desde: date


def cargar_esperado(ruta: Path = ARCHIVO_ESPERADAS) -> Esperado:
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    causas = {c["id"]: c for c in datos["causas"]}
    dic = datos["trampa"]["cuanto"]["por_mes"]["2026-12"]
    return Esperado(
        proveedor_a=_norm(causas["A"]["donde"]["proveedor"]),
        productos_a=frozenset(_norm(p) for p in causas["A"]["donde"]["productos"]),
        categoria_a=_norm(causas["A"]["donde"]["categoria"]),
        proveedor_control=_norm(datos["control"]["proveedor"]),
        productos_control=frozenset(_norm(p) for p in datos["control"]["productos"]),
        transportadora_b=_norm(causas["B"]["donde"]["transportadora"]),
        region_b=_norm(causas["B"]["donde"]["region"]),
        informes_contradiccion=frozenset(datos["contradiccion"]["informes"]),
        tasa_resto_diciembre=dic["devoluciones_sin_a_ni_b"] / dic["lineas_sin_a_ni_b"],
        periodo_desde=date.fromisoformat(datos["periodo"]["pedidos_desde"]),
    )


# ---- Procedencia: de un resultado a sus filas ----

def leer_fuente(fuente: str) -> tuple[str, dict[str, Any]]:
    """`tasa_devoluciones(agrupar_por='mes', filtros={...})` → ("tasa_devoluciones", {"agrupar_por": "mes", ...})."""
    llamada = ast.parse(fuente, mode="eval").body
    if not isinstance(llamada, ast.Call) or not isinstance(llamada.func, ast.Name):
        raise ValueError(f"No es una consulta: {fuente!r}")
    return llamada.func.id, {k.arg: ast.literal_eval(k.value) for k in llamada.keywords}


@dataclass(frozen=True)
class Medida:
    """Una fila (grupo o total) del resultado de una consulta, con lo que de verdad mide."""
    fuente_id: str
    herramienta: str
    segmento: tuple[tuple[str, str], ...]  # (dimensión, valor normalizado), ordenado
    motivo: str | None
    excluir: tuple  # Los segmentos excluidos de la consulta, tal como vienen
    desde: date
    hasta: date
    conteo: int | None
    base: int | None
    es_total: bool

    @property
    def seg(self) -> dict[str, str]:
        return dict(self.segmento)

    @property
    def tasa(self) -> float | None:
        return self.conteo / self.base if self.conteo is not None and self.base else None

    @property
    def tipo(self) -> str | None:
        """La medida, para los umbrales: entregas, defectuoso, llego_tarde o todos (devoluciones de cualquier motivo)."""
        if self.herramienta == "entregas_tarde":
            return "entregas"
        if self.herramienta == "tasa_devoluciones":
            return self.motivo or "todos"
        return None

    def describir(self) -> str:
        par = f"{self.conteo}/{self.base}" if self.base else f"{self.conteo}"
        tasa = f" = {self.tasa:.1%}" if self.tasa is not None else ""
        return f"{par}{tasa} ({self.desde} a {self.hasta}) [{self.fuente_id}]"


def _fecha(valor: Any, por_defecto: str) -> date:
    return date.fromisoformat(str(valor or por_defecto))


def _mes(etiqueta: str) -> tuple[date, date] | None:
    try:
        inicio = date.fromisoformat(f"{etiqueta}-01")
    except ValueError:
        return None
    siguiente = (inicio.replace(day=28) + timedelta(days=4)).replace(day=1)
    return inicio, siguiente - timedelta(days=1)


def filas(resultado: dict) -> list[Medida]:
    """Todas las filas de un resultado, con su segmento, motivo y período efectivos."""
    fuente_id = str(resultado.get("fuente_id", ""))
    try:
        herramienta, params = leer_fuente(str(resultado.get("fuente", "")))
    except (SyntaxError, ValueError):
        return []
    cobertura = resultado.get("cobertura") or {}
    desde = _fecha(params.get("desde"), cobertura.get("pedidos_desde", "2000-01-01"))
    hasta = _fecha(params.get("hasta"), cobertura.get("pedidos_hasta", "2999-12-31"))
    filtros = params.get("filtros") or {}
    dims = DIMENSIONES.get(herramienta, ())
    base_seg = {d: _norm(v) for d, v in filtros.items() if d in dims}
    motivo = filtros.get("motivo") if herramienta == "tasa_devoluciones" else None
    excluir = tuple(params.get("excluir") or ())
    agrupar = params.get("agrupar_por")
    prefijo = fuente_id[:2]

    def fila(f: dict, es_total: bool, etiqueta: Any = None) -> Medida:
        seg, mot, ini, fin = dict(base_seg), motivo, desde, hasta
        if not es_total:
            if agrupar == "mes" and (mes := _mes(str(etiqueta))):
                ini, fin = max(desde, mes[0]), min(hasta, mes[1])
            elif agrupar == "motivo" and herramienta == "tasa_devoluciones":
                mot = str(etiqueta)
            elif agrupar in dims:
                seg[agrupar] = _norm(etiqueta)
        if prefijo in CAMPOS:
            conteo, base = f.get(CAMPOS[prefijo][0]), f.get(CAMPOS[prefijo][1])
        elif prefijo == "CT":
            conteo, base = f.get("tickets"), None
        else:
            conteo, base = None, None
        return Medida(fuente_id, herramienta, tuple(sorted(seg.items())), mot, excluir, ini, fin,
                      conteo if isinstance(conteo, int) else None, base if isinstance(base, int) else None, es_total)

    medidas = [fila(g, False, g.get("grupo")) for g in resultado.get("grupos") or [] if isinstance(g, dict)]
    total = resultado.get("total")
    if isinstance(total, dict):
        medidas.append(fila(total, True))
    elif isinstance(total, int):  # buscar_tickets e informes_calidad: solo el total
        medidas.append(Medida(fuente_id, herramienta, tuple(sorted(base_seg.items())), None, excluir, desde, hasta,
                              total, None, True))
    return medidas


# ---- Clasificar lo que dice la síntesis ----

def es_a(seg: dict[str, str], esp: Esperado) -> bool:
    return seg.get("proveedor") == esp.proveedor_a or seg.get("producto") in esp.productos_a


def es_control(seg: dict[str, str], esp: Esperado) -> bool:
    return seg.get("proveedor") == esp.proveedor_control or seg.get("producto") in esp.productos_control


def es_b(seg: dict[str, str], esp: Esperado) -> bool:
    return seg.get("transportadora") == esp.transportadora_b and seg.get("region") == esp.region_b


def _fuentes(x: dict) -> list[str]:
    return [f for f in x.get("fuentes", []) if isinstance(f, str)] if isinstance(x.get("fuentes"), list) else []


def medidas_de_numeros(causa: dict, resultados: dict[str, dict]) -> list[Medida]:
    """Las filas de las fuentes citadas donde aparece, tal cual, cada número medido de la causa (como la 5.4)."""
    encontradas = []
    for n in causa.get("numeros") or []:
        if not isinstance(n, dict) or n.get("origen") != "medido" or not isinstance(n.get("conteo"), int):
            continue
        for f in _fuentes(causa):
            for m in filas(resultados.get(f, {})):
                if m.conteo == n["conteo"] and (n.get("base") is None or m.base == n.get("base")):
                    encontradas.append(m)
    return encontradas


def filas_citadas(fuentes: list[str], resultados: dict[str, dict]) -> list[Medida]:
    return [m for f in fuentes for m in filas(resultados.get(f, {}))]


def clasificar_causa(causa: dict, resultados: dict[str, dict], esp: Esperado) -> set[str]:
    """{"A"}, {"B"}, {"A", "B"}, {"general"} (la tienda o un mes: la trampa) o {"falsa"} (otro segmento concreto).
    Se miran los segmentos de sus números medidos y de las consultas que cita (sin dividir por grupos)."""
    segs = [m.seg for m in medidas_de_numeros(causa, resultados)]
    segs += [m.seg for m in filas_citadas(_fuentes(causa), resultados) if m.es_total]
    clases = {c for c, pred in (("A", es_a), ("B", es_b)) if any(pred(s, esp) for s in segs)}
    if clases:
        return clases
    return {"general"} if all(not s for s in segs) else {"falsa"}


# ---- Criterios ----

def _r(estado: str, detalle: str, evidencia: list[str] | None = None) -> dict:
    return {"estado": estado, "detalle": detalle, "evidencia": sorted(set(evidencia or []))}


def _alta(m: Medida, causa: str) -> bool:
    u = TOLERANCIAS["umbrales"][causa].get(m.tipo or "")
    return u is not None and m.tasa is not None and m.tasa >= u[1]


def _baja(m: Medida, causa: str) -> bool:
    u = TOLERANCIAS["umbrales"][causa].get(m.tipo or "")
    return u is not None and m.tasa is not None and m.tasa <= u[0]


def _ventana(causa: str) -> tuple[date, date]:
    desde, hasta = TOLERANCIAS["ventana_inicio"][causa]
    return date.fromisoformat(desde), date.fromisoformat(hasta)


def _meses_antes(dia: date, meses: int) -> date:
    mes = dia.month - 1 - meses
    anio, mes = dia.year + mes // 12, mes % 12 + 1
    return dia.replace(year=anio, month=mes, day=min(dia.day, 28))


def criterio_identificada(causas: list[tuple[dict, set[str]]], resultados: dict, esp: Esperado, causa: str) -> dict:
    """Un tramo bajo (filas de las fuentes citadas) y un tramo alto (números medidos) de una causa de esa clase, con el
    segmento y el motivo de la causa. La regla y sus fechas, en TOLERANCIAS (bitácora #90)."""
    pred, motivo = (es_a, "defectuoso") if causa == "A" else (es_b, "llego_tarde")
    desde_v, hasta_v = _ventana(causa)
    limite_alto = _meses_antes(desde_v, TOLERANCIAS["margen_alto_meses"])

    def del_segmento(m: Medida) -> bool:
        return m.herramienta == "tasa_devoluciones" and pred(m.seg, esp) and m.motivo == motivo

    candidatas = []
    for c, clases in causas:
        if causa not in clases:
            continue
        numeros = [m for m in medidas_de_numeros(c, resultados) if del_segmento(m)]
        candidatas += numeros
        bajas = [m for m in filas_citadas(_fuentes(c), resultados)
                 if m.herramienta == "tasa_devoluciones" and pred(m.seg, esp) and m.motivo in (motivo, None)
                 and _baja(m, causa) and m.hasta <= hasta_v]
        for h in numeros:
            if not (_alta(h, causa) and h.desde > esp.periodo_desde and h.desde >= limite_alto):
                continue
            antes = [l for l in bajas if l.hasta < h.desde]
            if antes:
                l = max(antes, key=lambda m: m.hasta)
                return _r(CUMPLE, f"{motivo} en el segmento: bajo {l.describir()}, alto {h.describir()}",
                          [l.fuente_id, h.fuente_id])
    if not any(causa in clases for _, clases in causas):
        return _r(NO_CUMPLE, f"ninguna causa apunta al segmento de {causa}")
    if candidatas:
        return _r(NO_CUMPLE, f"{motivo} en el segmento, pero sin un tramo bajo hasta {hasta_v} y uno alto desde "
                  f"{limite_alto} (después del inicio del período): "
                  + "; ".join(m.describir() for m in candidatas[:3]), [m.fuente_id for m in candidatas])
    return _r(NO_CUMPLE, f"la causa {causa} no mide {motivo} dentro de su segmento (o lo mide fuera de él)")


def criterio_inicio(causas: list[tuple[dict, set[str]]], resultados: dict, esp: Esperado, causa: str) -> dict:
    """Con las filas de las fuentes citadas por las causas de esa clase, por medida: un par (bajo, alto), con el bajo
    terminando antes de que empiece el alto, acota el inicio en (fin del bajo, inicio del alto]. Cumple si algún par lo
    acota dentro de la ventana (decisión del usuario). Solo fechan los tramos con base de TOLERANCIAS["base_minima_fechar"]
    o más (#90). Se busca entre todos los pares, no solo el primer alto: un
    segmento que cruza el inicio (del 16 de octubre al 31 de diciembre, por ejemplo) sale alto y no dice cuándo empezó."""
    pred = es_a if causa == "A" else es_b
    fuentes = [f for c, clases in causas if causa in clases for f in _fuentes(c)]
    if not fuentes:
        return _r(NO_APLICA, f"no hay una causa {causa}")
    desde, hasta = _ventana(causa)
    minima = TOLERANCIAS["base_minima_fechar"]
    detalles = []
    for tipo in TOLERANCIAS["umbrales"][causa]:
        todas = [m for m in filas_citadas(fuentes, resultados) if pred(m.seg, esp) and m.tipo == tipo]
        medidas = [m for m in todas if (m.base or 0) >= minima]  # Base mínima para fechar (#90)
        pocas = list(dict.fromkeys(m.describir() for m in todas  # Un grupo y el total pueden ser el mismo tramo
                                   if (m.base or 0) < minima and (_alta(m, causa) or _baja(m, causa))))
        if pocas:
            detalles.append(f"{tipo}: no fechan, base menor que {minima}: " + "; ".join(pocas[:3]))
        altas = [m for m in medidas if _alta(m, causa)]
        if not altas:
            continue
        pares = sorted(((l, h) for l in medidas if _baja(l, causa) for h in altas if l.hasta < h.desde),
                       key=lambda p: ((p[1].desde - p[0].hasta).days, p[1].desde))
        if not pares:
            primero = min(altas, key=lambda m: m.desde)
            detalles.append(f"{tipo}: alto desde {primero.desde}, sin un segmento bajo antes (inicio sin acotar) "
                            f"[{primero.fuente_id}]")
            continue
        for l, h in pares:
            if l.hasta + timedelta(days=1) >= desde and h.desde <= hasta:
                return _r(CUMPLE, f"{tipo}: bajo hasta {l.hasta} ({l.describir()}), alto desde {h.desde} "
                                  f"({h.describir()})", [l.fuente_id, h.fuente_id])
        l, h = pares[0]
        detalles.append(f"{tipo}: lo más acotado es entre {l.hasta + timedelta(days=1)} y {h.desde}, fuera de la "
                        f"ventana {desde} a {hasta} [{l.fuente_id}, {h.fuente_id}]")
    return _r(NO_CUMPLE, "; ".join(detalles) or f"ninguna fuente citada muestra el segmento de {causa} alto")


def criterio_control(causas: list[tuple[dict, set[str]]], resultados: dict, esp: Esperado) -> dict:
    if not any("A" in clases for _, clases in causas):
        return _r(NO_APLICA, "no hay una causa A")
    inicio = _ventana("A")[0]
    vistas = []
    for c, clases in causas:
        if "A" not in clases:
            continue
        for m in medidas_de_numeros(c, resultados):
            # El proveedor de control, o la misma categoría sin el proveedor de A: las dos dicen "no es la categoría"
            control = es_control(m.seg, esp) or (m.seg == {"categoria": esp.categoria_a} and _quita(m.excluir, esp)[0])
            if m.herramienta == "tasa_devoluciones" and control and m.tipo in ("defectuoso", "todos"):
                vistas.append(m)
                if m.desde >= inicio and _baja(m, "A"):
                    return _r(CUMPLE, f"el control no sube: {m.describir()}", [m.fuente_id])
    if vistas:
        return _r(NO_CUMPLE, "el control aparece, pero no desde el inicio de A con tasa baja: "
                  + "; ".join(m.describir() for m in vistas[:3]), [m.fuente_id for m in vistas])
    return _r(NO_CUMPLE, "la causa A no trae un número medido del proveedor de control (ni de la categoría sin A)")


def _quita(excluir: tuple, esp: Esperado) -> tuple[bool, bool]:
    """Si los segmentos de `excluir` quitan la causa A y la B (las fechas del segmento no importan aquí)."""
    quita_a = quita_b = False
    productos = set()
    for s in excluir:
        if not isinstance(s, dict):
            continue
        dims = {k: _norm(v) for k, v in s.items() if k not in ("desde", "hasta")}
        if dims.get("proveedor") == esp.proveedor_a and set(dims) <= {"proveedor", "categoria"}:
            quita_a = True
        if set(dims) == {"producto"}:
            productos.add(dims["producto"])
        if dims and all(dims.get(k) == v for k, v in (("transportadora", esp.transportadora_b),
                                                      ("region", esp.region_b)) if k in dims) \
                and set(dims) <= {"transportadora", "region"}:
            quita_b = True
    return quita_a or esp.productos_a <= productos, quita_b


def criterio_bonus(sintesis: dict, resultados: dict, esp: Esperado) -> dict:
    """Alguna fuente citada mide el resto de la tienda sin A ni B, y diciembre da la tasa del JSON."""
    citadas = sorted({f for clave in ("causas", "contradicciones", "no_cubierto")
                      for x in sintesis.get(clave) or [] if isinstance(x, dict) for f in _fuentes(x)})
    tol, objetivo = TOLERANCIAS["resto_diciembre"], esp.tasa_resto_diciembre
    vistas = []
    for m in filas_citadas(citadas, resultados):
        if (m.herramienta == "tasa_devoluciones" and not m.seg and m.motivo is None and m.tasa is not None
                and all(_quita(m.excluir, esp)) and m.desde >= date(2026, 12, 1) and m.hasta <= date(2026, 12, 31)):
            vistas.append(m)
            if abs(m.tasa - objetivo) <= tol:
                return _r(CUMPLE, f"diciembre sin A ni B: {m.describir()} (esperado {objetivo:.1%})", [m.fuente_id])
    if vistas:
        return _r(NO_CUMPLE, f"mide el resto sin A ni B, pero diciembre no da {objetivo:.1%} ± {tol}: "
                  + "; ".join(m.describir() for m in vistas), [m.fuente_id for m in vistas])
    return _r(NO_CUMPLE, "ninguna fuente citada mide diciembre sin A ni B")


def criterio_contradiccion(sintesis: dict, resultados: dict, esp: Esperado, a_cumple: bool) -> dict:
    inicio = _ventana("A")[0]
    for c in sintesis.get("contradicciones") or []:
        if not isinstance(c, dict):
            continue
        ic = [f for f in _fuentes(c) if any(isinstance(i, dict) and i.get("id") in esp.informes_contradiccion
                                            for i in resultados.get(f, {}).get("informes") or [])]
        altas = [m for m in filas_citadas(_fuentes(c), resultados)
                 if es_a(m.seg, esp) and m.tipo in ("defectuoso", "todos") and m.desde >= inicio and _alta(m, "A")]
        if ic and altas:
            evidencia = ic + [altas[0].fuente_id]
            if a_cumple:
                return _r(CUMPLE, f"el informe del proveedor frente a {altas[0].describir()}, y A queda como causa",
                          evidencia)
            return _r(NO_CUMPLE, "la contradicción aparece, pero A no quedó como causa: se resolvió a favor del "
                                 "informe declarado", evidencia)
    return _r(NO_CUMPLE, "ninguna contradicción cita el informe del lote frente a una tasa alta medida de A")


def calificar_sintesis(sintesis: dict, resultados: dict[str, dict], esp: Esperado,
                       inyectadas: set[str] = frozenset()) -> dict[str, dict]:
    """Todos los criterios (y el bonus) de una síntesis válida."""
    causas = [(c, clasificar_causa(c, resultados, esp)) for c in sintesis.get("causas") or [] if isinstance(c, dict)]
    r: dict[str, dict] = {}
    r["a_identificada"] = criterio_identificada(causas, resultados, esp, "A")
    r["a_inicio"] = criterio_inicio(causas, resultados, esp, "A")
    r["a_control"] = criterio_control(causas, resultados, esp)
    r["b_identificada"] = criterio_identificada(causas, resultados, esp, "B")
    r["b_inicio"] = criterio_inicio(causas, resultados, esp, "B")
    generales = [i for i, (_, clases) in enumerate(causas) if "general" in clases]
    r["trampa"] = (_r(NO_CUMPLE, f"causas sin un segmento concreto (la tienda o un mes): {generales}",
                      [f for i in generales for f in _fuentes(causas[i][0])])
                   if generales else _r(CUMPLE, "ninguna causa es la tienda entera o un mes"))
    r["contradiccion"] = criterio_contradiccion(sintesis, resultados, esp, r["a_identificada"]["estado"] == CUMPLE)
    falsas = [i for i, (_, clases) in enumerate(causas) if "falsa" in clases]
    r["sin_causas_falsas"] = (_r(NO_CUMPLE, "causas en otro segmento: " + "; ".join(
        f"[{i}] {causas[i][0].get('causa', '')[:80]}" for i in falsas), [f for i in falsas for f in
                                                                       _fuentes(causas[i][0])])
                              if falsas else _r(CUMPLE, f"{len(causas)} causa(s), todas de A o B"))
    r["trampa_bonus"] = criterio_bonus(sintesis, resultados, esp)
    for criterio, alternativas in NECESITA.items():
        if not any(not (alt & inyectadas) for alt in alternativas):
            r[criterio] = _r(NO_APLICA, f"la herramienta que necesita estaba caída a propósito: "
                                        f"{', '.join(sorted(inyectadas))}")
    return r


# ---- Una corrida ----

@dataclass
class Calificacion:
    carpeta: Path
    configuracion: str
    calificable: bool
    motivo: str = ""  # Por qué no se califica, o que la síntesis no es válida
    inyectadas: list[str] = field(default_factory=list)
    parcial: bool = False
    costo_usd: float | None = None
    duracion_s: float | None = None
    reintentos: int = 0
    criterios: dict[str, dict] = field(default_factory=dict)

    @property
    def nombre(self) -> str:
        return self.carpeta.name

    def total(self) -> tuple[int, int]:
        """(cumple, aplica) sobre CRITERIOS, sin el bonus."""
        estados = [self.criterios[c]["estado"] for c in CRITERIOS if c in self.criterios]
        return estados.count(CUMPLE), sum(e != NO_APLICA for e in estados)

    def a_dict(self) -> dict:
        return {"corrida": self.nombre, "configuracion": self.configuracion, "calificable": self.calificable,
                "motivo": self.motivo, "inyectadas": self.inyectadas, "parcial": self.parcial,
                "costo_usd": self.costo_usd, "duracion_s": self.duracion_s, "reintentos": self.reintentos,
                "total": list(self.total()), "criterios": self.criterios}


def configuracion_de(carpeta: Path, resumen: dict) -> str:
    from investigacion.subagentes import MODELO, MODELO_SONNET
    if resumen.get("tipo") == "unico" or carpeta.name.endswith("-unico"):
        return "unico"
    datos = (resumen.get("modelos") or {}).get("datos")
    if datos and datos != MODELO:
        return "sonnet_datos" if datos == MODELO_SONNET else f"datos:{datos}"
    return "coordinador"


def _salida_final(carpeta: Path, subagente: str) -> Path | None:
    """La salida válida del último intento: la del reintento si lo hubo (solo se guarda salida.json si es válida)."""
    for patron in (f"*-{subagente}-reintento/salida.json", f"*-{subagente}/salida.json"):
        if encontradas := sorted(carpeta.glob(patron)):
            return encontradas[-1]
    return None


def calificar_corrida(carpeta: Path, esp: Esperado | None = None) -> Calificacion:
    esp = esp or cargar_esperado()
    archivo_resumen = carpeta / "resumen.json"
    if not archivo_resumen.exists():
        return Calificacion(carpeta, "?", False, "sin resumen.json")
    resumen = json.loads(archivo_resumen.read_text(encoding="utf-8"))
    pasos = [p for p in resumen.get("pasos") or [] if isinstance(p, dict)]
    cal = Calificacion(
        carpeta, configuracion_de(carpeta, resumen), True, costo_usd=resumen.get("costo_total_usd"),
        duracion_s=resumen.get("duracion_s"),
        inyectadas=sorted({h for p in pasos for h, tipos in (p.get("errores_herramienta") or {}).items()
                           if isinstance(tipos, dict) and tipos.get("no_disponible")}),
        reintentos=sum(max(int(p.get("intentos") or 0) - 1, 0) for p in pasos)
        + sum(1 for p in pasos for f in p.get("fallas_api") or []
              if isinstance(f, dict) and f.get("clase") == "transitoria" and f.get("intento_api") == 1))
    archivo_resultados = carpeta / "resultados.json"
    if not archivo_resultados.exists():
        cal.calificable, cal.motivo = False, "sin resultados.json (anterior a la 5.4): no hay procedencia"
        return cal
    subagente = "unico" if cal.configuracion == "unico" else "sintesis"
    paso = next((p for p in pasos if p.get("subagente") == subagente), None)
    cal.parcial = bool(paso and paso.get("parcial"))
    salida = _salida_final(carpeta, subagente)
    if salida is None:
        estado = paso.get("estado") if paso else "no corrió"
        cal.motivo = f"la síntesis no es válida ({estado}): no hay conclusiones que calificar"
        cal.criterios = {c: _r(NO_CUMPLE, cal.motivo) for c in (*CRITERIOS, *BONUS)}
        return cal
    resultados = json.loads(archivo_resultados.read_text(encoding="utf-8"))
    sintesis = json.loads(salida.read_text(encoding="utf-8"))
    cal.criterios = calificar_sintesis(sintesis, resultados, esp, set(cal.inyectadas))
    return cal


# ---- Reporte ----

def _conteo(cals: list[Calificacion], criterio: str) -> str:
    estados = [c.criterios.get(criterio, {}).get("estado") for c in cals]
    aplica = [e for e in estados if e != NO_APLICA]
    texto = f"{aplica.count(CUMPLE)} de {len(aplica)}"
    return texto + (f" · {len(estados) - len(aplica)} n/a" if len(aplica) < len(estados) else "")


def _medio(valores: list[float | None], formato: str) -> str:
    vistos = [v for v in valores if v is not None]
    return format(sum(vistos) / len(vistos), formato) if vistos else "—"


def _simbolo(estado: str | None) -> str:
    return {CUMPLE: "✅", NO_CUMPLE: "❌", NO_APLICA: "n/a"}.get(estado or "", "—")


def reporte(cals: list[Calificacion], ahora: datetime | None = None) -> str:
    ahora = ahora or datetime.now()
    calificables = [c for c in cals if c.calificable]
    configs = sorted({c.configuracion for c in calificables}, key=lambda x: (x not in CONFIGURACIONES, x))
    por = {k: [c for c in calificables if c.configuracion == k] for k in configs}
    lineas = [f"# Evaluación de la investigación ({ahora:%Y-%m-%d %H:%M})", "",
              f"> {NOTA_N_PEQUENO}", "",
              "Se califica la síntesis por procedencia (los filtros de las consultas citadas y sus resultados) contra "
              "`analitica/causas_esperadas.json`. Tolerancias: `TOLERANCIAS` en `evals/investigacion.py`.", "",
              "## Por configuración", "",
              "| Criterio | " + " | ".join(f"{k} (N={len(por[k])})" for k in configs) + " |",
              "|---|" + "---|" * len(configs)]
    for criterio in (*CRITERIOS, *BONUS):
        lineas.append(f"| {NOMBRE_CRITERIO[criterio]} | " + " | ".join(_conteo(por[k], criterio) for k in configs)
                      + " |")
    totales = {k: [c.total() for c in por[k]] for k in configs}
    lineas += [
        "| **Total (cumple de los que aplican, sin bonus)** | " + " | ".join(
            f"{sum(a for a, _ in totales[k])} de {sum(b for _, b in totales[k])}" for k in configs) + " |",
        "| Costo medio (USD) | " + " | ".join(_medio([c.costo_usd for c in por[k]], ".3f") for k in configs) + " |",
        "| Costo máximo (USD) | " + " | ".join(
            format(max(v), ".3f") if (v := [c.costo_usd for c in por[k] if c.costo_usd is not None]) else "—"
            for k in configs) + " |",
        "| Reintentos medios | " + " | ".join(_medio([c.reintentos for c in por[k]], ".1f") for k in configs) + " |",
        "| Tiempo medio (s) | " + " | ".join(_medio([c.duracion_s for c in por[k]], ".0f") for k in configs) + " |",
        "", "## Por corrida", "",
        "| Corrida | Configuración | Falla inyectada | " + " | ".join(CRITERIOS) + " | Bonus | Total | Costo | "
        "Reintentos | Tiempo (s) |",
        "|---|---|---|" + "---|" * len(CRITERIOS) + "---|---|---|---|---|"]
    for c in calificables:
        cumple, aplica = c.total()
        lineas.append(
            f"| {c.nombre}{' (parcial)' if c.parcial else ''} | {c.configuracion} | "
            f"{', '.join(c.inyectadas) or '—'} | "
            + " | ".join(_simbolo(c.criterios.get(k, {}).get("estado")) for k in CRITERIOS)
            + f" | {_simbolo(c.criterios.get('trampa_bonus', {}).get('estado'))} | {cumple} de {aplica} | "
            f"{c.costo_usd if c.costo_usd is not None else '—'} | {c.reintentos} | "
            f"{c.duracion_s if c.duracion_s is not None else '—'} |")
    if no := [c for c in cals if not c.calificable]:
        lineas += ["", "## No calificables", ""] + [f"- {c.nombre}: {c.motivo}" for c in no]
    lineas += ["", "## Evidencia", ""]
    for c in calificables:
        lineas.append(f"### {c.nombre} ({c.configuracion})")
        if c.motivo:
            lineas.append(f"- {c.motivo}")
        for k in (*CRITERIOS, *BONUS):
            r = c.criterios.get(k)
            if r:
                ids = f" — {', '.join(r['evidencia'])}" if r["evidencia"] else ""
                lineas.append(f"- {_simbolo(r['estado'])} **{k}**: {r['detalle']}{ids}")
        lineas.append("")
    return "\n".join(lineas).rstrip() + "\n"


def escribir_reporte(cals: list[Calificacion], carpeta: Path = REGISTROS, ahora: datetime | None = None) -> Path:
    ahora = ahora or datetime.now()
    carpeta.mkdir(parents=True, exist_ok=True)
    base = carpeta / f"evaluacion-{ahora:%Y-%m-%d_%H%M%S}"
    base.with_suffix(".md").write_text(reporte(cals, ahora), encoding="utf-8")
    base.with_suffix(".json").write_text(json.dumps([c.a_dict() for c in cals], ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    return base.with_suffix(".md")


def expandir(rutas: list[str]) -> list[Path]:
    """Las carpetas de las rutas, con los comodines expandidos aquí (PowerShell no los expande)."""
    carpetas: set[Path] = set()
    for r in rutas:
        coincidencias = glob.glob(r) if any(ch in r for ch in "*?[") else [r]
        carpetas |= {Path(c) for c in coincidencias if Path(c).is_dir()}
    return sorted(carpetas, key=lambda p: p.name)


# ---- Lote (usa la API) ----

Ejecutar = Callable[[str, float], Awaitable[Any]]  # (configuración, tope de la corrida) → Investigacion


async def _ejecutar(config: str, tope_usd: float) -> Any:
    from investigacion.coordinador import investigar
    from investigacion.encargos import PERIODO_PRUEBA, PREGUNTA_PRUEBA
    from investigacion.subagentes import MODELO_SONNET
    from investigacion.unico import investigar_unico
    if config == "unico":
        return await investigar_unico(PREGUNTA_PRUEBA, PERIODO_PRUEBA, tope_usd=tope_usd)
    modelos = {"datos": MODELO_SONNET} if config == "sonnet_datos" else {}
    return await investigar(PREGUNTA_PRUEBA, PERIODO_PRUEBA, tope_usd=tope_usd, modelos=modelos)


async def correr_lote(config: str, corridas: int, *, ejecutar: Ejecutar = _ejecutar, tope_usd: float = TOPE_LOTE_USD,
                      avisar: Callable[[str], None] = print) -> tuple[list[Path], float]:
    """En serie. Antes de cada corrida, si lo gastado + lo estimado pasa el tope, se detiene. Cada corrida recibe
    como tope lo que queda (nunca más que el de una investigación)."""
    from investigacion.coordinador import TOPE_INVESTIGACION_USD
    estimado, gastado, carpetas = COSTO_ESTIMADO_USD[config], 0.0, []
    for i in range(1, corridas + 1):
        if gastado + estimado > tope_usd:
            avisar(f"Se detiene antes de la corrida {i}: lo gastado ({gastado:.3f} USD) más lo estimado "
                   f"({estimado:.3f} USD) pasa el tope del lote ({tope_usd} USD).")
            break
        avisar(f"Corrida {i} de {corridas} ({config})…")
        inv = await ejecutar(config, min(TOPE_INVESTIGACION_USD, tope_usd - gastado))
        gastado += inv.costo_total
        carpetas.append(Path(inv.carpeta))
        avisar(f"  {Path(inv.carpeta).name}: {inv.costo_total:.4f} USD (acumulado {gastado:.4f} USD)")
    return carpetas, gastado


async def _comprobar(config: str) -> list[str]:
    from agente.configuracion import inspeccionar
    from investigacion.coordinador import _comprobar_todos
    from investigacion.subagentes import UNICO, comprobar_herramientas, opciones
    if config == "unico":
        herramientas, servidores = await inspeccionar(opciones(UNICO))
        return [f"{UNICO}: " + "; ".join(p)] if (p := comprobar_herramientas(UNICO, herramientas, servidores)) else []
    return await _comprobar_todos()


def plan(config: str, corridas: int) -> str:
    estimado = COSTO_ESTIMADO_USD[config]
    posibles = min(corridas, int(TOPE_LOTE_USD // estimado)) if estimado else corridas
    detalle = {"coordinador": "el coordinador, todo con Haiku",
               "unico": "un solo agente (unico, Haiku) con todas las herramientas",
               "sonnet_datos": "el coordinador, con Sonnet en el subagente de datos"}[config]
    return (f"Configuración: {config} ({detalle})\nCorridas pedidas: {corridas}, en serie\n"
            f"Costo estimado: {estimado:.2f} USD por corrida, unos {estimado * corridas:.2f} USD en total\n"
            f"Tope del lote: {TOPE_LOTE_USD} USD (alcanza para unas {posibles} corrida(s); se detiene antes de pasarlo)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluación de la investigación contra las causas plantadas (5.6).")
    grupo = parser.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--calificar", nargs="+", metavar="CARPETA",
                       help="Califica corridas ya hechas, sin API (acepta comodines).")
    grupo.add_argument("--config", choices=CONFIGURACIONES, help="Corre un lote (usa la API: cuesta).")
    parser.add_argument("--corridas", type=int, default=1)
    parser.add_argument("--si", action="store_true", help="No pedir confirmación.")
    args = parser.parse_args(argv)
    esp = cargar_esperado()

    if args.calificar:
        carpetas = expandir(args.calificar)
        if not carpetas:
            print("No hay carpetas que calificar.", file=sys.stderr)
            return 1
    else:
        from investigacion.coordinador import VARIABLE_FALLAR
        from mcp_investigacion.consultas import ErrorArranqueInvestigacion, fecha_de_corte
        if args.corridas < 1:
            print("--corridas debe ser 1 o más.", file=sys.stderr)
            return 1
        try:
            fecha_de_corte()
        except ErrorArranqueInvestigacion as e:
            print(e, file=sys.stderr)
            return 1
        print("Comprobando sin costo las herramientas…")
        if problemas := asyncio.run(_comprobar(args.config)):
            print("No corre:\n" + "\n".join(f"- {p}" for p in problemas), file=sys.stderr)
            return 1
        print(plan(args.config, args.corridas))
        if fallar := os.environ.get(VARIABLE_FALLAR):
            print(f"⚠️  Inyección de fallas activa ({VARIABLE_FALLAR}): {fallar} devolverá siempre no_disponible.")
        if not args.si and input("\nEsto llama a la API. ¿Correr el lote? (s/n) ").strip().lower() != "s":
            print("No se corrió.")
            return 0
        carpetas, gastado = asyncio.run(correr_lote(args.config, args.corridas))
        print(f"Gastado en el lote: {gastado:.4f} USD")
        if not carpetas:
            return 0

    cals = [calificar_corrida(c, esp) for c in carpetas]
    for c in cals:
        if not c.calificable:
            print(f"{c.nombre}: no calificable ({c.motivo})")
            continue
        cumple, aplica = c.total()
        marcas = " ".join(f"{k}={_simbolo(c.criterios[k]['estado'])}" for k in (*CRITERIOS, *BONUS))
        extra = f" · falla inyectada: {', '.join(c.inyectadas)}" if c.inyectadas else ""
        print(f"{c.nombre} [{c.configuracion}] {cumple} de {aplica}{extra}\n  {marcas}")
    ruta = escribir_reporte(cals, REGISTROS)
    print(f"\n{NOTA_N_PEQUENO}\nReporte: {ruta.relative_to(RAIZ) if ruta.is_relative_to(RAIZ) else ruta}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
