"""Validación en código de lo que devuelve cada subagente (etapa 5.2, bitácora #72).

El SDK documenta la salida estructurada (`output_format`) para la consulta principal, no para un subagente: lo que
recibe el coordinador es el texto final del subagente. Por eso se valida aquí, como en la extracción (4.7): forma,
tipos, que cada tasa cuadre con su conteo y su base, y que cada fuente sea de una herramienta del subagente y la haya
devuelto de verdad en esa corrida. Desde la #74 se cita el `fuente_id` (TD-1a2b3c4d), no la fuente completa. Si falla, ErrorSalidaSubagente con todas las fallas, en JSON estructurado.
Desde la #79, cada elemento de `no_cubierto` es {"texto", "fuentes"}: un número que se menciona ahí también se cita.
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


def validar(subagente: str, texto: str, *, fuentes_vistas: set[str] | None = None,
            hallazgos_recibidos: dict | None = None) -> Any:
    """Punto único: valida la respuesta final de cualquier subagente según su tipo."""
    if subagente == "redaccion":
        return validar_informe(texto)
    datos = extraer_json(subagente, texto)
    if subagente == "sintesis":
        return validar_sintesis(datos, fuentes_de(hallazgos_recibidos or {}))
    if subagente == "revision":
        return validar_revision(datos)
    return validar_investigador(subagente, datos, fuentes_vistas)
