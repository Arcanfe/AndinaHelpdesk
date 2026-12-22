"""Crea andina.db y la llena con datos de prueba.

Uso:  python scripts/seed.py

ATENCIÓN: borra todo lo que haya en la base (incluidos los reembolsos hechos desde el chat)
y la deja en su estado inicial. Es solo para datos de prueba.

Las fechas son relativas a "hoy" (etapa 4.0, bitácora #54): están escritas para FECHA_REFERENCIA y sembrar() las
desplaza todas los mismos días que separan "hoy" de esa referencia. Así los plazos y retrasos no envejecen.
"""

import sqlite3
import sys
from contextlib import closing
from dataclasses import fields, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))  # Permite importar los paquetes del proyecto desde scripts/

import config  # noqa: E402
from base_datos import a_pesos  # noqa: E402
from pedidos import (  # noqa: E402
    Cliente,
    EstadoPedido,
    ItemPedido,
    Pedido,
    Reembolso,
    RepositorioPedidosEnMemoria,
)

# De hijas a padres. intentos_verificacion (4.2) no tiene llaves foráneas y empieza vacía. Las de documentos extraídos
# (4.8) las llena el pipeline de extracción (python -m extraccion.lote); el seed solo las deja vacías.
TABLAS = ("lineas_factura_extraida", "facturas_extraidas", "productos_devolucion_extraida", "devoluciones_extraidas",
          "intentos_verificacion", "tickets", "reembolsos", "items_pedido", "pedidos", "productos", "clientes")

# "Hoy" para el que están escritas todas las fechas de este archivo y de pedidos/repositorio.py. Es la misma fecha de
# las pruebas (HOY_PRUEBAS): sembrar con hoy=FECHA_REFERENCIA deja los datos exactamente como están escritos.
FECHA_REFERENCIA = date(2026, 12, 16)

# --- Casos difíciles ----------------------------------------------------------
# PED-0001 a PED-0005 vienen de los datos en memoria. PED-0002 ya cubre "enviado con entrega vencida".
# PED-0009 y PED-0010 preparan las reglas de devolución de la Fase 3 (productos no retornables y plazo).

PEDIDOS_EN_MEMORIA = RepositorioPedidosEnMemoria().obtener_todos()
lucia = next(p.cliente for p in PEDIDOS_EN_MEMORIA if p.cliente.email == "lucia.m@example.com")
ana_homonima = Cliente(4, "Ana Gómez", "ana.gomez.r@example.com", "+57 320 777 8899")
diego = Cliente(5, "Diego Torres", "diego.torres@example.com", "+57 315 222 3344")
marta = Cliente(6, "Marta Salazar", "marta.salazar@example.com", "+57 301 999 0011")
sin_pedidos = Cliente(7, "Julián Peña", "julian.pena@example.com", "+57 318 555 6677")
sofia = Cliente(8, "Sofía Rincón", "sofia.rincon@example.com", "+57 316 888 1122")  # Cancelaciones (4.3a, #58)

