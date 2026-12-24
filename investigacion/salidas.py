"""Validación en código de lo que devuelve cada subagente (etapa 5.2, bitácora #72).

El SDK documenta la salida estructurada (`output_format`) para la consulta principal, no para un subagente: lo que
recibe el coordinador es el texto final del subagente. Por eso se valida aquí, como en la extracción (4.7): forma,
tipos, que cada tasa cuadre con su conteo y su base, y que cada fuente sea de una herramienta del subagente y la haya
devuelto de verdad en esa corrida. Desde la #74 se cita el `fuente_id` (TD-1a2b3c4d), no la fuente completa. Si falla, ErrorSalidaSubagente con todas las fallas, en JSON estructurado.
Desde la #79, cada elemento de `no_cubierto` es {"texto", "fuentes"}: un número que se menciona ahí también se cita.
Desde la 5.4 (#83), con los resultados de las herramientas, cada número medido debe estar TAL CUAL en el resultado de
una de sus fuentes (como un grupo o como el total): en investigadores, síntesis y los pares "X de Y" del informe.
"""

import json
import re
from typing import Any

from mcp_investigacion.consultas import PREFIJOS_FUENTE

from .subagentes import INVESTIGADORES, PREFIJO, SUBAGENTES

_FUENTE_ID = re.compile(r"^[A-Z]{2}-[0-9a-f]{8}$")
_HERRAMIENTA_DE_PREFIJO = {v: k for k, v in PREFIJOS_FUENTE.items()}

# Redondear a 3 decimales se acepta; más no. Con ±0,001 pasó "1 de 500 = 0,003" (1/500 = 0,002), un conteo inventado
# desde el "0,3 %" de un texto (primera corrida de datos, bitácora #72).
TOLERANCIA_TASA = 0.0005
_BLOQUE_JSON = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL)


class ErrorSalidaSubagente(Exception):
    """La salida de un subagente no cumple su formato. Mismo esquema de error que las herramientas (2.3), con fallas."""

    tipo = "salida_invalida"
    reintentable = True  # Otra corrida puede responder bien; el reintento es de la 5.5

    def __init__(self, subagente: str, mensaje: str, fallas: list[str]):
        super().__init__(mensaje)
        self.subagente, self.mensaje, self.fallas = subagente, mensaje, fallas

    def a_json(self) -> str:
        return json.dumps({"error": {"tipo": self.tipo, "subagente": self.subagente,
                                     "reintentable": self.reintentable, "mensaje": self.mensaje,
                                     "fallas": self.fallas}}, ensure_ascii=False)


def extraer_json(subagente: str, texto: str) -> Any:
    """El JSON de la respuesta: el texto completo o un bloque ```json. Si no hay, ErrorSalidaSubagente."""
    texto = (texto or "").strip()
    candidatos = [texto] + [m.group(1) for m in _BLOQUE_JSON.finditer(texto)]
    for candidato in candidatos:
        try:
            return json.loads(candidato)
        except ValueError:
            continue
    raise ErrorSalidaSubagente(subagente, "La respuesta no es un JSON válido.",
                               ["la respuesta no es JSON (ni un bloque ```json)"])


def _claves(objeto: Any, donde: str, esperadas: tuple[str, ...], fallas: list[str]) -> bool:
    if not isinstance(objeto, dict):
        fallas.append(f"{donde}: debe ser un objeto")
        return False
    if faltan := [c for c in esperadas if c not in objeto]:
        fallas.append(f"{donde}: faltan {', '.join(faltan)}")
    if sobran := sorted(set(objeto) - set(esperadas)):
        fallas.append(f"{donde}: claves que no van: {', '.join(sobran)}")
    return not faltan


def _texto(valor: Any, donde: str, fallas: list[str]) -> None:
    if not isinstance(valor, str) or not valor.strip():
        fallas.append(f"{donde}: debe ser texto no vacío")


def _lista_textos(valor: Any, donde: str, fallas: list[str], minimo: int = 0) -> list[str]:
    if not isinstance(valor, list):
        fallas.append(f"{donde}: debe ser una lista")
        return []
    if len(valor) < minimo:
        fallas.append(f"{donde}: necesita al menos {minimo}")
    for i, v in enumerate(valor):
        _texto(v, f"{donde}[{i}]", fallas)
    return [v for v in valor if isinstance(v, str)]


