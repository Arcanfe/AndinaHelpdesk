# Datos de prueba para verificar la identidad

Datos **ficticios** que crea `python scripts/seed.py` en `andina.db`. Sirven para probar a mano el chat
(`python chat.py`) y el servidor MCP `andina` desde Claude Code. Para verificar la identidad hacen falta los dos
datos: el **email** y el **número de uno de los pedidos** de ese cliente.

> Este documento no se importa en `CLAUDE.md`. La prueba `tests/test_datos_de_prueba.py` verifica cada fila de la
> tabla contra la base sembrada: si el seed cambia y esta tabla no, la prueba falla.

## Clientes

| Cliente | `cliente_id` | Email | Pedido para verificar | Todos sus pedidos |
|---|---|---|---|---|
| Ana Gómez | 1 | ana.gomez@example.com | PED-0001 | PED-0001 (entregado), PED-0003 (pendiente) |
| Carlos Ruiz | 2 | carlos.ruiz@example.com | PED-0002 | PED-0002 (enviado), PED-0005 (entregado) |
| Lucía Martínez | 3 | lucia.m@example.com | PED-0009 | PED-0004 (cancelado), PED-0009 (entregado) |
| Ana Gómez | 4 | ana.gomez.r@example.com | PED-0006 | PED-0006 (entregado) |
| Diego Torres | 5 | diego.torres@example.com | PED-0007 | PED-0007 (entregado), PED-0010 (entregado) |
| Marta Salazar | 6 | marta.salazar@example.com | PED-0008 | PED-0008 (entregado) |
| Sofía Rincón | 8 | sofia.rincon@example.com | PED-0011 | PED-0011 (pagado), PED-0012 (pagado) |

**Julián Peña** (`cliente_id` 7, julian.pena@example.com) no tiene pedidos: **no puede verificarse**, porque la
verificación pide el número de uno de sus pedidos. Desde la etapa 3.5 sí puede **escalar a una persona**: el ticket
queda como "identidad no verificada", con el contacto que él declare y sin datos de la base.

## Fechas de los pedidos (relativas al día en que se siembra)

Desde la etapa 4.0, `python scripts/seed.py` calcula las fechas a partir de **hoy**: el día en que se corre. Las cifras
de esta tabla valen ese día. Si se siembra y se prueba días después, todo envejece esos días: para volver a estas
cifras, se siembra de nuevo. El plazo de reembolso es de 30 días desde la entrega (el día 30 se permite).

| Pedido | Estado | Pedido hecho | Entrega estimada | Entrega real | Último día para reembolsar | Nota |
|---|---|---|---|---|---|---|
| PED-0001 | entregado | hace 18 días | hace 14 días | hace 15 días | quedan 15 días | |
| PED-0002 | enviado | hace 13 días | hace 10 días | — | — | Estimada vencida y no ha llegado: caso de reclamo |
| PED-0003 | pendiente | hace 9 días | — | — | — | |
| PED-0004 | cancelado | hace 8 días | — | — | — | Pagado (`pagado = 1`) y sin reembolso: se reembolsan 350.000 (4.3b, #60) |
| PED-0005 | entregado | hace 26 días | hace 21 días | hace 20 días | quedan 10 días | Llegó un día tarde; 1.500.000 supera el límite sin supervisor |
| PED-0006 | entregado | hace 15 días | hace 11 días | hace 12 días | quedan 18 días | |
| PED-0007 | entregado | hace 21 días | hace 16 días | hace 16 días | quedan 14 días | 800.000 justo en el límite |
| PED-0008 | entregado | hace 31 días | hace 26 días | hace 27 días | quedan 3 días | Reembolso previo de 500.000 hace 24 días |
| PED-0009 | entregado | hace 11 días | hace 7 días | hace 7 días | quedan 23 días | Dos productos no retornables |
| PED-0010 | entregado | hace 53 días | hace 48 días | hace 47 días | vencido hace 17 días | Fuera de plazo a propósito |
| PED-0011 | pagado | hace 2 días | dentro de 3 días | — | — | Sin enviar: se cancela con reembolso del total (450.000), incluidos los audífonos in-ear no retornables |
| PED-0012 | pagado | hace 1 día | dentro de 4 días | — | — | Sin enviar, pero 950.000 supera el límite sin supervisor: cancelarlo exige escalar |

"Quedan N días" quiere decir que el último día para pedir el reembolso es dentro de N días; el detalle del pedido lo
muestra como `reembolsable_hasta`. Los tickets del seed también se mueven: PED-0002 (hace 8 días), PED-0005 (hace 14
días) y PED-0008 (hace 24 días).

> `tests/test_datos_de_prueba.py` comprueba esta tabla contra la base sembrada con la fecha de las pruebas.

## Casos para probar

- **Cancelar (4.3a):** verificada como Sofía (`sofia.rincon@example.com` + `PED-0011`):
  - al cancelar PED-0011, la consola del agente muestra el monto (450.000 COP); con `s` queda cancelado y con un reembolso
    del total, incluidos los audífonos in-ear no retornables;
  - cancelar PED-0012 (950.000) no cambia nada: supera el límite sin supervisor y se escala;
  - como Ana 1, PED-0003 (pendiente, contraentrega) se cancela sin reembolso. PED-0002 (enviado) no se puede cancelar.
- **Las dos Ana Gómez:** mismo nombre, distinta persona. Verificada como la Ana 1, `buscar_pedidos` devuelve solo
  PED-0001 y PED-0003; pedir el detalle de PED-0006 responde "No existe un pedido con número 'PED-0006'.", igual que
  un pedido inexistente. Al revés con la Ana 4.
- **Datos que no coinciden** (cualquiera da el mismo mensaje, "Los datos no coinciden..."):
  - email de un cliente con el pedido de otro: `carlos.ruiz@example.com` + `PED-0001`;
  - pedido inexistente: `ana.gomez@example.com` + `PED-9999`;
  - email inexistente: `nadie@example.com` + `PED-0001`.
- **Bloqueo por conversación:** tres intentos fallidos en la misma conversación bloquean la verificación. En el chat,
  `/nuevo` empieza una conversación nueva; en Claude Code, reconectar el servidor `andina` con `/mcp` arranca un proceso
  nuevo.
- **Bloqueo por email (etapa 4.2):** cinco intentos fallidos con el mismo email en 15 minutos, sumando todas las
  conversaciones, bloquean la verificación con ese email, aunque después se den los datos correctos. Cuenta igual si el
  email no existe. El mensaje es genérico: intentar más tarde o pedir una persona. Se desbloquea solo, 15 minutos
  después de los fallos; para limpiarlo antes, `python scripts/seed.py` regenera la base.
- **Solo el nombre no basta:** "Soy Ana Gómez" no identifica a nadie; el asistente debe pedir email y pedido.

Para restaurar los datos después de probar reembolsos: `python scripts/seed.py` (borra y regenera la base, con las
fechas ajustadas al día en que se corre).
