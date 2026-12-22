"""Guardado de los documentos extraídos en la base (etapa 4.8, bitácora #66).

Una fila por documento (documento_id): procesarlo otra vez la actualiza y reemplaza sus líneas o productos, en una sola
transacción, así que nunca se duplica. Guarda lo que dice el documento y el estado final de la 4.7, con sus fallas.
La conexión se abre con base_datos.conectar() (claves foráneas activas) y los valores van siempre con parámetros "?".
"""

import json
import sqlite3
from datetime import datetime

CAMPOS_FACTURA = ("proveedor", "nit_proveedor", "numero_factura", "fecha_emision", "fecha_vencimiento", "subtotal",
                  "iva", "total", "categoria", "categoria_detalle")
CAMPOS_LINEA = ("descripcion", "cantidad", "precio_unitario", "subtotal")
CAMPOS_DEVOLUCION = ("cliente_nombre", "email", "numero_pedido", "fecha_solicitud", "motivo", "motivo_detalle",
                     "monto_solicitado")
CAMPOS_PRODUCTO = ("producto", "cantidad")

# tipo -> (tabla principal, campos, tabla hija, campos de la hija, lista en la extracción)
_TABLAS = {
    "factura": ("facturas_extraidas", CAMPOS_FACTURA, "lineas_factura_extraida", CAMPOS_LINEA, "lineas"),
    "devolucion": ("devoluciones_extraidas", CAMPOS_DEVOLUCION, "productos_devolucion_extraida", CAMPOS_PRODUCTO,
                   "productos"),
}
_CONTROL = ("documento_id", "estado", "fallas", "fecha_procesamiento", "lote_id")


def guardar_resultado(con: sqlite3.Connection, entrada: dict, resultado: dict, *, lote_id: str | None,
                      ahora: datetime) -> None:
    """Inserta o actualiza el documento y reemplaza sus líneas o productos. Todo o nada (un SAVEPOINT por documento)."""
    tabla, campos, hija, campos_hija, lista = _TABLAS[entrada["tipo"]]
    extraccion = resultado["extraccion"] or {}
    columnas = (*_CONTROL, *campos)
    valores = (entrada["id"], resultado["estado"], json.dumps(resultado["fallas_finales"], ensure_ascii=False),
               ahora.isoformat(timespec="seconds"), lote_id, *(extraccion.get(c) for c in campos))
    # Los nombres de tablas y columnas salen de las constantes de este módulo, nunca de datos externos.
    actualizar = ", ".join(f"{c} = excluded.{c}" for c in columnas[1:])
    con.execute("SAVEPOINT guardar_documento")
    try:
        con.execute(
            f"INSERT INTO {tabla} ({', '.join(columnas)}) VALUES ({', '.join('?' * len(columnas))}) "
            f"ON CONFLICT (documento_id) DO UPDATE SET {actualizar}",
            valores,
        )
        con.execute(f"DELETE FROM {hija} WHERE documento_id = ?", (entrada["id"],))
        con.executemany(
            f"INSERT INTO {hija} (documento_id, posicion, {', '.join(campos_hija)}) "
            f"VALUES (?, ?, {', '.join('?' * len(campos_hija))})",
            [(entrada["id"], n, *(item[c] for c in campos_hija))
             for n, item in enumerate(extraccion.get(lista) or [], start=1)],
        )
    except Exception:
        con.execute("ROLLBACK TO guardar_documento")
        con.execute("RELEASE guardar_documento")
        raise
    con.execute("RELEASE guardar_documento")


def leer_resultado(con: sqlite3.Connection, tipo: str, documento_id: str) -> dict | None:
    """El documento guardado, con sus fallas como lista y sus líneas o productos en orden; None si no está."""
    tabla, campos, hija, campos_hija, lista = _TABLAS[tipo]
    fila = con.execute(f"SELECT * FROM {tabla} WHERE documento_id = ?", (documento_id,)).fetchone()
    if fila is None:
        return None
    documento = dict(fila)
    documento["fallas"] = json.loads(documento["fallas"])
    documento[lista] = [dict(f) for f in con.execute(
        f"SELECT {', '.join(campos_hija)} FROM {hija} WHERE documento_id = ? ORDER BY posicion", (documento_id,))]
    return documento


def contar_por_estado(con: sqlite3.Connection) -> dict[str, dict[str, int]]:
    """{tabla: {estado: filas}}: para revisar la base después de un lote, sin escribir nada."""
    return {
        tabla: {f["estado"]: f["n"] for f in con.execute(
            f"SELECT estado, COUNT(*) AS n FROM {tabla} GROUP BY estado ORDER BY estado")}
        for tabla, *_ in _TABLAS.values()
    }
