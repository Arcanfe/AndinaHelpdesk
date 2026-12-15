"""Demo manual (Fase 0): consulta de pedidos sin IA."""

from pedidos import consultar_pedidos, obtener_pedido


def mostrar(titulo, pedidos):
    print(f"\n== {titulo} ({len(pedidos)}) ==")
    for p in pedidos:
        print(
            f"{p.numero} | {p.fecha} | {p.cliente.nombre:<15} | "
            f"{p.estado.value:<10} | ${p.total:,.0f}"
        )


if __name__ == "__main__":
    mostrar("Todos los pedidos", consultar_pedidos())
    mostrar("Cliente da su email", consultar_pedidos(texto="ana.gomez@example.com"))
    mostrar("Cliente da su teléfono", consultar_pedidos(texto="310 444"))
    mostrar("Pedidos enviados", consultar_pedidos(estado="enviado"))

    p = obtener_pedido("ped-0002")
    print(f"\n== Detalle {p.numero} ==")
    print(f"Cliente: {p.cliente.nombre} <{p.cliente.email}>")
    print(f"Estado: {p.estado.value} | Guía: {p.numero_guia} | Entrega estimada: {p.fecha_entrega_estimada}")
    print(f"Entregado: {p.fecha_entrega or 'todavía no'}")
    print(f"Envío: {p.direccion_envio} | Pago: {p.metodo_pago}")
    for item in p.items:
        nota = "" if item.es_retornable else " (no retornable)"
        print(f"  - {item.cantidad} x {item.producto} = ${item.subtotal:,.0f}{nota}")
