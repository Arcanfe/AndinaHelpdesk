"""Validación de significado de lo extraído (etapa 4.7, bitácora #65). Puro: sin API ni archivos.

El schema estricto (4.5) garantiza la forma: tipos, campos y enums. Aquí se revisa que los datos tengan sentido entre sí
(las cuentas de la factura cuadran, las fechas están en orden, los códigos tienen su formato). Cada falla es un mensaje
concreto con los números, para que el reintento sepa qué releer.

Un campo en null no se valida: puede faltar en el documento, y eso lo mide la comparación con la respuesta correcta.
La validación no sabe cuál es el valor correcto: solo detecta lo que se puede revisar con aritmética o formato. Un dato
mal leído pero verosímil (un nombre con ruido, una fecha posible) pasa.
"""

import re
from datetime import date

FORMATO_NIT = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d")
FORMATO_PEDIDO = re.compile(r"PED-\d{4}")


def pesos(valor: int) -> str:
    """228100 -> '228.100' (como se escriben los montos en Colombia)."""
    return f"{valor:,}".replace(",", ".")


def _fecha(texto: str) -> date | None:
    try:
        return date.fromisoformat(texto)
    except (TypeError, ValueError):
        return None


def validar_factura(f: dict) -> list[str]:
    fallas = []
    lineas = f.get("lineas") or []
    for n, linea in enumerate(lineas, start=1):
        cantidad, precio, subtotal = linea["cantidad"], linea["precio_unitario"], linea["subtotal"]
        if cantidad * precio != subtotal:
            fallas.append(
                f"Línea {n} ({linea['descripcion']}): {cantidad} × {pesos(precio)} = {pesos(cantidad * precio)}; "
                f"el subtotal extraído de la línea es {pesos(subtotal)}."
            )
    suma = sum(linea["subtotal"] for linea in lineas)
    if suma != f["subtotal"]:
        fallas.append(f"Las líneas suman {pesos(suma)}; el subtotal extraído es {pesos(f['subtotal'])}.")
    if f["iva"] is not None and f["subtotal"] + f["iva"] != f["total"]:
        fallas.append(
            f"Subtotal {pesos(f['subtotal'])} + IVA {pesos(f['iva'])} = {pesos(f['subtotal'] + f['iva'])}; "
            f"el total extraído es {pesos(f['total'])}."
        )
    emision, vencimiento = _fecha(f["fecha_emision"]), _fecha(f["fecha_vencimiento"])
    if f["fecha_vencimiento"] is not None and emision and vencimiento and vencimiento < emision:
        fallas.append(
            f"El vencimiento ({f['fecha_vencimiento']}) es anterior a la emisión ({f['fecha_emision']})."
        )
    if f["nit_proveedor"] is not None and not FORMATO_NIT.fullmatch(f["nit_proveedor"]):
        fallas.append(f"El NIT extraído {f['nit_proveedor']!r} no tiene el formato 000.000.000-0.")
    return fallas


def validar_devolucion(d: dict, *, hoy: date) -> list[str]:
    fallas = []
    if d["numero_pedido"] is not None and not FORMATO_PEDIDO.fullmatch(d["numero_pedido"]):
        fallas.append(f"El número de pedido extraído {d['numero_pedido']!r} no tiene el formato PED-0000.")
    solicitud = _fecha(d["fecha_solicitud"])
    if solicitud and solicitud > hoy:
        fallas.append(
            f"La fecha de la solicitud extraída ({d['fecha_solicitud']}) es posterior a hoy ({hoy.isoformat()})."
        )
    return fallas


def validar(tipo: str, extraccion: dict, *, hoy: date) -> list[str]:
    """Las fallas de significado de una extracción; [] si es válida. "hoy" es obligatorio (inyectado, como en la app)."""
    if tipo == "factura":
        return validar_factura(extraccion)
    if tipo == "devolucion":
        return validar_devolucion(extraccion, hoy=hoy)
    raise ValueError(f"Tipo desconocido: {tipo!r}")
