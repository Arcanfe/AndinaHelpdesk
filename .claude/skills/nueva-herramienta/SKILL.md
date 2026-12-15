---
name: nueva-herramienta
description: Agrega una herramienta nueva al asistente siguiendo el patrón del proyecto
argument-hint: "[nombre] [qué hace]"
disable-model-invocation: true
---

# Agregar una herramienta al asistente

Pedido del usuario: `$ARGUMENTS`

La primera palabra es el **nombre** de la herramienta y el resto es **qué hace**. Si el nombre va entre comillas,
el nombre es todo lo que está entre ellas. Si falta alguna de las dos partes, pregúntala antes de seguir.

Sigue estos pasos en orden.

## 1. Validar el nombre

- El nombre debe cumplir `^[A-Za-z0-9_-]{1,64}$`: solo letras sin tildes ni ñ, números, guion y guion bajo, sin espacios.
- Si no lo cumple, **detente sin cambiar ningún archivo**. Explica qué carácter sobra y propón un nombre válido.
- Revisa también que en `asistente/herramientas.py` no exista ya una herramienta con ese nombre.

(Este paso repite una regla de `.claude/rules/asistente.md` a propósito: se valida antes de abrir `asistente/`,
cuando esa regla todavía no está cargada).

## 2. Leer el patrón actual

Lee `asistente/herramientas.py` completo y sigue cómo están hechas las herramientas existentes: estructura de la
definición, nombre del ejecutor y conversión del resultado a datos simples.

## 3. Escribir la definición en `DEFINICIONES`

La `description` es lo que Claude usa para elegir la herramienta. Debe decir:
- qué hace;
- qué devuelve (los campos principales);
- **cuándo usarla en lugar de otra herramienta parecida**, nombrando las que ya existen.

Si la descripción de una herramienta existente se vuelve ambigua con la nueva, propón también cómo ajustarla.

## 4. Escribir el ejecutor

Escribe la función `_<nombre>` y regístrala en `_EJECUTORES` con exactamente el mismo nombre que en la definición.

## 5. Errores y reglas de negocio

- Los errores esperados (dato inexistente, formato inválido) se lanzan con `ErrorHerramienta`, con un mensaje que
  le sirva a Claude para corregirse o explicarle al cliente.
- **Si la herramienta cambia datos** (crea, modifica o borra algo), **detente antes de escribirla** y pregunta
  al usuario qué reglas de negocio necesita. Esas reglas van en código, nunca solo en la descripción.

## 6. Datos

Si la herramienta necesita datos nuevos, obtenlos a través de los repositorios: nada de SQL directo en `asistente/`.
Si al repositorio le falta un método, agrégalo a la interfaz y a **las dos** implementaciones (en memoria y SQL).

## 7. Bitácora

Agrega una entrada al final de `bitacora.md` y su línea en el índice, con el número siguiente, la fecha de hoy y la
fase actual. Sigue el formato de las demás entradas. **No toques la sección "📝 Mis apuntes".**

## 8. Resumen final

Muestra al usuario:
- qué archivos cambiaron y qué se agregó en cada uno;
- cómo probar la herramienta en el chat: correr `python chat.py`, un mensaje de ejemplo para escribir y la línea
  `[herramienta] <nombre>` que debería aparecer en la terminal;
- si la herramienta cambia datos: un mensaje que la regla deba bloquear (`[regla] BLOQUEADO`) y el recordatorio de
  restaurar la base con `python scripts/seed.py` después de probar.
