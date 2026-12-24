"""Consultas de solo lectura sobre analitica.db para los agentes de investigación (etapa 5.1, bitácora #70).

Cinco herramientas con parámetros (contar_tickets desde la #75), sin SQL libre: quien llama elige agrupaciones, filtros y fechas de listas cerradas,
y el SQL lo arma este módulo con columnas fijas y valores con `?`. La base se abre con `mode=ro` + `query_only`.

Cada resultado lleva `fuente`: la herramienta y sus parámetros normalizados, para citarlo después (5.4), y `cobertura`:
el periodo de los pedidos y la fecha de corte (tabla metadatos, bitácora #71). Las tasas van siempre con sus conteos;
`excluir` quita segmentos (combinaciones de dimensiones y fechas) para medir la tasa sin lo que ya se explicó.
Los errores tienen el mismo formato que los de andina (2.3, bitácora #31): se reusan sus clases.
No depende de MCP: servidor.py solo lo publica.
"""

import hashlib
import json
import logging
import re
import sqlite3
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any

import config
from asistente.herramientas import ErrorHerramienta, ErrorInterno, ErrorTransitorio
from base_datos import ErrorBaseDatos, conectar, diferencias_de_esquema

log = logging.getLogger("andina-investigacion")

ESQUEMA = Path(__file__).resolve().parent.parent / "base_datos" / "esquema_analitica.sql"
MOTIVOS = ("defectuoso", "llego_danado", "no_es_lo_pedido", "llego_tarde", "ya_no_lo_quiere", "otro")
CATEGORIAS_TICKET = ("producto_defectuoso", "envio_retrasado", "devolucion", "pago", "facturacion",
                     "consulta_general")
LIMITE_POR_DEFECTO = 20
LIMITE_MAXIMO = 50
MAX_EXCLUSIONES = 10
_FECHA = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ErrorArranqueInvestigacion(RuntimeError):
    """analitica.db no existe o no tiene el esquema de esquema_analitica.sql."""


# ---- Inyección de fallas (5.5, bitácora #86): solo con la variable, para probar la cobertura en una corrida real ----

VARIABLE_FALLAR = "ANDINA_FALLAR_HERRAMIENTA"


class ErrorNoDisponible(ErrorHerramienta):
    """La herramienta no responde. No es un error de quien llama: no hay que cambiar la consulta, y reintentar no sirve."""

    tipo = "no_disponible"
    reintentable = False


def herramienta_a_fallar(entorno: dict[str, str] | None = None) -> str | None:
    """El nombre de la herramienta que debe fallar siempre, o None. Un nombre que no existe detiene el arranque."""
    import os
    nombre = (os.environ if entorno is None else entorno).get(VARIABLE_FALLAR, "").strip()
    if not nombre:
        return None
    if nombre not in NOMBRES:
        raise ErrorArranqueInvestigacion(f"{VARIABLE_FALLAR}={nombre!r} no es una herramienta de este servidor. "
                                         f"Las válidas son: {', '.join(NOMBRES)}.")
    return nombre


def comprobar_base(ruta: Path | None = None) -> None:
    """Fallar rápido (#57): la base existe y tiene todas las tablas y columnas de esquema_analitica.sql. Solo lee."""
    ruta = ruta or config.RUTA_ANALITICA
    if not ruta.exists():
        raise ErrorArranqueInvestigacion(f"No existe la base {ruta.name}: corre python scripts/generar_analitica.py")
    try:
        faltan = diferencias_de_esquema(ruta, ESQUEMA)
    except (sqlite3.Error, ErrorBaseDatos) as e:
        raise ErrorArranqueInvestigacion(
            f"La base {ruta.name} no se pudo leer ({e}): corre python scripts/generar_analitica.py") from e
    if faltan:
        raise ErrorArranqueInvestigacion(
            f"La base {ruta.name} tiene un esquema viejo (le falta: {', '.join(faltan)}): "
            "corre python scripts/generar_analitica.py")


def conectar_lectura(ruta: Path):
    """Conexión de solo lectura: SQLite rechaza cualquier escritura."""
    return conectar(ruta, solo_lectura=True)


def fecha_de_corte(ruta: Path | None = None) -> str:
    """La fecha de corte de los datos (tabla metadatos, #71), AAAA-MM-DD: la "fecha del análisis" de los encargos
    (#77). La dice la base, no el código. Comprueba antes la base (fallar rápido)."""
    ruta = ruta or config.RUTA_ANALITICA
    comprobar_base(ruta)
    with conectar_lectura(ruta) as con:
        return con.execute("SELECT valor FROM metadatos WHERE clave = 'corte'").fetchone()[0]