def _entero(valor: Any) -> bool:
    return isinstance(valor, int) and not isinstance(valor, bool)


ORIGENES = ("medido", "declarado")
# Herramientas que devuelven lo que alguien declara (un informe del proveedor, un ticket del cliente): solo un hallazgo
# que cite una de ellas puede traer números declarados (#73). Así "declarado" no sirve para saltarse la validación.
DECLARANTES = ("informes_calidad", "buscar_tickets")


def _numeros(valor: Any, donde: str, fallas: list[str]) -> list[str]:
    """Valida los números y devuelve sus orígenes.

    medido: conteo entero ≥ 0; base entero > 0, obligatoria solo con tasa; la tasa cuadra con conteo/base.
    declarado (#73): lo que dice una fuente ("0,3 % de falla"), con conteo y base en null si la fuente no los da;
    no se convierte en conteos. Si trae conteo, base y tasa, también deben cuadrar.
    """
    if not isinstance(valor, list) or not valor:
        fallas.append(f"{donde}: necesita al menos un número con su conteo")
        return []
    origenes = []
    for i, n in enumerate(valor):
        aqui = f"{donde}[{i}]"
        if not _claves(n, aqui, ("descripcion", "origen", "conteo", "base", "tasa"), fallas):
            continue
        _texto(n["descripcion"], f"{aqui}.descripcion", fallas)
        origen, conteo, base, tasa = n["origen"], n["conteo"], n["base"], n["tasa"]
        if origen not in ORIGENES:
            fallas.append(f"{aqui}.origen: debe ser 'medido' o 'declarado' (llegó {origen!r})")
            continue
        origenes.append(origen)
        if origen == "medido" and (not _entero(conteo) or conteo < 0):
            fallas.append(f"{aqui}.conteo: un número medido necesita un entero ≥ 0 (llegó {conteo!r})")
        if origen == "declarado" and conteo is not None and (not _entero(conteo) or conteo < 0):
            fallas.append(f"{aqui}.conteo: debe ser un entero ≥ 0 o null (llegó {conteo!r})")
        if base is not None and (not _entero(base) or base <= 0):
            fallas.append(f"{aqui}.base: debe ser un entero > 0 o null (llegó {base!r})")
        if origen == "declarado" and conteo is None and tasa is None:
            fallas.append(f"{aqui}: un número declarado necesita al menos la tasa o el conteo que declara la fuente")
        if tasa is None:
            continue
        if not isinstance(tasa, (int, float)) or isinstance(tasa, bool):
            fallas.append(f"{aqui}.tasa: debe ser un número o null (llegó {tasa!r})")
        elif origen == "medido" and base is None:
            fallas.append(f"{aqui}: una tasa medida necesita su base (el denominador)")
        elif _entero(conteo) and _entero(base) and base > 0 and abs(tasa - conteo / base) > TOLERANCIA_TASA:
            fallas.append(f"{aqui}: la tasa {tasa} no cuadra con {conteo}/{base} = {conteo / base:.4f}")
    return origenes


def _declarados_con_fuente(origenes: list[str], fuentes: Any, donde: str, fallas: list[str]) -> None:
    if "declarado" not in origenes or not isinstance(fuentes, list):
        return
    if not any(isinstance(f, str) and herramienta_de(f) in DECLARANTES for f in fuentes):
        fallas.append(f"{donde}: un número declarado necesita citar la fuente que lo declara "
                      f"({' o '.join(DECLARANTES)})")


def herramienta_de(fuente_id: str) -> str | None:
    """La herramienta de un fuente_id por su prefijo (TD → tasa_devoluciones), o None si no tiene la forma."""
    if not _FUENTE_ID.match(fuente_id):
        return None
    return _HERRAMIENTA_DE_PREFIJO.get(fuente_id[:2])


def _fuentes(valor: Any, donde: str, fallas: list[str], *, permitidas: tuple[str, ...] | None,
             vistas: set[str] | None, minimo: int = 1) -> None:
    """Cada cita es un fuente_id (#74): con forma válida, de una herramienta permitida y devuelto en la corrida."""
    for i, f in enumerate(_lista_textos(valor, donde, fallas, minimo)):
        herramienta = herramienta_de(f)
        if herramienta is None:
            fallas.append(f"{donde}[{i}]: '{f}' no es un fuente_id (se cita el `fuente_id` del resultado, como "
                          "TD-1a2b3c4d, no la fuente completa)")
        elif permitidas is not None and herramienta not in permitidas:
            fallas.append(f"{donde}[{i}]: '{f}' es de {herramienta}, no de {', '.join(permitidas)}")
        elif vistas is not None and f not in vistas:
            fallas.append(f"{donde}[{i}]: el fuente_id '{f}' no lo devolvió ninguna herramienta")


