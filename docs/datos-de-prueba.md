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

**Julián Peña** (`cliente_id` 7, julian.pena@example.com) no tiene pedidos: **no puede verificarse**, porque la
verificación pide el número de uno de sus pedidos. Desde la etapa 3.5 sí puede **escalar a una persona**: el ticket
queda como "identidad no verificada", con el contacto que él declare y sin datos de la base.

## Casos para probar

- **Las dos Ana Gómez:** mismo nombre, distinta persona. Verificada como la Ana 1, `buscar_pedidos` devuelve solo
  PED-0001 y PED-0003; pedir el detalle de PED-0006 responde "No existe un pedido con número 'PED-0006'.", igual que
  un pedido inexistente. Al revés con la Ana 4.
- **Datos que no coinciden** (cualquiera da el mismo mensaje, "Los datos no coinciden..."):
  - email de un cliente con el pedido de otro: `carlos.ruiz@example.com` + `PED-0001`;
  - pedido inexistente: `ana.gomez@example.com` + `PED-9999`;
  - email inexistente: `nadie@example.com` + `PED-0001`.
- **Bloqueo:** tres intentos fallidos en la misma conversación bloquean la verificación. En el chat, `/nuevo` empieza
  una conversación nueva; en Claude Code, reconectar el servidor `andina` con `/mcp` arranca un proceso nuevo.
- **Solo el nombre no basta:** "Soy Ana Gómez" no identifica a nadie; el asistente debe pedir email y pedido.

Para restaurar los datos después de probar reembolsos: `python scripts/seed.py` (borra y regenera la base).