# ---- Dimensiones: columnas fijas, nunca texto de quien llama ----

# Dimensión -> expresión SQL (alias: p pedidos, pr productos, pv proveedores, d devoluciones).
_COLUMNA = {
    "mes": "substr(p.fecha, 1, 7)",
    "proveedor": "pv.nombre",
    "categoria": "pr.categoria",
    "producto": "pr.nombre",
    "transportadora": "p.transportadora",
    "region": "p.region",
}
# Para validar los valores de un filtro: dimensión -> consulta de los valores que existen.
_VALORES = {
    "proveedor": "SELECT nombre FROM proveedores",
    "categoria": "SELECT DISTINCT categoria FROM productos",
    "producto": "SELECT nombre FROM productos",
    "transportadora": "SELECT DISTINCT transportadora FROM pedidos",
    "region": "SELECT DISTINCT region FROM pedidos",
}

AGRUPAR_DEVOLUCIONES = ("mes", "proveedor", "categoria", "producto", "transportadora", "region", "motivo")
FILTROS_DEVOLUCIONES = ("proveedor", "categoria", "producto", "transportadora", "region", "motivo")
AGRUPAR_ENTREGAS = ("mes", "transportadora", "region")
FILTROS_ENTREGAS = ("transportadora", "region")
# Excluir quita filas (líneas o pedidos): el motivo no es de la línea, así que no se excluye (bitácora #71).
EXCLUIR_DEVOLUCIONES = tuple(f for f in FILTROS_DEVOLUCIONES if f != "motivo")
EXCLUIR_ENTREGAS = FILTROS_ENTREGAS

# contar_tickets (#75): dimensiones del ticket. "categoria" es la del TICKET (no la del producto); producto y proveedor
# salen de tickets.producto_id, y región y transportadora, del pedido del ticket.
_COLUMNA_TICKETS = {
    "mes": "substr(t.fecha, 1, 7)",
    "categoria": "t.categoria",
    "producto": "pr.nombre",
    "proveedor": "pv.nombre",
    "region": "p.region",
    "transportadora": "p.transportadora",
}
SIN_PRODUCTO, SIN_PEDIDO = "(sin producto)", "(sin pedido)"
_SIN_VALOR_TICKETS = {"producto": SIN_PRODUCTO, "proveedor": SIN_PRODUCTO, "region": SIN_PEDIDO,
                      "transportadora": SIN_PEDIDO}
AGRUPAR_TICKETS = tuple(_COLUMNA_TICKETS)
FILTROS_TICKETS = tuple(d for d in _COLUMNA_TICKETS if d != "mes")


def _normalizar(texto: str) -> str:
    """Para comparar nombres: sin mayúsculas, tildes ni espacios de más."""
    sin_tildes = "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")
    return " ".join(sin_tildes.casefold().split())


def _tasa(parte: int, total: int) -> float:
    return round(parte / total, 4) if total else 0.0


# ---- Definiciones (lo que ve el modelo) ----

_FECHAS = {
    "desde": {"type": "string", "description": "Primer día incluido, en formato AAAA-MM-DD. Opcional."},
    "hasta": {"type": "string", "description": "Último día incluido, en formato AAAA-MM-DD. Opcional."},
}


def _excluir_schema(claves: tuple[str, ...], unidad: str) -> dict:
    return {
        "type": "array",
        "description": (
            f"Opcional. Segmentos que se quitan del cálculo (numerador y denominador), por ejemplo para medir la tasa "
            f"sin un grupo que ya se explicó. Cada segmento es un objeto: {unidad} se quita si cumple TODAS sus "
            "condiciones (dimensiones con valor exacto y, si se indican, `desde`/`hasta` sobre la fecha del pedido); "
            "con varios segmentos, se quita lo que cumpla cualquiera. Así, un segmento con dos dimensiones quita solo "
            "su combinación, no cada una por separado. Valores como en `filtros`."
        ),
        "items": {
            "type": "object",
            "properties": {**{c: {"type": "string"} for c in claves}, **_FECHAS},
            "additionalProperties": False,
        },
        "maxItems": MAX_EXCLUSIONES,
    }


def _filtros_schema(claves: tuple[str, ...]) -> dict:
    return {
        "type": "object",
        "description": "Opcional. Restringe a las filas que cumplen todos los filtros (valor exacto; no distingue "
                       "mayúsculas ni tildes). Un valor que no existe devuelve un error con los valores válidos.",
        "properties": {c: {"type": "string"} for c in claves},
        "additionalProperties": False,
    }


