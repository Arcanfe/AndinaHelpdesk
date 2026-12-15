# Política de reembolsos

Estas reglas las aplica el sistema cada vez que se pide un reembolso; este texto las describe.
Los montos están en pesos colombianos (COP).

## Cuándo se puede reembolsar

1. **Solo pedidos entregados.** El pedido debe estar en estado `entregado`. Un pedido pendiente, pagado, enviado,
   cancelado o devuelto no se puede reembolsar.
2. **Nunca más del total del pedido.** La suma de todos los reembolsos de un pedido, contando los que ya se hicieron,
   no puede superar el total del pedido.
3. **Límite sin supervisor: 800.000 COP por pedido.** Si con el nuevo reembolso lo acumulado en el pedido pasa de
   800.000 COP, el reembolso requiere aprobación de un supervisor y **no se puede procesar por este canal**.
   Sí se puede pedir un monto menor que no supere ese límite.

## Qué se necesita para pedirlo

- El **número del pedido** (por ejemplo, `PED-0001`).
- El **monto**: mayor que cero y en pesos enteros, sin centavos.
- El **motivo** del reembolso. Es obligatorio.

## Qué pasa después

- Si el reembolso cumple las reglas, queda registrado con su monto, motivo y fecha.
- Si alguna regla lo impide, no se registra nada y se informa el motivo. Cuando aplica, el mensaje indica cuánto ya
  se reembolsó y cuánto todavía se puede reembolsar.
- Registrar un reembolso **no cambia el estado del pedido**.