def _no_cubierto(valor: Any, fallas: list[str], *, permitidas: tuple[str, ...] | None,
                 vistas: set[str] | None) -> None:
    """no_cubierto (#79): lista de {"texto", "fuentes"}. `fuentes` puede ir vacía (sin números medidos); si trae ids,
    se validan como los de un hallazgo (forma, herramienta y que existan en la corrida o en lo recibido)."""
    if not isinstance(valor, list):
        fallas.append("no_cubierto: debe ser una lista")
        return
    for i, x in enumerate(valor):
        aqui = f"no_cubierto[{i}]"
        if _claves(x, aqui, ("texto", "fuentes"), fallas):
            _texto(x["texto"], f"{aqui}.texto", fallas)
            _fuentes(x["fuentes"], f"{aqui}.fuentes", fallas, permitidas=permitidas, vistas=vistas, minimo=0)


def _ids_no_cubierto(salida: dict) -> set[str]:
    """Los fuente_id de no_cubierto de una salida (tolera salidas anteriores a la #79, con texto solo)."""
    return {f for x in salida.get("no_cubierto", []) if isinstance(x, dict) for f in x.get("fuentes", [])
            if isinstance(f, str)}


def _lanzar_si_hay(subagente: str, fallas: list[str]) -> None:
    if fallas:
        raise ErrorSalidaSubagente(subagente, f"La salida de {subagente} no cumple su formato ({len(fallas)} fallas).",
                                   fallas)


def validar_investigador(subagente: str, datos: Any, fuentes_vistas: set[str] | None = None) -> dict:
    """Salida de datos o tickets. Con `fuentes_vistas`, cada fuente citada debe estar entre las devueltas."""
    permitidas = tuple(h.removeprefix(PREFIJO) for h in SUBAGENTES[subagente].herramientas)
    if not permitidas:
        raise ValueError(f"{subagente} no es un investigador: no tiene herramientas.")
    fallas: list[str] = []
    if _claves(datos, "salida", ("hallazgos", "no_cubierto"), fallas):
        if not isinstance(datos["hallazgos"], list):
            fallas.append("hallazgos: debe ser una lista")
        else:
            for i, h in enumerate(datos["hallazgos"]):
                aqui = f"hallazgos[{i}]"
                if _claves(h, aqui, ("afirmacion", "numeros", "fuentes"), fallas):
                    _texto(h["afirmacion"], f"{aqui}.afirmacion", fallas)
                    origenes = _numeros(h["numeros"], f"{aqui}.numeros", fallas)
                    _fuentes(h["fuentes"], f"{aqui}.fuentes", fallas, permitidas=permitidas, vistas=fuentes_vistas)
                    _declarados_con_fuente(origenes, h["fuentes"], aqui, fallas)
        _no_cubierto(datos["no_cubierto"], fallas, permitidas=permitidas, vistas=fuentes_vistas)
    _lanzar_si_hay(subagente, fallas)
    return datos


def fuentes_de(hallazgos: dict) -> set[str]:
    """Todas las fuentes citadas en las salidas de los investigadores ({investigador: salida}): las de los hallazgos y,
    desde la #79, las de no_cubierto."""
    return ({f for salida in hallazgos.values() for h in salida.get("hallazgos", []) for f in h.get("fuentes", [])}
            | {f for salida in hallazgos.values() for f in _ids_no_cubierto(salida)})


def fuentes_de_sintesis(sintesis: dict) -> set[str]:
    """Las fuentes citadas en la salida de síntesis: causas, contradicciones y no_cubierto (#79)."""
    return ({f for clave in ("causas", "contradicciones") for x in sintesis.get(clave, []) for f in x.get("fuentes", [])}
            | _ids_no_cubierto(sintesis))