DEFINICIONES: list[dict[str, Any]] = [
    {
        "name": "tasa_devoluciones",
        "description": (
            "Calcula la tasa de devolución de los pedidos históricos, agrupada por una dimensión. Sirve para comparar "
            "grupos (meses, proveedores, productos, transportadoras, regiones) y ver dónde y desde cuándo cambia. "
            "La unidad es la línea de pedido (un producto dentro de un pedido): tasa = devoluciones / líneas. "
            "Las fechas filtran por la fecha del pedido. El motivo (como filtro o como agrupación) solo separa las "
            "devoluciones: las líneas siguen siendo todas las del grupo, así que la tasa por motivo es la parte de "
            "las líneas que se devolvió por ese motivo. Devuelve, por grupo y en total, líneas, devoluciones y tasa "
            "(siempre los conteos junto a la tasa), `fuente_id` para citar el resultado (con `fuente`, la consulta completa) y `cobertura` (periodo de los "
            "pedidos y fecha de corte de los datos)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "agrupar_por": {"type": "string", "enum": list(AGRUPAR_DEVOLUCIONES),
                                "description": "Dimensión de los grupos."},
                "filtros": _filtros_schema(FILTROS_DEVOLUCIONES),
                "excluir": _excluir_schema(EXCLUIR_DEVOLUCIONES, "una línea"),
                **_FECHAS,
            },
            "required": ["agrupar_por"],
            "additionalProperties": False,
        },
    },
    {
        "name": "entregas_tarde",
        "description": (
            "Mide cuántos pedidos llegaron después de la fecha de entrega estimada, agrupados por mes, transportadora "
            "o región. Sirve para ver si un retraso es de una transportadora, de una región o de ambas a la vez. La "
            "unidad es el pedido; las fechas filtran por la fecha del pedido. Devuelve, por grupo y en total, pedidos, "
            "pedidos_tarde, tasa_tarde y dias_retraso_promedio (solo de los que llegaron tarde), `fuente_id`, `fuente` y "
            "`cobertura`."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "agrupar_por": {"type": "string", "enum": list(AGRUPAR_ENTREGAS),
                                "description": "Dimensión de los grupos."},
                "filtros": _filtros_schema(FILTROS_ENTREGAS),
                "excluir": _excluir_schema(EXCLUIR_ENTREGAS, "un pedido"),
                **_FECHAS,
            },
            "required": ["agrupar_por"],
            "additionalProperties": False,
        },
    },
    {
        "name": "buscar_tickets",
        "description": (
            "Busca tickets de clientes (lo que escribieron al soporte) por texto, categoría y fechas. Sirve para leer "
            "qué dicen los clientes y confirmar o descartar con sus palabras lo que muestran las tasas. El texto se "
            "busca contenido en el ticket, sin distinguir mayúsculas ni tildes; las fechas filtran por la fecha del "
            "ticket. Devuelve `total` (todos los que cumplen), `devueltos` (como máximo `limite`) y los tickets con "
            "id, fecha, categoría, pedido, región y transportadora del pedido, y texto, ordenados por fecha; y "
            "`fuente_id`, `fuente` y `cobertura`. Si `total` es mayor que `devueltos`, solo se está viendo una parte."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "texto": {"type": "string", "description": "Texto que debe aparecer en el ticket. Opcional."},
                "categoria": {"type": "string", "enum": list(CATEGORIAS_TICKET),
                              "description": "Categoría del ticket. Opcional."},
                **_FECHAS,
                "limite": {"type": "integer", "minimum": 1, "maximum": LIMITE_MAXIMO,
                           "description": f"Máximo de tickets a devolver (por defecto {LIMITE_POR_DEFECTO})."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "contar_tickets",
        "description": (
            "Cuenta tickets de clientes agrupados por mes, categoría del ticket, producto, proveedor, región o "
            "transportadora, con todos los tickets (no una muestra). Sirve para ver de qué producto, proveedor, región "
            "o transportadora se quejan los clientes y cuándo; para leer lo que dicen, usa buscar_tickets. Las fechas "
            "filtran por la fecha del ticket. Producto y proveedor son los del producto del que trata el ticket (el de "
            "una devolución); un ticket del pedido entero (un aviso de retraso, un pago) va en el grupo '(sin "
            "producto)', y uno sin pedido, en '(sin pedido)'. Filtrar por producto o proveedor deja fuera los tickets "
            "sin producto. Un conteo de tickets no es una tasa: no dice cuántos pedidos hubo. Devuelve los grupos con "
            "su conteo de tickets y el total, `fuente_id` para citar el resultado (con `fuente`, la consulta completa) "
            "y `cobertura`."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "agrupar_por": {"type": "string", "enum": list(AGRUPAR_TICKETS), "description": "Dimensión de los grupos."},
                "filtros": {
                    "type": "object",
                    "description": "Opcional. Restringe a los tickets que cumplen todos los filtros (valor exacto; no "
                                   "distingue mayúsculas ni tildes). `categoria` es la del ticket. Un valor que no "
                                   "existe devuelve un error con los valores válidos.",
                    "properties": {c: {"type": "string"} for c in FILTROS_TICKETS},
                    "additionalProperties": False,
                },
                **_FECHAS,
            },
            "required": ["agrupar_por"],
            "additionalProperties": False,
        },
    },
    {
        "name": "informes_calidad",
        "description": (
            "Lista los informes de control de calidad que enviaron los proveedores, por proveedor y lote. Son lo que "
            "el proveedor declara sobre su lote, no lo que pasó con los clientes: sirven para contrastarlos con las "
            "devoluciones. Devuelve `total` y los informes con id, fecha, proveedor, producto, lote, resultado "
            "(aprobado o rechazado) y texto; `fuente_id`, `fuente` y `cobertura`. Sin parámetros, devuelve todos."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "proveedor": {"type": "string", "description": "Nombre del proveedor. Opcional."},
                "lote": {"type": "string", "description": "Código del lote. Opcional."},
            },
            "additionalProperties": False,
        },
    },
]
NOMBRES = tuple(d["name"] for d in DEFINICIONES)


