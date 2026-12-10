"""Herramientas que Claude puede usar durante el chat.

Cada herramienta expone una función de la aplicación. Para agregar una nueva:
  1. Escribir su definición (nombre, descripción, input_schema) en DEFINICIONES.
  2. Escribir la función que la ejecuta y registrarla en _EJECUTORES.
"""

import json
from datetime import date
from typing import Any, Callable

from pedidos import EstadoPedido, Pedido, consultar_pedidos, obtener_pedido

DEFINICIONES: list[dict[str, Any]] = [
    {
        "name": "buscar_pedidos",
        "description": (
            "Busca pedidos de la tienda y devuelve un resumen de cada uno "
            "(número, fecha, cliente, estado, total). Úsala cuando el agente da un dato "
            "del cliente (nombre, email, teléfono) o parte del número de pedido, o quiere "
            "listar pedidos por estado o por rango de fechas. Todos los filtros son opcionales "
            "y se combinan; sin filtros devuelve todos los pedidos."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "texto": {
                    "type": "string",
                    "description": "Dato a buscar (parcial, sin distinguir mayúsculas) en número de pedido, nombre, email o teléfono del cliente.",
                },
                "estado": {
                    "type": "string",
                    "enum": [e.value for e in EstadoPedido],
                    "description": "Estado del pedido.",
                },
                "desde": {"type": "string", "description": "Fecha inicial inclusiva, formato YYYY-MM-DD."},
                "hasta": {"type": "string", "description": "Fecha final inclusiva, formato YYYY-MM-DD."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "obtener_detalle_pedido",
        "description": (
            "Devuelve el detalle completo de un pedido: cliente y contacto, productos, total, "
            "método de pago, dirección de envío, número de guía y fecha de entrega estimada. "
            "Úsala cuando se conoce el número exacto del pedido (ej. PED-0002)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "numero": {"type": "string", "description": "Número del pedido, ej. PED-0002."},
            },
            "required": ["numero"],
            "additionalProperties": False,
        },
    },
]


class ErrorHerramienta(Exception):
    """Error que se le devuelve a Claude para que corrija la llamada o informe al agente."""


def ejecutar(nombre: str, entrada: dict[str, Any]) -> str:
    """Ejecuta la herramienta pedida por Claude y devuelve el resultado como texto JSON."""
    ejecutor = _EJECUTORES.get(nombre)
    if ejecutor is None:
        raise ErrorHerramienta(f"La herramienta '{nombre}' no existe.")
    resultado = ejecutor(**entrada)
    return json.dumps(resultado, ensure_ascii=False)


# --- Ejecutores ---------------------------------------------------------------


def _buscar_pedidos(texto=None, estado=None, desde=None, hasta=None) -> dict:
    pedidos = consultar_pedidos(
        texto=texto,
        estado=estado,
        desde=_fecha(desde, "desde"),
        hasta=_fecha(hasta, "hasta"),
    )
    return {"cantidad": len(pedidos), "pedidos": [_resumen(p) for p in pedidos]}


def _obtener_detalle_pedido(numero: str) -> dict:
    pedido = obtener_pedido(numero)
    if pedido is None:
        raise ErrorHerramienta(f"No existe un pedido con número '{numero}'.")
    return _detalle(pedido)


_EJECUTORES: dict[str, Callable[..., dict]] = {
    "buscar_pedidos": _buscar_pedidos,
    "obtener_detalle_pedido": _obtener_detalle_pedido,
}


# --- Conversión de modelos a datos simples (JSON) -----------------------------


def _fecha(valor: str | None, campo: str) -> date | None:
    if not valor:
        return None
    try:
        return date.fromisoformat(valor)
    except ValueError:
        raise ErrorHerramienta(f"'{campo}' debe tener formato YYYY-MM-DD; se recibió '{valor}'.")


def _resumen(p: Pedido) -> dict:
    return {
        "numero": p.numero,
        "fecha": p.fecha.isoformat(),
        "cliente": p.cliente.nombre,
        "estado": p.estado.value,
        "total": str(p.total),
    }


def _detalle(p: Pedido) -> dict:
    return {
        **_resumen(p),
        "cliente": {
            "nombre": p.cliente.nombre,
            "email": p.cliente.email,
            "telefono": p.cliente.telefono,
        },
        "items": [
            {
                "producto": i.producto,
                "cantidad": i.cantidad,
                "precio_unitario": str(i.precio_unitario),
                "subtotal": str(i.subtotal),
            }
            for i in p.items
        ],
        "metodo_pago": p.metodo_pago,
        "direccion_envio": p.direccion_envio,
        "numero_guia": p.numero_guia,
        "fecha_entrega_estimada": (
            p.fecha_entrega_estimada.isoformat() if p.fecha_entrega_estimada else None
        ),
    }
