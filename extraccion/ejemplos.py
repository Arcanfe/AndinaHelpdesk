"""Ejemplos few-shot de la extracción (etapa 4.6, bitácora #63). Sin API.

Salen del generador de la 4.4 con otra semilla: nunca son uno de los 50 documentos de prueba (lo revisa
tests/test_extraccion.py), y su respuesta es exacta por construcción, como la de esos documentos.

Cubren los errores de la #62 que se podían enseñar con un ejemplo:
- una factura escaneada (ocr) con el nombre del proveedor con ruido y montos que mezclan "O" y "0". El proveedor no es
  "Mobiliario Imaginario", el de los documentos que fallaron (decisión del usuario): si esos se arreglan, es porque el
  modelo generalizó la corrección, no porque vio la respuesta;
- una devolución escaneada con el monto solicitado mezclando "O" y "0".
La fecha día/mes no lleva ejemplo: la cubre el criterio explícito de las instrucciones.
"""

import re
from functools import cache

from .comparar import normalizar_texto
from .generar_documentos import SEMILLA, construir_documentos

SEMILLA_EJEMPLOS = 4406  # Distinta de SEMILLA; la primera que trae los dos documentos buscados
PROVEEDOR_EXCLUIDO = "Mobiliario Imaginario S.A.S."
_MONTO_CON_O = re.compile(r"\dO|O\d|[.,]O")  # Una "O" pegada a dígitos: un monto escaneado

assert SEMILLA_EJEMPLOS != SEMILLA


def _linea(texto: str, etiqueta: str) -> str:
    """El valor de la primera línea que empieza con la etiqueta (sin distinguir mayúsculas), o ''."""
    linea = next((l for l in texto.split("\n") if l.lower().startswith(etiqueta.lower())), "")
    return linea.split(":", 1)[-1].strip()


def proveedor_con_ruido(documento: dict) -> bool:
    escrito = _linea(documento["texto"], "Proveedor")
    return bool(escrito) and normalizar_texto(escrito) != normalizar_texto(documento["respuesta"]["esperado"]["proveedor"])


def monto_con_o(texto: str) -> bool:
    return bool(_MONTO_CON_O.search(texto))


def _sirve_factura(d: dict) -> bool:
    e = d["entrada"]
    return (e["tipo"] == "factura" and e["formato"] == "ocr" and e["caso_dificil"] is None
            and d["respuesta"]["esperado"]["proveedor"] != PROVEEDOR_EXCLUIDO
            and proveedor_con_ruido(d) and monto_con_o(d["texto"]))


def _sirve_devolucion(d: dict) -> bool:
    e = d["entrada"]
    return (e["tipo"] == "devolucion" and e["formato"] == "ocr" and e["caso_dificil"] is None
            and monto_con_o(_linea(d["texto"], "Monto")))


@cache
def elegir_ejemplos() -> dict[str, list[dict]]:
    """{"factura": [doc], "devolucion": [doc]}: el primero que sirve de cada tipo, con SEMILLA_EJEMPLOS."""
    documentos = construir_documentos(SEMILLA_EJEMPLOS)
    ejemplos = {
        "factura": [next(d for d in documentos if _sirve_factura(d))],
        "devolucion": [next(d for d in documentos if _sirve_devolucion(d))],
    }
    return ejemplos


def ejemplos_del_tipo(tipo: str) -> list[dict]:
    """Solo los de ese tipo: la herramienta del otro tipo no está en la llamada."""
    return elegir_ejemplos()[tipo]
