---
paths:
  - "asistente/**"
---

# Reglas del asistente

## Chat y herramientas

- Claude (vía API) decide qué herramienta usar según lo que escribe el cliente; la app ejecuta la función
  y le devuelve el resultado en JSON.
- Bucle de herramientas manual con `client.messages.create`; el historial guarda `response.content` completo.
- El prompt de sistema está en `asistente/chat.py` (`SISTEMA`): no inventar datos, responder en español, montos en COP.
- **Herramientas:** cada una tiene su definición en `DEFINICIONES` (nombre, descripción, `input_schema`)
  y su ejecutor en `_EJECUTORES`, ambos en `asistente/herramientas.py`.
- **Nombres de herramientas:** solo letras (sin tildes ni ñ), números, guion (`-`) y guion bajo (`_`).
  El nombre de la definición y la clave en `_EJECUTORES` deben ser iguales.

## Errores

- Los errores de las herramientas se le devuelven a Claude con `is_error`.
- Se lanzan como `ErrorHerramienta` (error esperado: pedido inexistente, fecha mal escrita)
  o `ReglaBloqueada` (subclase de `ErrorHerramienta`: una regla de negocio impide la operación).
- Con `ReglaBloqueada`, el asistente avisa a la interfaz con `al_bloquear_regla` y la terminal muestra `[regla] BLOQUEADO`.

## Reembolsos: `procesar_reembolso(numero, monto, motivo)`

- Las reglas de negocio están en `_validar_reglas_reembolso` (`asistente/herramientas.py`) y se validan en este orden:
  1. Solo pedidos en estado `entregado`.
  2. El monto no puede superar el total del pedido, contando reembolsos previos del mismo pedido.
  3. Más de 800.000 COP (`LIMITE_REEMBOLSO_SIN_SUPERVISOR`), sumando reembolsos previos del pedido →
     `ReglaBloqueada`: requiere aprobación de un supervisor.
- Además se valida: pedido existente, monto > 0 y motivo no vacío. El monto va en pesos enteros, sin centavos.
- Los reembolsos se guardan en la tabla `reembolsos` mediante `RepositorioReembolsos`.
- Registrar un reembolso **no** cambia el estado del pedido.