def validar_sintesis(datos: Any, fuentes_recibidas: set[str]) -> dict:
    """Salida de síntesis: toda fuente debe venir de los hallazgos que recibió."""
    fallas: list[str] = []
    if _claves(datos, "salida", ("causas", "contradicciones", "no_cubierto"), fallas):
        for clave, campos in (("causas", ("causa", "periodo", "numeros", "fuentes")),
                              ("contradicciones", ("descripcion", "fuentes"))):
            if not isinstance(datos[clave], list):
                fallas.append(f"{clave}: debe ser una lista")
                continue
            for i, x in enumerate(datos[clave]):
                aqui = f"{clave}[{i}]"
                if not _claves(x, aqui, campos, fallas):
                    continue
                for campo in campos:
                    if campo == "numeros":
                        _declarados_con_fuente(_numeros(x[campo], f"{aqui}.numeros", fallas), x["fuentes"], aqui,
                                               fallas)
                    elif campo == "fuentes":
                        _fuentes(x[campo], f"{aqui}.fuentes", fallas, permitidas=None, vistas=fuentes_recibidas,
                                 minimo=2 if clave == "contradicciones" else 1)
                    else:
                        _texto(x[campo], f"{aqui}.{campo}", fallas)
        _no_cubierto(datos["no_cubierto"], fallas, permitidas=None, vistas=fuentes_recibidas)
    _lanzar_si_hay("sintesis", fallas)
    return datos


MAX_VERIFICACIONES = 2  # Segunda vuelta del coordinador (5.3): la revisión pide de 0 a 2


def validar_revision(datos: Any) -> dict:
    """Salida de revisión (5.3): {"verificaciones": [{"subagente", "motivo", "encargo"}]}, de 0 a 2, cada una a un
    investigador que existe y con motivo y encargo no vacíos."""
    fallas: list[str] = []
    if _claves(datos, "salida", ("verificaciones",), fallas):
        verificaciones = datos["verificaciones"]
        if not isinstance(verificaciones, list):
            fallas.append("verificaciones: debe ser una lista")
        else:
            if len(verificaciones) > MAX_VERIFICACIONES:
                fallas.append(f"verificaciones: como máximo {MAX_VERIFICACIONES} (llegaron {len(verificaciones)})")
            for i, v in enumerate(verificaciones):
                aqui = f"verificaciones[{i}]"
                if not _claves(v, aqui, ("subagente", "motivo", "encargo"), fallas):
                    continue
                if v["subagente"] not in INVESTIGADORES:
                    fallas.append(f"{aqui}.subagente: debe ser {' o '.join(INVESTIGADORES)} (llegó {v['subagente']!r})")
                _texto(v["motivo"], f"{aqui}.motivo", fallas)
                _texto(v["encargo"], f"{aqui}.encargo", fallas)
    _lanzar_si_hay("revision", fallas)
    return datos


def validar_informe(texto: Any) -> str:
    """Salida de redacción: Markdown no vacío con al menos un título."""
    fallas = []
    if not isinstance(texto, str) or not texto.strip():
        fallas.append("el informe está vacío")
    elif not re.search(r"^#{1,3} \S", texto, re.MULTILINE):
        fallas.append("el informe no tiene ningún título de Markdown (# …)")
    _lanzar_si_hay("redaccion", fallas)
    return texto.strip()


# ---- Números contra sus fuentes (5.4, bitácora #83) ----

_QUE_HACER = ("Si es la suma de varias filas, consulta ese rango y usa su total; si sale de otra consulta, cita esa. "
              "Lo que cuentes leyendo textos va como declarado.")


def pares_de(resultado: dict) -> tuple[set[tuple[int, int]], set[int]]:
    """Lo que un resultado respalda: pares (conteo, base) y conteos sueltos (para base null), de sus grupos y su total.

    tasa_devoluciones: (devoluciones, lineas); entregas_tarde: (pedidos_tarde, pedidos); contar_tickets: (tickets, total
    de la consulta); buscar_tickets: total y devueltos (lo leído en los textos es declarado); informes_calidad: total.
    """
    pares: set[tuple[int, int]] = set()
    conteos: set[int] = set()
    prefijo = str(resultado.get("fuente_id", ""))[:2]
    filas = [f for f in resultado.get("grupos", []) if isinstance(f, dict)]
    total = resultado.get("total")
    if isinstance(total, dict):
        filas.append(total)
    campos = {"TD": ("devoluciones", "lineas"), "ET": ("pedidos_tarde", "pedidos")}.get(prefijo)
    if campos:
        for f in filas:
            conteo, base = f.get(campos[0]), f.get(campos[1])
            if _entero(conteo) and _entero(base):
                pares.add((conteo, base))
                conteos |= {conteo, base}
    elif prefijo == "CT":
        total_tickets = total.get("tickets") if isinstance(total, dict) else None
        for f in filas:
            if _entero(f.get("tickets")):
                conteos.add(f["tickets"])
                if _entero(total_tickets):
                    pares.add((f["tickets"], total_tickets))
    elif prefijo == "BT":
        devueltos = resultado.get("devueltos")
        conteos |= {n for n in (total, devueltos) if _entero(n)}
        if _entero(total):
            pares |= {(n, total) for n in (total, devueltos) if _entero(n)}
    elif prefijo == "IC" and _entero(total):
        conteos.add(total)
    return pares, conteos