PEDIDOS_DIFICILES = [
    # Homónima: buscar "Ana Gómez" devuelve pedidos de dos personas distintas.
    Pedido(
        numero="PED-0006",
        cliente=ana_homonima,
        fecha=date(2026, 12, 1),
        estado=EstadoPedido.ENTREGADO,
        items=(ItemPedido("Lámpara de escritorio", 1, Decimal("120000")),),
        metodo_pago="PSE",
        pagado=True,
        direccion_envio="Calle 72 #50-18, Barranquilla",
        numero_guia="GUIA-990011",
        fecha_entrega_estimada=date(2026, 12, 5),
        fecha_entrega=date(2026, 12, 4),
    ),
    # Justo en el límite: 800.000 se puede reembolsar completo sin supervisor.
    Pedido(
        numero="PED-0007",
        cliente=diego,
        fecha=date(2026, 11, 25),
        estado=EstadoPedido.ENTREGADO,
        items=(ItemPedido("Impresora multifuncional", 1, Decimal("800000")),),
        metodo_pago="Tarjeta de crédito",
        pagado=True,
        direccion_envio="Cra 27 #36-14, Bucaramanga",
        numero_guia="GUIA-334455",
        fecha_entrega_estimada=date(2026, 11, 30),
        fecha_entrega=date(2026, 11, 30),
    ),
    # Con reembolso parcial previo de 500.000: quedan 400.000, pero solo 300.000 sin supervisor.
    Pedido(
        numero="PED-0008",
        cliente=marta,
        fecha=date(2026, 11, 15),
        estado=EstadoPedido.ENTREGADO,
        items=(
            ItemPedido("Tableta digitalizadora", 1, Decimal("500000")),
            ItemPedido("Audífonos inalámbricos", 2, Decimal("200000")),
        ),
        metodo_pago="Tarjeta de crédito",
        pagado=True,
        direccion_envio="Calle 10 #5-51, Cali",
        numero_guia="GUIA-667788",
        fecha_entrega_estimada=date(2026, 11, 20),
        fecha_entrega=date(2026, 11, 19),
    ),
    # Mixto: dos productos no retornables (personalizado e higiene) y uno retornable.
    Pedido(
        numero="PED-0009",
        cliente=lucia,
        fecha=date(2026, 12, 5),
        estado=EstadoPedido.ENTREGADO,
        items=(
            ItemPedido("Funda de celular personalizada", 1, Decimal("60000"), es_retornable=False),
            ItemPedido("Audífonos in-ear", 1, Decimal("150000"), es_retornable=False),
            ItemPedido("Cargador rápido USB-C", 1, Decimal("90000")),
        ),
        metodo_pago="PSE",
        pagado=True,
        direccion_envio="Av. 6N #15-40, Cali",
        numero_guia="GUIA-212121",
        fecha_entrega_estimada=date(2026, 12, 9),
        fecha_entrega=date(2026, 12, 9),
    ),
    # Entregado hace 45 días: servirá para la regla de plazo de devolución (Fase 3).
    Pedido(
        numero="PED-0010",
        cliente=diego,
        fecha=date(2026, 10, 24),
        estado=EstadoPedido.ENTREGADO,
        items=(ItemPedido("Parlante bluetooth", 1, Decimal("280000")),),
        metodo_pago="Tarjeta de crédito",
        pagado=True,
        direccion_envio="Cra 27 #36-14, Bucaramanga",
        numero_guia="GUIA-565656",
        fecha_entrega_estimada=date(2026, 10, 29),
        fecha_entrega=date(2026, 10, 30),
    ),
    # Pagado y sin enviar (4.3a): se cancela con reembolso del total, incluido el producto no retornable, porque a la
    # cancelación no se le aplican ni el plazo ni la regla de retornables (bitácora #53 y #58).
    Pedido(
        numero="PED-0011",
        cliente=sofia,
        fecha=date(2026, 12, 14),
        estado=EstadoPedido.PAGADO,
        items=(
            ItemPedido("Audífonos in-ear", 1, Decimal("150000"), es_retornable=False),
            ItemPedido("Mochila para portátil", 1, Decimal("300000")),
        ),
        metodo_pago="Tarjeta de crédito",
        pagado=True,
        direccion_envio="Calle 19 #4-20, Pereira",
        fecha_entrega_estimada=date(2026, 12, 19),
    ),
    # Pagado y sin enviar, pero 950.000 supera el límite sin supervisor: cancelarlo exige escalar (supera_autoridad).
    Pedido(
        numero="PED-0012",
        cliente=sofia,
        fecha=date(2026, 12, 15),
        estado=EstadoPedido.PAGADO,
        items=(ItemPedido("Televisor 50\"", 1, Decimal("950000")),),
        metodo_pago="PSE",
        pagado=True,
        direccion_envio="Calle 19 #4-20, Pereira",
        fecha_entrega_estimada=date(2026, 12, 20),
    ),
]

REEMBOLSOS = [
    Reembolso("PED-0008", Decimal("500000"), "La tableta llegó con la pantalla rota", datetime(2026, 11, 22, 10, 30)),
]

# (cliente_id, pedido, categoría, estado, descripción, fecha). Las columnas de la etapa 3.5 (identidad_verificada,
# contacto_declarado, handoff) toman su valor por defecto: tickets de clientes verificados, sin handoff.
TICKETS = [
    (2, "PED-0002", "envio", "abierto", "El monitor no ha llegado y la fecha estimada ya pasó.", date(2026, 12, 8)),
    (
        2, "PED-0005", "reembolso", "escalado", "Pide 1.500.000 por una silla dañada; supera el límite.",
        date(2026, 12, 2),
    ),
    (6, "PED-0008", "reembolso", "resuelto", "Tableta con pantalla rota; se reembolsaron 500.000.", date(2026, 11, 22)),
]


def _desplazar(objeto, delta: timedelta):
    """Copia del dataclass con cada campo date o datetime movido `delta` días (datetime es subclase de date).

    Es genérico a propósito: si un modelo gana un campo de fecha, también se desplaza sin tocar este archivo.
    """
    cambios = {f.name: valor + delta for f in fields(objeto) if isinstance(valor := getattr(objeto, f.name), date)}
    return replace(objeto, **cambios)