# ---- Validación (antes de tocar la base) ----

def _validar_entrada(definicion: dict, entrada: dict) -> None:
    propiedades = definicion["input_schema"]["properties"]
    desconocidos = sorted(set(entrada) - set(propiedades))
    if desconocidos:
        raise ErrorHerramienta(f"Parámetros desconocidos: {', '.join(desconocidos)}. Los válidos son: "
                               f"{', '.join(propiedades)}.")
    for requerido in definicion["input_schema"].get("required", []):
        if entrada.get(requerido) is None:
            raise ErrorHerramienta(f"Falta el parámetro '{requerido}'.")
    for nombre, valor in entrada.items():
        if valor is None:
            continue
        tipo = propiedades[nombre]["type"]
        if tipo == "string" and not isinstance(valor, str):
            raise ErrorHerramienta(f"'{nombre}' debe ser texto.")
        if tipo == "integer" and (not isinstance(valor, int) or isinstance(valor, bool)):
            raise ErrorHerramienta(f"'{nombre}' debe ser un número entero.")
        if tipo == "array" and not (isinstance(valor, list) and all(isinstance(x, dict) for x in valor)):
            raise ErrorHerramienta(f"'{nombre}' debe ser una lista de objetos, por ejemplo [{{\"region\": \"...\"}}].")
        if tipo == "object" and not isinstance(valor, dict):
            raise ErrorHerramienta(f"'{nombre}' debe ser un objeto, por ejemplo {{\"region\": \"...\"}}.")
        if "enum" in propiedades[nombre] and valor not in propiedades[nombre]["enum"]:
            raise ErrorHerramienta(f"'{nombre}' no puede ser '{valor}'. Los valores válidos son: "
                                   f"{', '.join(propiedades[nombre]['enum'])}.")


def _fechas(desde: str | None, hasta: str | None) -> tuple[str | None, str | None]:
    for nombre, valor in (("desde", desde), ("hasta", hasta)):
        if valor is None:
            continue
        try:
            if not _FECHA.match(valor):
                raise ValueError
            date.fromisoformat(valor)
        except ValueError:
            raise ErrorHerramienta(f"'{nombre}' debe ser una fecha AAAA-MM-DD, por ejemplo 2026-11-01; "
                                   f"llegó '{valor}'.") from None
    if desde and hasta and desde > hasta:
        raise ErrorHerramienta(f"'desde' ({desde}) es posterior a 'hasta' ({hasta}).")
    return desde, hasta


def _valor_canonico(con: sqlite3.Connection, dimension: str, valor: str) -> str:
    """El valor tal como está en la base, o un error con los valores válidos."""
    validos = list(MOTIVOS) if dimension == "motivo" else sorted(f[0] for f in con.execute(_VALORES[dimension]))
    por_clave = {_normalizar(v): v for v in validos}
    if _normalizar(valor) not in por_clave:
        raise ErrorHerramienta(f"No existe {dimension} '{valor}'. Los valores válidos son: {', '.join(validos)}.")
    return por_clave[_normalizar(valor)]