def _respaldado(conteo: int, base: int | None, fuentes: list[str], resultados: dict[str, dict]) -> bool:
    for f in fuentes:
        if f in resultados:
            pares, conteos = pares_de(resultados[f])
            if ((conteo, base) in pares) if base is not None else (conteo in conteos):
                return True
    return False


def _par(conteo: Any, base: Any) -> str:
    return f"{conteo}/{base}" if base is not None else f"{conteo} (sin base)"


def _medidos(numeros: Any):
    """Los números medidos con conteo entero (los demás ya los rechaza la validación de formato)."""
    for j, n in enumerate(numeros if isinstance(numeros, list) else []):
        if (isinstance(n, dict) and n.get("origen") == "medido" and _entero(n.get("conteo"))
                and (n.get("base") is None or _entero(n.get("base")))):
            yield j, n


def _lista_fuentes(x: dict) -> list[str]:
    return [f for f in x.get("fuentes", []) if isinstance(f, str)] if isinstance(x.get("fuentes"), list) else []


def verificar_numeros_investigador(salida: Any, resultados: dict[str, dict]) -> list[str]:
    """Cada número medido de un hallazgo debe estar, tal cual, en el resultado de una de las fuentes de ese hallazgo."""
    fallas = []
    for i, h in enumerate(salida.get("hallazgos", []) if isinstance(salida, dict) else []):
        if not isinstance(h, dict):
            continue
        fuentes = _lista_fuentes(h)
        for j, n in _medidos(h.get("numeros")):
            if not _respaldado(n["conteo"], n["base"], fuentes, resultados):
                fallas.append(f"hallazgos[{i}].numeros[{j}] ({n.get('descripcion')!r}: {_par(n['conteo'], n['base'])}):"
                              f" no aparece como grupo ni como total en {', '.join(fuentes) or 'ninguna fuente'}. "
                              + _QUE_HACER)
    return fallas


def _pares_recibidos(hallazgos: dict) -> set[tuple[int, int | None]]:
    return {(n["conteo"], n["base"]) for salida in hallazgos.values() if isinstance(salida, dict)
            for h in salida.get("hallazgos", []) if isinstance(h, dict) for _, n in _medidos(h.get("numeros"))}


def verificar_numeros_sintesis(salida: Any, hallazgos: dict, resultados: dict[str, dict]) -> list[str]:
    """Cada número medido de una causa: igual a uno de los hallazgos recibidos, o en los resultados de sus fuentes."""
    fallas, recibidos = [], _pares_recibidos(hallazgos)
    for i, c in enumerate(salida.get("causas", []) if isinstance(salida, dict) else []):
        if not isinstance(c, dict):
            continue
        fuentes = _lista_fuentes(c)
        for j, n in _medidos(c.get("numeros")):
            if (n["conteo"], n["base"]) in recibidos or _respaldado(n["conteo"], n["base"], fuentes, resultados):
                continue
            fallas.append(f"causas[{i}].numeros[{j}] ({n.get('descripcion')!r}: {_par(n['conteo'], n['base'])}): no "
                          f"coincide con ningún número de los hallazgos ni aparece en los resultados de "
                          f"{', '.join(fuentes) or 'ninguna fuente'}. Copia el número tal como viene en los hallazgos.")
    return fallas