# "pagado" (bitácora #60) es un dato de cada pedido, no se deduce del estado ni del método de pago. Aun así, para los
# estados que lo dicen, debe coincidir: pendiente = 0; pagado, enviado y entregado = 1. Un cancelado (o devuelto) puede
# ser cualquiera de los dos, según el caso: por eso se escribe en cada pedido y no se calcula aquí.
PAGADO_SEGUN_ESTADO = {
    EstadoPedido.PENDIENTE: False,
    EstadoPedido.PAGADO: True,
    EstadoPedido.ENVIADO: True,
    EstadoPedido.ENTREGADO: True,
}


def _comprobar_pagado(pedidos: list[Pedido]) -> None:
    """Detiene el seed si un pedido tiene un `pagado` que contradice su estado (un error al escribir los datos)."""
    for p in pedidos:
        esperado = PAGADO_SEGUN_ESTADO.get(p.estado)
        if esperado is not None and p.pagado != esperado:
            raise ValueError(f"{p.numero} está '{p.estado.value}' y debe tener pagado={esperado}, no {p.pagado}.")


def sembrar(ruta: Path, *, hoy: date | None = None) -> None:
    """Borra el contenido de la base y la vuelve a crear con los datos de prueba.

    `hoy`: día al que se ajustan las fechas (por defecto, la fecha real). Las pruebas y las evaluaciones pasan
    HOY_PRUEBAS, que es FECHA_REFERENCIA, así que sus datos no cambian.
    """
    hoy = hoy or date.today()
    delta = hoy - FECHA_REFERENCIA
    pedidos = [_desplazar(p, delta) for p in PEDIDOS_EN_MEMORIA + PEDIDOS_DIFICILES]
    _comprobar_pagado(pedidos)
    reembolsos = [_desplazar(r, delta) for r in REEMBOLSOS]
    tickets = [(*t[:-1], (t[-1] + delta).isoformat()) for t in TICKETS]
    clientes = {p.cliente.id: p.cliente for p in pedidos} | {sin_pedidos.id: sin_pedidos}
    catalogo = {i.producto: (i.precio_unitario, i.es_retornable) for p in pedidos for i in p.items}
    productos = {nombre: (id_, *datos) for id_, (nombre, datos) in enumerate(catalogo.items(), start=1)}

    with closing(sqlite3.connect(ruta)) as con:
        con.executescript("".join(f"DROP TABLE IF EXISTS {t};" for t in TABLAS))
        con.executescript((RAIZ / "base_datos" / "esquema.sql").read_text(encoding="utf-8"))
        con.execute("PRAGMA foreign_keys = ON")
        with con:
            con.executemany(
                "INSERT INTO clientes (id, nombre, email, telefono) VALUES (?, ?, ?, ?)",
                [(c.id, c.nombre, c.email, c.telefono) for c in clientes.values()],
            )
            con.executemany(
                "INSERT INTO productos (id, nombre, precio, es_retornable) VALUES (?, ?, ?, ?)",
                [
                    (id_, nombre, a_pesos(precio), int(es_retornable))
                    for nombre, (id_, precio, es_retornable) in productos.items()
                ],
            )
            con.executemany(
                "INSERT INTO pedidos (numero, cliente_id, fecha, estado, metodo_pago, pagado, direccion_envio, "
                "numero_guia, fecha_entrega_estimada, fecha_entrega) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        p.numero,
                        p.cliente.id,
                        p.fecha.isoformat(),
                        p.estado.value,
                        p.metodo_pago,
                        int(p.pagado),
                        p.direccion_envio,
                        p.numero_guia,
                        p.fecha_entrega_estimada.isoformat() if p.fecha_entrega_estimada else None,
                        p.fecha_entrega.isoformat() if p.fecha_entrega else None,
                    )
                    for p in pedidos
                ],
            )
            con.executemany(
                "INSERT INTO items_pedido (pedido_numero, producto_id, cantidad, precio_unitario) VALUES (?, ?, ?, ?)",
                [
                    (p.numero, productos[i.producto][0], i.cantidad, a_pesos(i.precio_unitario))
                    for p in pedidos
                    for i in p.items
                ],
            )
            con.executemany(
                "INSERT INTO reembolsos (pedido_numero, monto, motivo, fecha) VALUES (?, ?, ?, ?)",
                [(r.numero_pedido, a_pesos(r.monto), r.motivo, r.fecha.isoformat()) for r in reembolsos],
            )
            con.executemany(
                "INSERT INTO tickets (cliente_id, pedido_numero, categoria, estado, descripcion, fecha) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                tickets,
            )
        print(f"Base de datos lista: {ruta}")
        print(f"  Fechas relativas a hoy = {hoy.isoformat()} (desplazadas {delta.days} días desde {FECHA_REFERENCIA})")
        for tabla in reversed(TABLAS):
            cantidad = con.execute(f"SELECT COUNT(*) FROM {tabla}").fetchone()[0]
            print(f"  {tabla:<29} {cantidad}")


if __name__ == "__main__":
    sembrar(config.RUTA_BD)
