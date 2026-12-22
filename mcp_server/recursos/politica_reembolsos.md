# Política de reembolsos

Estas reglas las aplica el sistema cada vez que se pide un reembolso o se cancela un pedido; este texto las describe.
Los montos están en pesos colombianos (COP).

## Cuándo se puede reembolsar

1. **Solo pedidos entregados, o cancelados que ya pagaste.** El pedido debe estar en estado `entregado`, o
   `cancelado` y ya pagado (ver "Pedidos cancelados que ya pagaste"). Un pedido pendiente, pagado, enviado o devuelto no
   se puede reembolsar con una solicitud de reembolso. Un pedido pendiente o pagado sí se puede **cancelar** (ver
   "Cancelaciones"). Las reglas 2 y 4 son solo para pedidos entregados.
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

## Cancelaciones

1. **Solo antes del envío.** Se pueden cancelar los pedidos en estado `pendiente` o `pagado`. Un pedido enviado,
   entregado o devuelto ya no se puede cancelar, y uno cancelado no se cancela otra vez.
2. **Si ya pagaste, se te reembolsa el total.** Cancelar un pedido `pagado` registra a la vez un reembolso del total
   del pedido. Un pedido `pendiente` no tiene pago que reembolsar.
3. **Sin plazo ni regla de productos retornables.** A ese reembolso no se le aplican el plazo de 30 días ni la regla de
   productos no retornables: se reembolsa el total, incluidos los productos personalizados o de higiene personal.
4. **Con el límite sin supervisor.** Si el reembolso de la cancelación hace que lo acumulado en el pedido pase de
   800.000 COP, la cancelación requiere aprobación de un supervisor: **no se cancela por este canal** y el caso se
   escala a una persona del equipo.
5. **Se confirma antes.** Antes de cancelar se te muestra el pedido y, si aplica, el monto que se reembolsará, y la
   cancelación solo se hace si la confirmas. Se cancela el pedido y se registra el reembolso, o no se hace ninguna de
   las dos cosas.

## Pedidos cancelados que ya pagaste

1. **Se te reembolsa hasta el total.** Si tu pedido quedó cancelado y ya lo habías pagado, se puede reembolsar hasta
   el total del pedido, menos lo que ya se haya reembolsado. Si la cancelación ya registró el reembolso del total, no
   queda nada por reembolsar.
2. **Sin plazo ni regla de productos retornables.** No se aplican el plazo de 30 días ni la regla de los productos
   no retornables.
3. **Con el límite sin supervisor.** Si lo acumulado en el pedido pasa de 800.000 COP, el reembolso requiere aprobación
   de un supervisor y el caso se escala a una persona del equipo. Sí se puede pedir un monto menor que no supere el
   límite.
4. **Solo si el pago se recibió.** Cuenta lo que la tienda registró como pagado, no el medio de pago que elegiste. Si
   el pedido se canceló antes de pagarse (por ejemplo, uno contraentrega o un pago con tarjeta que todavía no se había
   hecho), no hubo pago y no hay nada que reembolsar.

## Por qué existen estas reglas

- **Plazo de 30 días desde la entrega.** Es tiempo suficiente para revisar el producto y darte cuenta si tiene un
  problema. Después, ya no es posible saber si el daño venía del envío o del uso, y el producto pierde las condiciones
  para volver a la tienda.
- **Productos no retornables.** Son de dos tipos:
  - **De uso personal o higiene**, por ejemplo los audífonos que se usan dentro del oído (in-ear). Una vez abiertos o
    usados, no se pueden entregar a otra persona con garantía de higiene. Por tu salud y la de los demás clientes, no
    se reciben de vuelta.
  - **Personalizados**, por ejemplo una funda con tu nombre o tu diseño. Se hicieron solo para ti y nadie más los
    puede usar.
- **Límite que requiere un supervisor.** Los reembolsos grandes los revisa una persona del equipo antes de aprobarlos,
  para cuidar tu dinero y el de la tienda de errores o fraudes. No quiere decir que se niegue: el caso pasa a esa
  persona.
- **Cancelaciones solo antes del envío.** Mientras el pedido no ha salido, se puede detener sin costo para nadie. Un
  pedido enviado ya va en camino y no se puede detener: cuando llegue, aplica la política de reembolsos.
- **Reembolso del total al cancelar, sin plazo ni regla de retornables.** El producto nunca llegó a tus manos: no hubo
  uso, no hay riesgo de higiene ni una entrega desde la cual contar un plazo. Por eso se devuelve todo lo que pagaste.
- **Reembolso de un pedido cancelado que ya pagaste.** Si el pedido se canceló, el producto nunca te llegó: el dinero
  que pagaste es tuyo, sin importar el tiempo que haya pasado ni el tipo de producto. Por eso se te devuelve todo, sin
  plazo ni regla de retornables. Si el pedido se canceló antes de pagarse, nunca hubo pago y no hay nada que devolver:
  por eso cuenta el pago registrado, no el medio de pago elegido.
- **El límite sin supervisor también aplica al cancelar.** Un reembolso grande lo revisa una persona, venga de una
  devolución o de una cancelación: es la misma protección para tu dinero y el de la tienda.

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
