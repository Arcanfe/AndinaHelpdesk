"""Lectura de un diff unificado (etapa 6.1, bitácora #94). Puro: sin API ni archivos.

`lineas_agregadas()` dice, por archivo, qué líneas del archivo **nuevo** son agregadas o modificadas (las `+`). Es la
verdad contra la que se valida cada hallazgo: el revisor solo puede señalar lo que el cambio trae.
"""

import re

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _ruta(cabecera: str) -> str | None:
    """De `+++ b/ruta` a `ruta`; None si el archivo se borró (`/dev/null`)."""
    ruta = cabecera[4:].split("\t")[0].strip()
    if ruta == "/dev/null":
        return None
    return ruta[2:] if ruta.startswith("b/") else ruta


def lineas_agregadas(diff: str) -> dict[str, set[int]]:
    """Archivo → números de línea (en el archivo nuevo) de las líneas agregadas o modificadas.

    Recorre cada hunk con sus conteos (`@@ -a,b +c,d @@`), así que una línea cuyo contenido empieza con `++` o `--` no
    se confunde con una cabecera. Un archivo borrado no entra; uno que solo borra líneas queda con un conjunto vacío.
    """
    archivos: dict[str, set[int]] = {}
    actual: str | None = None
    nueva = quedan_viejo = quedan_nuevo = 0
    for linea in diff.splitlines():
        if quedan_viejo > 0 or quedan_nuevo > 0:
            if linea.startswith("\\"):  # "\ No newline at end of file"
                continue
            marca = linea[:1]
            if marca == "+":
                if actual is not None:
                    archivos[actual].add(nueva)
                nueva += 1
                quedan_nuevo -= 1
            elif marca == "-":
                quedan_viejo -= 1
            else:  # Contexto (" ", o una línea vacía si el editor quitó el espacio)
                nueva += 1
                quedan_nuevo -= 1
                quedan_viejo -= 1
            continue
        if linea.startswith("diff --git "):
            actual = None
        elif linea.startswith("+++ "):
            actual = _ruta(linea)
            if actual is not None:
                archivos.setdefault(actual, set())
        elif m := _HUNK.match(linea):
            quedan_viejo = int(m.group(2)) if m.group(2) is not None else 1
            nueva = int(m.group(3))
            quedan_nuevo = int(m.group(4)) if m.group(4) is not None else 1
    return archivos


def rangos(numeros: set[int]) -> str:
    """{570, 571, 572, 580} → "570-572, 580" (para los mensajes de falla)."""
    if not numeros:
        return "ninguna"
    orden = sorted(numeros)
    partes, inicio, previo = [], orden[0], orden[0]
    for n in orden[1:]:
        if n != previo + 1:
            partes.append(f"{inicio}-{previo}" if inicio != previo else str(inicio))
            inicio = n
        previo = n
    partes.append(f"{inicio}-{previo}" if inicio != previo else str(inicio))
    return ", ".join(partes)