def _filtros(con: sqlite3.Connection, filtros: dict | None, permitidos: tuple[str, ...]) -> dict[str, str]:
    filtros = filtros or {}
    no_permitidos = sorted(set(filtros) - set(permitidos))
    if no_permitidos:
        raise ErrorHerramienta(f"Filtros no permitidos: {', '.join(no_permitidos)}. Los válidos son: "
                               f"{', '.join(permitidos)}.")
    for clave, valor in filtros.items():
        if not isinstance(valor, str):
            raise ErrorHerramienta(f"El filtro '{clave}' debe ser texto.")
    return {clave: _valor_canonico(con, clave, valor) for clave, valor in sorted(filtros.items())}


def _exclusiones(con: sqlite3.Connection, excluir: list[dict] | None,
                  permitidos: tuple[str, ...]) -> tuple[list[dict], list[str], list[str]]:
    """Segmentos normalizados (para la fuente) y sus condiciones SQL: NOT (c1 AND c2 ...) por segmento."""
    excluir = excluir or []
    if len(excluir) > MAX_EXCLUSIONES:
        raise ErrorHerramienta(f"'excluir' admite como máximo {MAX_EXCLUSIONES} segmentos; llegaron {len(excluir)}.")
    segmentos, condiciones, params = [], [], []
    for segmento in excluir:
        dimensiones = {k: v for k, v in segmento.items() if k not in ("desde", "hasta")}
        no_permitidos = sorted(set(dimensiones) - set(permitidos))
        if no_permitidos:
            extra = " (el motivo no se excluye: quita devoluciones, no líneas)" if "motivo" in no_permitidos else ""
            raise ErrorHerramienta(f"No se puede excluir por: {', '.join(no_permitidos)}{extra}. Las válidas son: "
                                   f"{', '.join(permitidos)}, desde y hasta.")
        if any(not isinstance(segmento.get(k), (str, type(None))) for k in ("desde", "hasta")):
            raise ErrorHerramienta("'desde' y 'hasta' de un segmento deben ser texto AAAA-MM-DD.")
        desde, hasta = _fechas(segmento.get("desde"), segmento.get("hasta"))
        if not dimensiones and not desde and not hasta:
            raise ErrorHerramienta("Cada segmento de 'excluir' necesita al menos una condición.")
        normal = _filtros(con, dimensiones, permitidos)
        partes = [f"{_COLUMNA[clave]} = ?" for clave in normal]
        params += list(normal.values())
        for clave, operador, valor in (("desde", ">=", desde), ("hasta", "<=", hasta)):
            if valor:
                normal[clave] = valor
                partes.append(f"p.fecha {operador} ?")
                params.append(valor)
        segmentos.append(dict(sorted(normal.items())))
        condiciones.append(f"NOT ({' AND '.join(partes)})")
    return sorted(segmentos, key=repr), condiciones, params


def _cobertura(con: sqlite3.Connection) -> dict:
    """Hasta dónde llegan los datos (tabla metadatos), para razonar sobre la censura."""
    meta = dict(con.execute("SELECT clave, valor FROM metadatos").fetchall())
    dias = (date.fromisoformat(meta["corte"]) - date.fromisoformat(meta["pedidos_hasta"])).days
    return {
        "pedidos_desde": meta["pedidos_desde"],
        "pedidos_hasta": meta["pedidos_hasta"],
        "corte": meta["corte"],
        "dias_del_ultimo_pedido_al_corte": dias,
        "nota": "Devoluciones y tickets registrados hasta el corte. Un pedido cercano al final tuvo menos días para "
                "entregarse y devolverse que uno antiguo: lo que pase después del corte no está en los datos.",
    }


# Prefijo del fuente_id por herramienta (#74): se lee qué herramienta es sin abrir la fuente completa.
PREFIJOS_FUENTE = {"tasa_devoluciones": "TD", "entregas_tarde": "ET", "buscar_tickets": "BT", "contar_tickets": "CT",
                   "informes_calidad": "IC"}


def fuente_id(fuente: str) -> str:
    """Id corto y estable de una fuente (#74): prefijo de la herramienta + 8 hex del SHA-256 de la fuente normalizada.

    La fuente ya está normalizada (_fuente: parámetros ordenados, valores como en la base), así que la misma consulta
    da siempre el mismo id, en cualquier orden en que se pidan los parámetros. Es lo que citan los subagentes: copiar
    `TD-1a2b3c4d` no se puede desordenar; copiar la fuente completa sí (#74).
    """
    herramienta = fuente.split("(", 1)[0]
    return f"{PREFIJOS_FUENTE[herramienta]}-{hashlib.sha256(fuente.encode('utf-8')).hexdigest()[:8]}"