_NUMERO = r"(\d{1,3}(?:\.\d{3})+|\d+)"
_PAR_TEXTO = re.compile(rf"(?<![\d.,]){_NUMERO}\s+(?:de|sobre)\s+{_NUMERO}(?!\d|[.,]\d)")
_IDS = re.compile(r"\[([^\]]*)\]")
_ID = re.compile(r"[A-Z]{2}-[0-9a-f]{8}")
_VINETA = re.compile(r"^\s*(?:[-*+]|\d+\.)\s|^\s*\|")
_TITULO_FUENTES = re.compile(r"^#{1,6}\s*Fuentes", re.IGNORECASE)
_IDS_AL_INICIO = re.compile(r"^((?:\[[^\]]*\]\s*)+)")
# Fin de oración: punto, ! o ? seguido de espacio y mayúscula (no corta en 1.546 ni en 24,0 %)
_FIN_ORACION = re.compile(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¿¡*\[])")


def _unidades(texto: str) -> list[str]:
    """Viñetas y filas de tabla enteras; párrafos partidos en oraciones. Sin la sección final de fuentes."""
    unidades: list[str] = []
    parrafo: list[str] = []

    def cerrar() -> None:
        primera = True
        for oracion in _FIN_ORACION.split(" ".join(parrafo)):
            # Unos [ID] que quedaron al inicio de una oración ("… líneas. [TD-x]") son de la anterior
            if not primera and (m := _IDS_AL_INICIO.match(oracion)):
                unidades[-1] += " " + m.group(1).strip()
                oracion = oracion[m.end():]
            if oracion.strip():
                unidades.append(oracion)
            primera = False
        parrafo.clear()

    for linea in texto.splitlines():
        if _TITULO_FUENTES.match(linea.strip()):
            break
        if not linea.strip() or linea.lstrip().startswith("#"):
            cerrar()
        elif _VINETA.match(linea):
            cerrar()
            unidades.append(linea.strip())
        else:
            parrafo.append(linea.strip())
    cerrar()
    return unidades


def _entero_texto(n: str) -> int:
    return int(n.replace(".", ""))


def verificar_pares_informe(texto: str, resultados: dict[str, dict]) -> list[str]:
    """Cada "X de Y" o "X sobre Y" del informe debe estar en los resultados de los [ID] de su oración o viñeta."""
    fallas = []
    for unidad in _unidades(texto):
        pares = list(_PAR_TEXTO.finditer(unidad))
        if not pares:
            continue
        ids = [i for grupo in _IDS.findall(unidad) for i in _ID.findall(grupo)]
        corto = unidad[:90] + ("…" if len(unidad) > 90 else "")
        for m in pares:
            conteo, base = _entero_texto(m.group(1)), _entero_texto(m.group(2))
            if not ids:
                fallas.append(f"«{m.group(0)}» en «{corto}»: no tiene un [fuente_id] en la misma oración o viñeta. "
                              "Pon junto al número el [fuente_id] que lo trae.")
            elif not _respaldado(conteo, base, ids, resultados):
                fallas.append(f"«{m.group(0)}» en «{corto}»: no aparece en los resultados de "
                              f"{', '.join(f'[{i}]' for i in ids)}. Usa el número tal como lo trae la fuente, o cita la "
                              "fuente que lo tiene.")
    return fallas


# ---- Tipo de cada falla (observabilidad de los reintentos, #84) ----

TIPOS_FALLA = ("numero_sin_respaldo", "cita", "cobertura", "formato")
NOMBRE_TIPO = {"numero_sin_respaldo": "número sin respaldo", "cita": "cita", "cobertura": "cobertura",
               "formato": "formato"}
_FALLA_COBERTURA = re.compile(r"dilo en no_cubierto|Alcance de esta investigación")
_FALLA_NUMERO = re.compile(r"no aparece (?:como grupo|en los resultados)|no coincide con ningún número")
_FALLA_CITA = re.compile(r"fuente_id|\.fuentes\[|necesita citar|faltan\b.*\bfuentes\b")


def tipo_de_falla(falla: str) -> str:
    """número sin respaldo (5.4), cita (fuente_id inválido, no devuelto, ausente o un par sin [ID]) o formato (lo demás)."""
    if _FALLA_NUMERO.search(falla):
        return "numero_sin_respaldo"
    if _FALLA_COBERTURA.search(falla):  # 5.5 (#86): una herramienta que falló sin decirlo, o el informe sin alcance
        return "cobertura"
    if _FALLA_CITA.search(falla):
        return "cita"
    return "formato"


