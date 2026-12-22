"""Fallar rápido al arrancar (bitácora #57): base con el esquema de esquema.sql y llave del hash configurada.

Las bases "viejas" se fabrican en tmp_path quitándole una tabla o una columna a una base recién sembrada; nunca se
toca andina.db (lo vigila conftest.py).
"""

import asyncio
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

import config
from agente import consola
from asistente.arranque import ErrorArranque, comprobar_arranque
from base_datos import MENSAJE_ESQUEMA_VIEJO, ErrorBaseDatos, diferencias_de_esquema, verificar
from scripts.entorno_pruebas import CLAVE_INTENTOS_PRUEBAS

RAIZ = Path(__file__).resolve().parent.parent


def _ejecutar(ruta: Path, sql: str) -> None:
    con = sqlite3.connect(ruta)
    try:
        con.executescript(sql)
    finally:
        con.close()


@pytest.fixture
def sin_intentos(bd) -> Path:
    """Base como antes de la 4.2: sin la tabla intentos_verificacion."""
    _ejecutar(bd, "DROP TABLE intentos_verificacion;")
    return bd


@pytest.fixture
def sin_handoff(bd) -> Path:
    """Base como antes de la 3.5: tickets sin la columna handoff (#49)."""
    _ejecutar(bd, "PRAGMA foreign_keys = OFF; ALTER TABLE tickets DROP COLUMN handoff;")
    return bd


@pytest.fixture
def sin_pagado(bd) -> Path:
    """Base como antes de la #60: pedidos sin la columna pagado."""
    _ejecutar(bd, "PRAGMA foreign_keys = OFF; ALTER TABLE pedidos DROP COLUMN pagado;")
    return bd


# --- La comparación con esquema.sql ---


def test_base_recien_sembrada_coincide_con_el_esquema(bd):
    assert diferencias_de_esquema(bd) == []
    verificar(bd)
    comprobar_arranque(bd)


def test_detecta_una_tabla_que_falta(sin_intentos):
    assert diferencias_de_esquema(sin_intentos) == ["tabla intentos_verificacion"]


def test_detecta_una_columna_que_falta(sin_handoff):
    assert diferencias_de_esquema(sin_handoff) == ["columna tickets.handoff"]


def test_detecta_la_columna_pagado_que_falta(sin_pagado):
    assert diferencias_de_esquema(sin_pagado) == ["columna pedidos.pagado"]


def test_una_tabla_de_mas_no_es_esquema_viejo(bd):
    _ejecutar(bd, "CREATE TABLE extra (id INTEGER);")
    assert diferencias_de_esquema(bd) == []


@pytest.mark.parametrize("base", ["sin_intentos", "sin_handoff", "sin_pagado"])
def test_esquema_viejo_da_el_mensaje_claro(base, request):
    ruta = request.getfixturevalue(base)
    with pytest.raises(ErrorBaseDatos, match="La base tiene el esquema viejo: corre python scripts/seed.py"):
        verificar(ruta)
    with pytest.raises(ErrorArranque) as error:
        comprobar_arranque(ruta)
    assert str(error.value).startswith(MENSAJE_ESQUEMA_VIEJO)


def test_base_inexistente_pide_crearla(tmp_path):
    with pytest.raises(ErrorArranque, match="No existe la base .*python scripts/seed.py"):
        comprobar_arranque(tmp_path / "no-existe.db")
    assert not (tmp_path / "no-existe.db").exists()  # No crea una base vacía


# --- La llave ---


@pytest.mark.parametrize("valor", [None, ""])
def test_sin_llave_da_el_mensaje_claro(bd, monkeypatch, valor):
    monkeypatch.setattr(config, "CLAVE_INTENTOS", valor)
    with pytest.raises(ErrorArranque, match="Falta ANDINA_CLAVE_INTENTOS en .env"):
        comprobar_arranque(bd)


# --- Las dos puertas se detienen ---


def _arrancar_servidor(ruta: Path, clave: str) -> subprocess.CompletedProcess:
    """Arranca python -m mcp_server con stdin cerrado: si la comprobación pasa, termina al no tener cliente."""
    # La llave va en el entorno aunque sea "": así .env no la rellena (python-dotenv no pisa variables existentes).
    env = {**os.environ, "ANDINA_RUTA_BD": str(ruta), "ANDINA_CLAVE_INTENTOS": clave, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-m", "mcp_server"],
        cwd=RAIZ,
        env=env,
        input="",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


@pytest.mark.parametrize("base", ["sin_intentos", "sin_pagado"])
def test_el_servidor_mcp_no_arranca_con_esquema_viejo(base, request):
    proceso = _arrancar_servidor(request.getfixturevalue(base), CLAVE_INTENTOS_PRUEBAS)
    assert proceso.returncode == 1
    assert MENSAJE_ESQUEMA_VIEJO in proceso.stderr
    assert proceso.stdout == ""  # stdout es el canal del protocolo: nada de mensajes ahí


def test_el_servidor_mcp_no_arranca_sin_llave(bd):
    proceso = _arrancar_servidor(bd, "")
    assert proceso.returncode == 1
    assert "Falta ANDINA_CLAVE_INTENTOS en .env" in proceso.stderr
    assert "servidor andina iniciado" not in proceso.stderr


@pytest.mark.parametrize("base", ["sin_intentos", "sin_pagado"])
def test_el_agente_no_arranca_con_esquema_viejo_ni_gasta(base, request, monkeypatch, capsys):
    request.getfixturevalue(base)
    llamado = []
    monkeypatch.setattr(consola, "crear_opciones", lambda *a, **k: llamado.append("opciones"))
    monkeypatch.setattr(consola, "inspeccionar", lambda *a, **k: llamado.append("inspeccionar"))
    assert asyncio.run(consola.conversar()) == 1
    assert MENSAJE_ESQUEMA_VIEJO in capsys.readouterr().out
    assert llamado == []  # Se detiene antes de crear opciones o arrancar el CLI


def test_el_agente_no_arranca_sin_llave(bd, monkeypatch, capsys):
    monkeypatch.setattr(config, "CLAVE_INTENTOS", None)
    monkeypatch.setattr(consola, "crear_opciones", lambda *a, **k: pytest.fail("no debía crear opciones"))
    assert asyncio.run(consola.conversar()) == 1
    assert "Falta ANDINA_CLAVE_INTENTOS en .env" in capsys.readouterr().out