def _cita(nombre: str, parametros: dict) -> dict:
    fuente = _fuente(nombre, parametros)
    return {"fuente_id": fuente_id(fuente), "fuente": fuente}


def _fuente(nombre: str, parametros: dict) -> str:
    """Identificador citable: la herramienta y sus parámetros normalizados, ordenados y sin los vacíos."""
    partes = [f"{k}={v!r}" for k, v in sorted(parametros.items()) if v not in (None, {}, "", [])]
    return f"{nombre}({', '.join(partes)})"


def _where(condiciones: list[str]) -> str:
    return f"WHERE {' AND '.join(condiciones)}" if condiciones else ""


# ---- Herramientas ----

def tasa_devoluciones(con: sqlite3.Connection, agrupar_por: str, filtros: dict | None = None,
                      excluir: list[dict] | None = None, desde: str | None = None, hasta: str | None = None) -> dict:
    desde, hasta = _fechas(desde, hasta)
    filtros = _filtros(con, filtros, FILTROS_DEVOLUCIONES)
    excluir, condiciones, params = _exclusiones(con, excluir, EXCLUIR_DEVOLUCIONES)
    for clave, valor in filtros.items():
        if clave != "motivo":  # El motivo no filtra las líneas: solo cuáles devoluciones cuentan
            condiciones.append(f"{_COLUMNA[clave]} = ?")
            params.append(valor)
    if desde:
        condiciones.append("p.fecha >= ?")
        params.append(desde)
    if hasta:
        condiciones.append("p.fecha <= ?")
        params.append(hasta)
    desde_tablas = f"""
        FROM items_pedido i
        JOIN pedidos p ON p.numero = i.pedido_numero
        JOIN productos pr ON pr.id = i.producto_id
        JOIN proveedores pv ON pv.id = pr.proveedor_id
        LEFT JOIN devoluciones d ON d.pedido_numero = i.pedido_numero AND d.producto_id = i.producto_id
        {_where(condiciones)}"""
    cuenta = "d.id IS NOT NULL" + (" AND d.motivo = ?" if "motivo" in filtros else "")
    params_cuenta = [filtros["motivo"]] if "motivo" in filtros else []
    lineas, devoluciones = con.execute(
        f"SELECT COUNT(*), COALESCE(SUM({cuenta}), 0) {desde_tablas}", params_cuenta + params).fetchone()
    if agrupar_por == "motivo":
        por_motivo = dict(con.execute(
            f"SELECT d.motivo, COUNT(*) {desde_tablas} {'AND' if condiciones else 'WHERE'} {cuenta} GROUP BY d.motivo",
            params + params_cuenta).fetchall())
        motivos = [filtros["motivo"]] if "motivo" in filtros else list(MOTIVOS)
        grupos = [{"grupo": m, "lineas": lineas, "devoluciones": por_motivo.get(m, 0),
                   "tasa": _tasa(por_motivo.get(m, 0), lineas)} for m in motivos]
    else:
        filas = con.execute(
            f"SELECT {_COLUMNA[agrupar_por]} AS grupo, COUNT(*), COALESCE(SUM({cuenta}), 0) {desde_tablas} "
            "GROUP BY grupo ORDER BY grupo", params_cuenta + params).fetchall()
        grupos = [{"grupo": g, "lineas": n, "devoluciones": k, "tasa": _tasa(k, n)} for g, n, k in filas]
    return {
        **_cita("tasa_devoluciones", {"agrupar_por": agrupar_por, "filtros": filtros, "excluir": excluir,
                                                "desde": desde, "hasta": hasta}),
        "unidad": "línea de pedido; tasa = devoluciones / líneas",
        "grupos": grupos,
        "total": {"lineas": lineas, "devoluciones": devoluciones, "tasa": _tasa(devoluciones, lineas)},
        "cobertura": _cobertura(con),
    }