# ---- Cobertura: "no pude buscar" no es "no había nada" (5.5, bitácora #86) ----

# Errores que dicen "no pude buscar" (decisión del usuario): se exige decirlos en no_cubierto. Uno de `validacion` es
# del modelo (un filtro mal escrito que corrige en la llamada siguiente): se cuenta, pero no se exige.
ERRORES_DE_COBERTURA = frozenset({"no_disponible", "transitorio", "interno"})
TITULO_ALCANCE = "Alcance de esta investigación"
_TITULO_ALCANCE = re.compile(rf"^#{{1,6}}\s*{TITULO_ALCANCE}\s*$", re.MULTILINE | re.IGNORECASE)


def _normalizar(texto: str) -> str:
    return " ".join(texto.lower().replace("_", " ").split())


def verificar_errores_reportados(salida: Any, errores_por_herramienta: dict[str, dict[str, int]]) -> list[str]:
    """Cada herramienta con errores de cobertura debe aparecer (con _ o con espacios) en algún texto de no_cubierto."""
    textos = " | ".join(_normalizar(x["texto"]) for x in (salida.get("no_cubierto") or [] if isinstance(salida, dict)
                                                          else []) if isinstance(x, dict) and isinstance(x.get("texto"), str))
    fallas = []
    for herramienta, por_tipo in sorted(errores_por_herramienta.items()):
        cuenta = {t: n for t, n in por_tipo.items() if t in ERRORES_DE_COBERTURA}
        if cuenta and _normalizar(herramienta) not in textos:
            n = sum(cuenta.values())
            fallas.append(f"la herramienta {herramienta} falló {n} {'vez' if n == 1 else 'veces'} "
                          f"({', '.join(sorted(cuenta))}); dilo en no_cubierto, con su nombre, no concluyas que no hay "
                          "datos: no se pudo buscar.")
    return fallas


def verificar_alcance(informe: str, cobertura: list[str] | tuple[str, ...] | None) -> list[str]:
    """Con cobertura no vacía, el informe necesita una sección con el título de alcance."""
    if cobertura and not _TITULO_ALCANCE.search(informe):
        return [f"el encargo trae limitaciones en la cobertura y el informe no tiene la sección «## {TITULO_ALCANCE}»: "
                "agrégala y di qué no se pudo hacer y qué significa para las conclusiones."]
    return []


def validar(subagente: str, texto: str, *, fuentes_vistas: set[str] | None = None,
            hallazgos_recibidos: dict | None = None, resultados: dict[str, dict] | None = None,
            errores_herramienta: dict[str, dict[str, int]] | None = None,
            cobertura: list[str] | tuple[str, ...] | None = None) -> Any:
    """Punto único: valida la respuesta final de cualquier subagente según su tipo. Con `resultados` (5.4), además
    verifica los números contra sus fuentes; con `errores_herramienta` (5.5), que el investigador diga en no_cubierto
    cada herramienta que no pudo usar; con `cobertura` (5.5), que el informe tenga su sección de alcance. Todas esas
    fallas van en el mismo error, así que el reintento las corrige."""
    if subagente == "redaccion":
        informe = validar_informe(texto)
        fallas = verificar_pares_informe(informe, resultados) if resultados is not None else []
        _lanzar_si_hay("redaccion", fallas + verificar_alcance(informe, cobertura))
        return informe
    datos = extraer_json(subagente, texto)
    if subagente == "revision":
        return validar_revision(datos)
    fallas: list[str] = []
    try:
        if subagente == "sintesis":
            validar_sintesis(datos, fuentes_de(hallazgos_recibidos or {}))
        elif subagente == "unico":  # 5.6 (#88): formato de la síntesis; sus fuentes son las de sus consultas
            validar_sintesis(datos, set(fuentes_vistas or ()))
        else:
            validar_investigador(subagente, datos, fuentes_vistas)
    except ErrorSalidaSubagente as e:
        fallas = list(e.fallas)
    if resultados is not None:
        fallas += (verificar_numeros_sintesis(datos, hallazgos_recibidos or {}, resultados)
                   if subagente in ("sintesis", "unico") else verificar_numeros_investigador(datos, resultados))
    if errores_herramienta and subagente != "sintesis":
        fallas += verificar_errores_reportados(datos, errores_herramienta)
    _lanzar_si_hay(subagente, fallas)
    return datos
