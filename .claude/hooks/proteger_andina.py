"""Hook PreToolUse de Claude Code: cierra la "tercera puerta" a andina.db (bitácora #35 y #43).

Claude Code ejecuta este script antes de cada comando de Bash o PowerShell. Recibe por stdin el JSON de la llamada
(``tool_name`` y ``tool_input.command``) y responde por stdout con una decisión:

- ``deny``: el comando escribe en ``andina.db`` (sqlite3, SQL que modifica, borrar o sobrescribir el archivo).
  Escribir así se salta las reglas de negocio de ``asistente/herramientas.py``.
- ``ask``: el comando ejecuta ``scripts/seed.py``, que borra y regenera la base.
- Sin salida: todo lo demás. No se devuelve ``allow`` a propósito, para no saltarse los permisos normales.

Límite: el hook solo ve el **texto** del comando. No ve lo que hace por dentro un script ``.py`` que se ejecute, ni
rutas armadas por partes o en variables. Es una barrera de Claude Code, no la protección de fondo (que estaría en
la base de datos). Solo biblioteca estándar.
"""

import json
import re
import sys

HERRAMIENTAS_REVISADAS = {"Bash", "PowerShell"}

MENCIONA_BD = re.compile(r"andina\.db", re.IGNORECASE)

# El programa sqlite3 (o ``python -m sqlite3``), no el módulo dentro de un script: ``import sqlite3`` y
# ``sqlite3.connect(...)`` no cuentan; lo que decide en ese caso es si el SQL escribe.
CLI_SQLITE = re.compile(r"(?<!import )(?:^|(?<=[\s;&|(]))sqlite3(?:\.exe)?(?=\s|$|[\"'])", re.IGNORECASE)

# Sentencias SQL que modifican datos o estructura. Se pide la palabra siguiente (INTO, FROM, SET, TABLE...) para no
# confundirlas con métodos de Python como ``str.replace`` o ``dict.update``.
SQL_ESCRITURA = re.compile(
    r"\b(?:"
    r"INSERT\s+(?:OR\s+\w+\s+)?INTO"
    r"|REPLACE\s+INTO"
    r"|UPDATE\s+\S+\s+SET"
    r"|DELETE\s+FROM"
    r"|DROP\s+(?:TABLE|INDEX|VIEW|TRIGGER)"
    r"|ALTER\s+TABLE"
    r"|CREATE\s+(?:TABLE|INDEX|VIEW|TRIGGER)"
    r")\b",
    re.IGNORECASE,
)

# Comandos que borran o sobrescriben un archivo (Bash y PowerShell).
COMANDO_ARCHIVO = re.compile(
    r"\b(?:rm|del|erase|ri|Remove-Item|Clear-Content|Set-Content|Add-Content|Out-File|truncate|unlink)\b"
    r"|os\.remove",
    re.IGNORECASE,
)

# Redirección hacia andina.db: ``> andina.db`` o ``>> andina.db``.
REDIRECCION = re.compile(r">>?\s*[\"']?[^\s;&|\"']*andina\.db", re.IGNORECASE)

# Copiar o mover otro archivo encima de andina.db (andina.db como último argumento del comando).
COPIA_ENCIMA = re.compile(
    r"\b(?:mv|cp|move|copy|Move-Item|Copy-Item)\b[^;&|]*\s[\"']?[^\s;&|\"']*andina\.db[\"']?\s*(?:$|[;&|])",
    re.IGNORECASE,
)

SEED = re.compile(r"scripts[\\/]seed\.py|-m\s+scripts\.seed\b", re.IGNORECASE)

MENSAJE_BLOQUEO = (
    "Bloqueado por el hook proteger_andina: escribir en andina.db desde la terminal se salta las reglas de negocio "
    "(solo pedidos entregados, nunca más del total, límite de supervisor), porque no pasa por "
    "asistente/herramientas.py (bitácora #35). Camino correcto: para reembolsos, la herramienta procesar_reembolso "
    "del servidor MCP andina (o del chat, python chat.py); para consultar, buscar_pedidos u obtener_detalle_pedido. "
    "Para restaurar la base, python scripts/seed.py (pide permiso). Motivo detectado: {motivo}."
)

MENSAJE_SEED = (
    "scripts/seed.py BORRA andina.db y la regenera con los datos de prueba: se pierden los reembolsos y cambios "
    "hechos. ¿Confirmas que quieres restaurar la base?"
)


def motivo_bloqueo(comando: str) -> str | None:
    """Devuelve por qué el comando escribiría en andina.db, o None si no lo hace."""
    if not MENCIONA_BD.search(comando):
        return None
    if CLI_SQLITE.search(comando):
        return "usa sqlite3 sobre andina.db"
    if SQL_ESCRITURA.search(comando):
        return "contiene SQL que modifica la base (INSERT, UPDATE, DELETE, DROP, ALTER, CREATE o REPLACE)"
    if COMANDO_ARCHIVO.search(comando) or REDIRECCION.search(comando) or COPIA_ENCIMA.search(comando):
        return "borra o sobrescribe el archivo andina.db"
    return None


def decidir(entrada: dict) -> dict | None:
    """Decisión del hook para una llamada de Claude Code, o None para no intervenir."""
    if entrada.get("tool_name") not in HERRAMIENTAS_REVISADAS:
        return None
    comando = (entrada.get("tool_input") or {}).get("command") or ""

    motivo = motivo_bloqueo(comando)
    if motivo:
        return _respuesta("deny", MENSAJE_BLOQUEO.format(motivo=motivo))
    if SEED.search(comando):
        return _respuesta("ask", MENSAJE_SEED)
    return None


def _respuesta(decision: str, motivo: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": motivo,
        }
    }


def main() -> int:
    # Bytes en UTF-8 y salida escapada en ASCII: así no depende de la codificación de la consola (cp1252 en Windows).
    entrada = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    respuesta = decidir(entrada)
    if respuesta is not None:
        sys.stdout.write(json.dumps(respuesta))
    return 0


if __name__ == "__main__":
    sys.exit(main())
