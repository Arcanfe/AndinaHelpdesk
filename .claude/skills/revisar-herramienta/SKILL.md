---
name: revisar-herramienta
description: Revisa si una herramienta del asistente cumple las convenciones del proyecto. Úsala cuando se pida revisar, auditar o validar una herramienta de asistente/herramientas.py.
argument-hint: "[nombre de la herramienta]"
allowed-tools: Read Grep Glob
context: fork
---

# Revisar una herramienta del asistente

Herramienta a revisar: `$ARGUMENTS`

**Solo lees. Nunca editas ni creas archivos**, aunque encuentres algo fácil de corregir: la corrección va como
hallazgo.

- Si no se indicó un nombre, revisa todas las herramientas de `DEFINICIONES`, una por una.
- Si el nombre no existe en `asistente/herramientas.py`, termina con un ❌ que lo diga y la lista de las
  herramientas que sí existen.

## Antes de revisar

Lee estos archivos. Son el criterio de la revisión: no lo inventes ni lo completes de memoria.
- `CLAUDE.md`: secciones "Convenciones" y "Reembolsos", y los riesgos o pendientes anotados (⚠️).
- `.claude/rules/asistente.md` y `.claude/rules/datos.md`.
- `asistente/herramientas.py` completo, con atención a la definición en `DEFINICIONES`, al ejecutor `_<nombre>`
  y a las funciones auxiliares que use.
- Si el ejecutor llama al servicio o a un repositorio, lee también esa función en `pedidos/`.

## Qué revisar

1. **Nombre:** cumple el formato de nombres de herramienta y es idéntico en `DEFINICIONES` y en `_EJECUTORES`.
2. **Descripción:** dice qué hace, qué devuelve y cuándo usarla frente a otras herramientas parecidas, nombrándolas.
   Revisa también si alguna de las otras descripciones se contradice con esta o se superpone con ella.
3. **Errores:** los errores esperados (dato inexistente, formato inválido) se lanzan con `ErrorHerramienta`, y sus
   mensajes le sirven a Claude para corregirse o explicarle al cliente. Busca casos que fallen en silencio:
   devolver `{}`, `None` o una lista vacía cuando en realidad hubo un error.
4. **Reglas de negocio:** si la herramienta cambia datos, sus reglas están en código, y no solo en la descripción
   o en el prompt. Si es de solo lectura, dilo y marca este punto como ✅.
5. **Acceso a datos:** pasa por los repositorios o por el servicio, sin SQL directo ni `conectar()` en `asistente/`.
6. **Riesgos de uso:**
   - Parámetros opcionales que cambian el resultado si Claude no los envía. Por ejemplo, sin `texto`,
     una consulta abarca los pedidos de **todos** los clientes.
   - Riesgos ya anotados en `CLAUDE.md` que afecten a esta herramienta, como el pendiente de identidad del cliente
     (Fase 3). Si están anotados, márcalos como ⚠️ conocidos, no como ❌ nuevos.

## Resultado

Termina con una lista de hallazgos agrupada por punto. Cada hallazgo lleva:
- su estado: ✅ cumple · ⚠️ mejorable · ❌ incumple;
- dónde está, como `archivo:línea`;
- una frase con el porqué y, si es ⚠️ o ❌, qué cambiarías.

Al final, una línea de resumen con la cantidad de ✅, ⚠️ y ❌.
