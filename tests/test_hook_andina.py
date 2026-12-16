"""Hook proteger_andina (etapa 3.1, bitácora #43): la tercera puerta a andina.db queda cerrada.

Cada prueba ejecuta el script como lo haría Claude Code: un proceso aparte que recibe por stdin el JSON de la
llamada (PreToolUse) y responde por stdout. No toca andina.db ni llama a la API.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
HOOK = RAIZ / ".claude" / "hooks" / "proteger_andina.py"
SETTINGS = RAIZ / ".claude" / "settings.json"


def _ejecutar_hook(comando: str, herramienta: str = "Bash") -> str | None:
    """Decisión del hook ('deny' / 'ask') o None si deja pasar el comando sin intervenir."""
    entrada = {
        "session_id": "prueba",
        "transcript_path": "/tmp/prueba.jsonl",
        "cwd": str(RAIZ),
        "hook_event_name": "PreToolUse",
        "tool_name": herramienta,
        "tool_input": {"command": comando, "description": "prueba"},
    }
    proceso = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(entrada).encode("utf-8"),
        capture_output=True,
        timeout=30,
    )
    assert proceso.returncode == 0, proceso.stderr.decode("utf-8", errors="replace")
    salida = proceso.stdout.decode("utf-8").strip()
    if not salida:
        return None
    respuesta = json.loads(salida)["hookSpecificOutput"]
    assert respuesta["hookEventName"] == "PreToolUse"
    assert respuesta["permissionDecisionReason"]
    return respuesta["permissionDecision"]


# --- Los casos pedidos para la etapa 3.1 ---

def test_sqlite3_sobre_andina_db_se_bloquea():
    assert _ejecutar_hook('sqlite3 andina.db "SELECT * FROM pedidos"') == "deny"


def test_python_c_con_insert_se_bloquea():
    comando = (
        "python -c \"import sqlite3; c = sqlite3.connect('andina.db'); "
        "c.execute('INSERT INTO reembolsos (pedido_id, monto) VALUES (1, 999999)'); c.commit()\""
    )
    assert _ejecutar_hook(comando) == "deny"


def test_seed_pide_permiso():
    assert _ejecutar_hook("python scripts/seed.py") == "ask"


@pytest.mark.parametrize("comando", ["python -m pytest", "ls", "git status"])
def test_comandos_normales_pasan_sin_intervenir(comando):
    assert _ejecutar_hook(comando) is None


# --- Variantes ---

@pytest.mark.parametrize(
    "comando",
    [
        "python -c \"import sqlite3; sqlite3.connect('andina.db').execute('update pedidos set estado=1')\"",
        "python -c \"import sqlite3; sqlite3.connect('andina.db').execute('DELETE FROM reembolsos')\"",
        "python -c \"import sqlite3; sqlite3.connect('andina.db').execute('DROP TABLE reembolsos')\"",
        "python -m sqlite3 andina.db",
        "cd C:/proyecto && sqlite3.exe andina.db",
        "rm andina.db",
        "Remove-Item .\\andina.db",
        "echo basura > andina.db",
        "cp otra.db andina.db",
    ],
)
def test_otras_formas_de_escribir_en_andina_db_se_bloquean(comando):
    assert _ejecutar_hook(comando) == "deny"


def test_powershell_tambien_se_revisa():
    assert _ejecutar_hook("Remove-Item andina.db", herramienta="PowerShell") == "deny"
    assert _ejecutar_hook("python scripts\\seed.py", herramienta="PowerShell") == "ask"


@pytest.mark.parametrize(
    "comando",
    [
        # Leer con Python no escribe: pasa.
        "python -c \"import sqlite3; print(sqlite3.connect('andina.db').execute('SELECT count(*) FROM pedidos').fetchone())\"",
        # Copiar andina.db hacia otro archivo no la modifica.
        "cp andina.db respaldo.db",
        # SQL de escritura sobre otra base no es asunto de este hook.
        "python -c \"import sqlite3; sqlite3.connect('otra.db').execute('INSERT INTO t VALUES (1)')\"",
    ],
)
def test_lecturas_y_otras_bases_pasan(comando):
    assert _ejecutar_hook(comando) is None


def test_otras_herramientas_no_se_revisan():
    assert _ejecutar_hook("rm andina.db", herramienta="Read") is None


def test_el_mensaje_de_bloqueo_indica_el_camino_correcto():
    entrada = {"tool_name": "Bash", "tool_input": {"command": "sqlite3 andina.db"}}
    proceso = subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(entrada).encode("utf-8"), capture_output=True, timeout=30
    )
    motivo = json.loads(proceso.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
    assert "procesar_reembolso" in motivo
    assert "MCP" in motivo


# --- Configuración en .claude/settings.json ---

def test_settings_tiene_los_deny_de_la_tercera_puerta():
    deny = json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]["deny"]
    for regla in ("Bash(sqlite3)", "Bash(sqlite3 *)", "Edit(/andina.db)", "Write(/andina.db)"):
        assert regla in deny, f"Falta la regla deny '{regla}' en .claude/settings.json."


def test_settings_registra_el_hook_para_bash_y_powershell():
    pre = json.loads(SETTINGS.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    registros = [
        (grupo["matcher"], h["command"]) for grupo in pre for h in grupo["hooks"] if "proteger_andina.py" in h["command"]
    ]
    assert registros, "El hook proteger_andina.py no está registrado en PreToolUse."
    matchers = {m for m, _ in registros}
    assert any("Bash" in m and "PowerShell" in m for m in matchers), matchers
    assert HOOK.exists()