def entregas_tarde(con: sqlite3.Connection, agrupar_por: str, filtros: dict | None = None,
                   excluir: list[dict] | None = None, desde: str | None = None, hasta: str | None = None) -> dict:
    desde, hasta = _fechas(desde, hasta)
    filtros = _filtros(con, filtros, FILTROS_ENTREGAS)
    excluir, condiciones, params = _exclusiones(con, excluir, EXCLUIR_ENTREGAS)
    condiciones += [f"{_COLUMNA[clave]} = ?" for clave in filtros]
    params += list(filtros.values())
    if desde:
        condiciones.append("p.fecha >= ?")
        params.append(desde)
    if hasta:
        condiciones.append("p.fecha <= ?")
        params.append(hasta)
    tarde = "p.fecha_entrega > p.fecha_entrega_estimada"
    medidas = (f"COUNT(*), COALESCE(SUM({tarde}), 0), "
               f"AVG(CASE WHEN {tarde} THEN julianday(p.fecha_entrega) - julianday(p.fecha_entrega_estimada) END)")

    def fila(pedidos: int, n_tarde: int, promedio: float | None) -> dict:
        return {"pedidos": pedidos, "pedidos_tarde": n_tarde, "tasa_tarde": _tasa(n_tarde, pedidos),
                "dias_retraso_promedio": round(promedio, 2) if promedio is not None else None}

    filas = con.execute(f"SELECT {_COLUMNA[agrupar_por]} AS grupo, {medidas} FROM pedidos p {_where(condiciones)} "
                        "GROUP BY grupo ORDER BY grupo", params).fetchall()
    total = con.execute(f"SELECT {medidas} FROM pedidos p {_where(condiciones)}", params).fetchone()
    return {
        **_cita("entregas_tarde", {"agrupar_por": agrupar_por, "filtros": filtros, "excluir": excluir,
                                             "desde": desde, "hasta": hasta}),
        "unidad": "pedido; tarde = llegó después de la fecha estimada",
        "grupos": [{"grupo": f[0], **fila(*f[1:])} for f in filas],
        "total": fila(*total),
        "cobertura": _cobertura(con),
    }


def buscar_tickets(con: sqlite3.Connection, texto: str | None = None, categoria: str | None = None,
                   desde: str | None = None, hasta: str | None = None, limite: int | None = None) -> dict:
    desde, hasta = _fechas(desde, hasta)
    limite = LIMITE_POR_DEFECTO if limite is None else limite
    if not 1 <= limite <= LIMITE_MAXIMO:
        raise ErrorHerramienta(f"'limite' debe estar entre 1 y {LIMITE_MAXIMO}; llegó {limite}.")
    condiciones, params = [], []
    if categoria:
        condiciones.append("t.categoria = ?")
        params.append(categoria)
    if desde:
        condiciones.append("t.fecha >= ?")
        params.append(desde)
    if hasta:
        condiciones.append("t.fecha <= ?")
        params.append(hasta)
    filas = con.execute(f"""
        SELECT t.id, t.fecha, t.categoria, t.pedido_numero, p.region, p.transportadora, t.texto
        FROM tickets t LEFT JOIN pedidos p ON p.numero = t.pedido_numero
        {_where(condiciones)} ORDER BY t.fecha, t.id""", params).fetchall()
    if texto:  # En Python: el LOWER de SQLite no entiende tildes ni mayúsculas fuera del ASCII
        buscado = _normalizar(texto)
        filas = [f for f in filas if buscado in _normalizar(f["texto"])]
    return {
        **_cita("buscar_tickets", {"texto": texto, "categoria": categoria, "desde": desde, "hasta": hasta,
                                             "limite": limite}),
        "total": len(filas),
        "devueltos": min(len(filas), limite),
        "tickets": [{"id": f["id"], "fecha": f["fecha"], "categoria": f["categoria"], "pedido": f["pedido_numero"],
                     "region": f["region"], "transportadora": f["transportadora"], "texto": f["texto"]}
                    for f in filas[:limite]],
        "cobertura": _cobertura(con),
    }


def _filtros_tickets(con: sqlite3.Connection, filtros: dict | None) -> dict[str, str]:
    """Como _filtros, pero `categoria` es la categoría del ticket (lista cerrada), no la del producto."""
    filtros = filtros or {}
    no_permitidos = sorted(set(filtros) - set(FILTROS_TICKETS))
    if no_permitidos:
        raise ErrorHerramienta(f"Filtros no permitidos: {', '.join(no_permitidos)}. Los válidos son: "
                               f"{', '.join(FILTROS_TICKETS)}.")
    normal = {}
    for clave, valor in sorted(filtros.items()):
        if not isinstance(valor, str):
            raise ErrorHerramienta(f"El filtro '{clave}' debe ser texto.")
        if clave == "categoria":
            por_clave = {_normalizar(c): c for c in CATEGORIAS_TICKET}
            if _normalizar(valor) not in por_clave:
                raise ErrorHerramienta(f"No existe categoria '{valor}'. Los valores válidos son: "
                                       f"{', '.join(CATEGORIAS_TICKET)}.")
            normal[clave] = por_clave[_normalizar(valor)]
        else:
            normal[clave] = _valor_canonico(con, clave, valor)
    return normal


