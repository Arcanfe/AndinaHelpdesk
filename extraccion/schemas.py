"""Herramientas de extracción (etapa 4.5, bitácora #62): una por tipo de documento.

Sus input_schema tienen exactamente los campos de la respuesta correcta de la 4.4 (lo revisa tests/test_extraccion.py).
Todos son obligatorios: un dato que no está en el documento se escribe como null de forma explícita, nunca se omite.
Con strict: true, la API garantiza que la entrada cumpla el schema; así la medición cuenta errores de lectura, no de
formato. Sin API: este módulo no llama a Claude.
"""

from .generar_documentos import CATEGORIAS_FACTURA, MOTIVOS_DEVOLUCION

# Los únicos campos que pueden quedar en null (si el documento no los trae, o si no aplica el detalle de "otro").
NULOS_FACTURA = ("nit_proveedor", "numero_factura", "fecha_vencimiento", "iva", "categoria_detalle")
NULOS_DEVOLUCION = ("email", "numero_pedido", "motivo_detalle", "monto_solicitado")


def _campo(tipo: str, descripcion: str, *, nulo: bool = False, **extra) -> dict:
    base = {"type": tipo, **extra}
    if not nulo:
        return {**base, "description": descripcion}
    return {"anyOf": [base, {"type": "null"}], "description": descripcion + " null si el documento no lo trae."}


def _objeto(propiedades: dict) -> dict:
    return {
        "type": "object",
        "properties": propiedades,
        "required": list(propiedades),
        "additionalProperties": False,
    }


def _texto(descripcion: str, *, nulo: bool = False) -> dict:
    return _campo("string", descripcion, nulo=nulo)


def _fecha(descripcion: str, *, nulo: bool = False) -> dict:
    return _campo("string", descripcion + " En formato AAAA-MM-DD.", nulo=nulo, format="date")


def _pesos(descripcion: str, *, nulo: bool = False) -> dict:
    return _campo("integer", descripcion + " En pesos colombianos enteros, sin símbolos, puntos ni centavos.", nulo=nulo)


LINEA_FACTURA = _objeto({
    "descripcion": _texto("Descripción del producto o servicio, como aparece en la línea."),
    "cantidad": _campo("integer", "Cantidad de la línea."),
    "precio_unitario": _pesos("Precio de una unidad."),
    "subtotal": _pesos("Valor de la línea, tal como está escrito."),
})

HERRAMIENTA_FACTURA = {
    "name": "registrar_factura",
    "description": (
        "Registra los datos de una factura de un proveedor, tal como aparecen en el documento. Los montos se copian "
        "como están escritos, aunque no cuadren: no se corrigen ni se recalculan."
    ),
    "strict": True,
    "input_schema": _objeto({
        "proveedor": _texto("Nombre del proveedor que emite la factura."),
        "nit_proveedor": _texto("NIT del proveedor, como está escrito.", nulo=True),
        "numero_factura": _texto("Número o código de la factura.", nulo=True),
        "fecha_emision": _fecha("Fecha de emisión de la factura."),
        "fecha_vencimiento": _fecha("Fecha de vencimiento o fecha límite de pago.", nulo=True),
        "lineas": {
            "type": "array",
            "description": "Una entrada por línea de la factura, en el mismo orden del documento.",
            "items": LINEA_FACTURA,
        },
        "subtotal": _pesos("Subtotal escrito en la factura (antes del IVA)."),
        "iva": _pesos("Valor del IVA escrito en la factura.", nulo=True),
        "total": _pesos("Total a pagar escrito en la factura, aunque no coincida con la suma de las líneas."),
        "categoria": {
            "type": "string",
            "enum": list(CATEGORIAS_FACTURA),
            "description": "Categoría de lo que se compra. 'otro' solo si no corresponde a ninguna de las demás.",
        },
        "categoria_detalle": {
            "anyOf": [{"type": "string"}, {"type": "null"}],
            "description": "Solo con categoría 'otro': qué se compra, con las palabras del documento. Con otra, null.",
        },
    }),
}

PRODUCTO_DEVOLUCION = _objeto({
    "producto": _texto("Nombre del producto que se quiere devolver."),
    "cantidad": _campo("integer", "Cantidad que se quiere devolver."),
})

HERRAMIENTA_DEVOLUCION = {
    "name": "registrar_devolucion",
    "description": "Registra los datos de una solicitud de devolución de un cliente, tal como aparecen en el documento.",
    "strict": True,
    "input_schema": _objeto({
        "cliente_nombre": _texto("Nombre del cliente que pide la devolución."),
        "email": _texto("Correo electrónico del cliente.", nulo=True),
        "numero_pedido": _texto("Número del pedido (con el formato PED- seguido de cuatro dígitos).", nulo=True),
        "fecha_solicitud": _fecha("Fecha de la solicitud."),
        "productos": {
            "type": "array",
            "description": "Una entrada por producto que se quiere devolver, en el mismo orden del documento.",
            "items": PRODUCTO_DEVOLUCION,
        },
        "motivo": {
            "type": "string",
            "enum": list(MOTIVOS_DEVOLUCION),
            "description": (
                "Motivo de la devolución: defectuoso (no funciona bien), llego_danado (se dañó en el envío), "
                "no_es_lo_pedido (llegó otro producto o modelo), llego_tarde (llegó después de lo prometido), "
                "ya_no_lo_quiere (se arrepintió o ya no lo necesita). 'otro' solo si no es ninguno de esos."
            ),
        },
        "motivo_detalle": {
            "anyOf": [{"type": "string"}, {"type": "null"}],
            "description": "Solo con motivo 'otro': el motivo con las palabras del documento. Con otro motivo, null.",
        },
        "monto_solicitado": _pesos("Monto que el cliente pide que se le reembolse.", nulo=True),
    }),
}

HERRAMIENTAS_POR_TIPO = {"factura": HERRAMIENTA_FACTURA, "devolucion": HERRAMIENTA_DEVOLUCION}
NULOS_POR_TIPO = {"factura": NULOS_FACTURA, "devolucion": NULOS_DEVOLUCION}
