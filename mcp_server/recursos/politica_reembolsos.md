# Política de reembolsos

Estas reglas las aplica el sistema cada vez que se pide un reembolso; este texto las describe.
Los montos están en pesos colombianos (COP).

## Cuándo se puede reembolsar

1. **Solo pedidos entregados.** El pedido debe estar en estado `entregado`. Un pedido pendiente, pagado, enviado,
   cancelado o devuelto no se puede reembolsar.
2. **Dentro de los 30 días siguientes a la entrega.** Se cuenta desde la fecha real de entrega del pedido. El día 30
   todavía se puede pedir; desde el día siguiente, no. Si el pedido no tiene fecha de entrega registrada, no se
   puede reembolsar por este canal.
3. **Nunca más del total del pedido.** La suma de todos los reembolsos de un pedido, contando los que ya se hicieron,
   no puede superar el total del pedido.
4. **Solo el valor de los productos retornables.** La suma de todos los reembolsos de un pedido no puede superar el
   valor de sus productos retornables. Los productos no retornables (por ejemplo, personalizados o de higiene
   personal) no se reembolsan por este canal, **aunque lleguen defectuosos**. En el detalle del pedido se indica si
   cada producto es retornable.
5. **Límite sin supervisor: 800.000 COP por pedido.** Si con el nuevo reembolso lo acumulado en el pedido pasa de
   800.000 COP, el reembolso requiere aprobación de un supervisor y **no se puede procesar por este canal**.
   Sí se puede pedir un monto menor que no supere ese límite.

## Qué se necesita para pedirlo

- El **número del pedido** (por ejemplo, `PED-0001`).
- El **monto**: mayor que cero y en pesos enteros, sin centavos.
- El **motivo** del reembolso. Es obligatorio.

## Qué pasa después

- Si el reembolso cumple las reglas, queda registrado con su monto, motivo y fecha.
- Si el reembolso requiere aprobación de un supervisor, o la política no cubre el caso (por ejemplo, un producto no
  retornable que llegó defectuoso), el caso se puede escalar a una persona del equipo con un ticket.
- Si alguna regla lo impide, no se registra nada y se informa el motivo. Cuando aplica, el mensaje indica cuánto ya
  se reembolsó y cuánto todavía se puede reembolsar.
- Registrar un reembolso **no cambia el estado del pedido**. El detalle del pedido muestra si tiene reembolsos
  (ninguno, parcial o total), cuánto se puede reembolsar todavía por este canal (con todas estas reglas aplicadas)
  y la fecha límite para pedirlo. Si no se puede reembolsar nada, indica cuál regla lo impide: no entregado, fuera
  de plazo, productos no retornables, total ya reembolsado o límite sin supervisor alcanzado.