def contar_tickets(con: sqlite3.Connection, agrupar_por: str, filtros: dict | None = None, desde: str | None = None,
                   hasta: str | None = None) -> dict:
    """Conteo agregado de tickets (#75): todos, no una muestra. Un conteo, no una tasa."""
    desde, hasta = _fechas(desde, hasta)
    filtros = _filtros_tickets(con, filtros)
    condiciones = [f"{_COLUMNA_TICKETS[clave]} = ?" for clave in filtros]
    params: list[str] = list(filtros.values())
    if desde:
        condiciones.append("t.fecha >= ?")
        params.append(desde)
    if hasta:
        condiciones.append("t.fecha <= ?")
        params.append(hasta)
    columna = _COLUMNA_TICKETS[agrupar_por]
    if agrupar_por in _SIN_VALOR_TICKETS:
        columna = f"COALESCE({columna}, '{_SIN_VALOR_TICKETS[agrupar_por]}')"  # Constante del código, no de quien llama
    desde_tablas = f"""
        FROM tickets t
        LEFT JOIN pedidos p ON p.numero = t.pedido_numero
        LEFT JOIN productos pr ON pr.id = t.producto_id
        LEFT JOIN proveedores pv ON pv.id = pr.proveedor_id
        {_where(condiciones)}"""
    filas = con.execute(f"SELECT {columna} AS grupo, COUNT(*) {desde_tablas} GROUP BY grupo ORDER BY grupo",
                        params).fetchall()
    return {
        **_cita("contar_tickets", {"agrupar_por": agrupar_por, "filtros": filtros, "desde": desde, "hasta": hasta}),
        "unidad": "ticket; un conteo, no una tasa (no dice cuántos pedidos hubo en cada grupo o período)",
        "grupos": [{"grupo": g, "tickets": n} for g, n in filas],
        "total": {"tickets": sum(n for _, n in filas)},
        "cobertura": _cobertura(con),
    }


def informes_calidad(con: sqlite3.Connection, proveedor: str | None = None, lote: str | None = None) -> dict:
    condiciones, params = [], []
    if proveedor:
        proveedor = _valor_canonico(con, "proveedor", proveedor)
        condiciones.append("pv.nombre = ?")
        params.append(proveedor)
    if lote:
        lote = lote.strip().upper()
        condiciones.append("upper(ic.lote) = ?")
        params.append(lote)
    filas = con.execute(f"""
        SELECT ic.id, ic.fecha, pv.nombre AS proveedor, pr.nombre AS producto, ic.lote, ic.resultado, ic.texto
        FROM informes_calidad ic
        JOIN proveedores pv ON pv.id = ic.proveedor_id
        JOIN productos pr ON pr.id = ic.producto_id
        {_where(condiciones)} ORDER BY ic.fecha, ic.id""", params).fetchall()
    return {
        **_cita("informes_calidad", {"proveedor": proveedor, "lote": lote}),
        "total": len(filas),
        "informes": [dict(f) for f in filas],
        "cobertura": _cobertura(con),
    }


_EJECUTORES = {
    "tasa_devoluciones": tasa_devoluciones,
    "entregas_tarde": entregas_tarde,
    "buscar_tickets": buscar_tickets,
    "contar_tickets": contar_tickets,
    "informes_calidad": informes_calidad,
}


def ejecutar(nombre: str, entrada: dict[str, Any], ruta: Path | None = None) -> str:
    """Ejecuta una herramienta y devuelve el resultado en JSON. Si falla, lanza ErrorHerramienta (o una subclase)."""
    definicion = next((d for d in DEFINICIONES if d["name"] == nombre), None)
    if definicion is None:
        raise ErrorHerramienta(f"La herramienta '{nombre}' no existe. Las disponibles son: {', '.join(NOMBRES)}.")
    _validar_entrada(definicion, entrada)
    try:
        with conectar_lectura(ruta or config.RUTA_ANALITICA) as con:
            resultado = _EJECUTORES[nombre](con, **entrada)
    except ErrorHerramienta:
        raise
    except (sqlite3.Error, ErrorBaseDatos) as e:
        raise ErrorTransitorio("La base de análisis no está disponible; la consulta no se completó.") from e
    except Exception as e:
        log.exception("Error interno en la herramienta '%s' con datos %r", nombre, entrada)
        raise ErrorInterno("Ocurrió un error interno; la consulta no se completó.") from e
    return json.dumps(resultado, ensure_ascii=False)
