"""Configuración común de las pruebas.

Cada prueba trabaja con una base temporal recién sembrada con `scripts/seed.py`; nunca con andina.db.
No hace falta cambiar la app: herramientas.py elige sus repositorios en `_repo_pedidos` / `_repo_reembolsos` / `_repo_tickets`,
y aquí se reemplazan por unos que apuntan a la base temporal (pytest restaura los originales al terminar).
"""

import json
import sqlite3
from pathlib import Path

import pytest

import config
from asistente import herramientas
from asistente.sesion import Sesion
from pedidos import (
    RepositorioCancelacionesSQL,
    RepositorioIntentosSQL,
    RepositorioPedidosSQL,
    RepositorioReembolsosSQL,
    RepositorioTicketsSQL,
    obtener_pedido,
)
from scripts.entorno_pruebas import CLAVE_INTENTOS_PRUEBAS, HOY_PRUEBAS  # "Hoy" fijo: no depende del día real
from scripts.seed import sembrar


@pytest.fixture(scope="session", autouse=True)
def andina_db_intacta():
    """Red de seguridad: si alguna prueba tocara andina.db, la corrida falla."""

    def estado():
        ruta = config.RUTA_BD
        if not ruta.exists():
            return None
        info = ruta.stat()
        return (info.st_mtime_ns, info.st_size)

    antes = estado()
    yield
    assert estado() == antes, "Las pruebas modificaron andina.db; deben usar solo la base temporal."


@pytest.fixture(autouse=True)
def bd(tmp_path, monkeypatch) -> Path:
    """Base temporal sembrada para cada prueba, conectada a las herramientas. Devuelve su ruta."""
    ruta = tmp_path / "prueba.db"
    sembrar(ruta, hoy=HOY_PRUEBAS)  # Fechas de la referencia: los datos no dependen del día en que se corre
    monkeypatch.setattr(config, "RUTA_BD", ruta)
    monkeypatch.setattr(herramientas, "_repo_pedidos", RepositorioPedidosSQL(ruta))
    monkeypatch.setattr(herramientas, "_repo_reembolsos", RepositorioReembolsosSQL(ruta))
    monkeypatch.setattr(herramientas, "_repo_tickets", RepositorioTicketsSQL(ruta))
    monkeypatch.setattr(herramientas, "_repo_intentos", RepositorioIntentosSQL(ruta))
    monkeypatch.setattr(herramientas, "_repo_cancelaciones", RepositorioCancelacionesSQL(ruta))
    monkeypatch.setattr(herramientas, "_hoy", lambda: HOY_PRUEBAS)
    monkeypatch.setattr(config, "CLAVE_INTENTOS", CLAVE_INTENTOS_PRUEBAS)  # No depende de .env
    return ruta


@pytest.fixture
def filas_reembolsos(bd):
    """Función que cuenta las filas de la tabla reembolsos de la base temporal."""

    def contar() -> int:
        with sqlite3.connect(bd) as con:
            return con.execute("SELECT COUNT(*) FROM reembolsos").fetchone()[0]

    return contar


def ejecutar_ok(nombre: str, datos: dict, sesion: Sesion) -> dict:
    """Ejecuta una herramienta que debe funcionar y devuelve su resultado como dict."""
    return json.loads(herramientas.ejecutar(nombre, datos, sesion))


def ejecutar_error(nombre: str, datos: dict, sesion: Sesion) -> dict:
    """Ejecuta una herramienta que debe fallar y devuelve el contenido de {"error": ...} del JSON de error."""
    with pytest.raises(herramientas.ErrorHerramienta) as info:
        herramientas.ejecutar(nombre, datos, sesion)
    return json.loads(info.value.a_json())["error"]


def sesion_de(numero_pedido: str) -> Sesion:
    """Sesión verificada como el dueño del pedido, usando la herramienta real verificar_identidad."""
    dueno = obtener_pedido(numero_pedido, repositorio=herramientas._repo_pedidos).cliente
    sesion = Sesion()
    ejecutar_ok("verificar_identidad", {"email": dueno.email, "numero_pedido": numero_pedido}, sesion)
    assert sesion.cliente_id == dueno.id
    return sesion
