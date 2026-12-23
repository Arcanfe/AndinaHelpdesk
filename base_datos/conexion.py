"""Conexión a la base de datos SQLite."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from decimal import Decimal
from pathlib import Path


class ErrorBaseDatos(RuntimeError):
    """La base de datos no existe o no está lista para usarse."""


@contextmanager
def conectar(ruta: Path, *, solo_lectura: bool = False) -> Iterator[sqlite3.Connection]:
    """Abre una conexión, confirma los cambios al terminar (o los deshace si hay error) y la cierra.

    Con `solo_lectura=True` (servidor de investigación, 5.1): `mode=ro` (SQLite rechaza cualquier escritura) y además
    `query_only` (rechaza también lo que no escribe en el archivo, como una tabla temporal).
    """
    if not ruta.exists():
        raise ErrorBaseDatos(f"No existe la base de datos {ruta.name}. Créala con: python scripts/seed.py")
    # mode=rw / ro: si el archivo no existe, falla en vez de crear una base vacía.
    modo = "ro" if solo_lectura else "rw"
    conexion = sqlite3.connect(f"{ruta.resolve().as_uri()}?mode={modo}", uri=True)
    try:
        conexion.row_factory = sqlite3.Row
        conexion.execute("PRAGMA foreign_keys = ON")  # SQLite las ignora si no se activan
        if solo_lectura:
            conexion.execute("PRAGMA query_only = ON")
        with conexion:
            yield conexion
    finally:
        conexion.close()


ESQUEMA = Path(__file__).resolve().parent / "esquema.sql"

MENSAJE_ESQUEMA_VIEJO = "La base tiene el esquema viejo: corre python scripts/seed.py"


def _columnas(con: sqlite3.Connection) -> dict[str, set[str]]:
    """Tabla → nombres de sus columnas (sin las tablas internas de SQLite)."""
    tablas = [
        fila[0]
        for fila in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    ]
    # El nombre de la tabla sale de sqlite_master, no de quien llama: no hay riesgo de inyección en el PRAGMA.
    return {t: {c[1] for c in con.execute(f"PRAGMA table_info({t})")} for t in tablas}


def diferencias_de_esquema(ruta: Path, esquema: Path = ESQUEMA) -> list[str]:
    """Lo que le falta a la base para coincidir con `esquema` (por defecto esquema.sql): tablas y columnas.

    Vacía si está al día. El esquema esperado no se escribe a mano: se ejecuta el .sql en una base en memoria y se
    compara. Así un cambio de esquema queda cubierto sin tocar esta función (bitácora #49 y #57). Solo lee la base.
    """
    with closing(sqlite3.connect(":memory:")) as memoria:
        memoria.executescript(esquema.read_text(encoding="utf-8"))
        esperado = _columnas(memoria)
    with conectar(ruta, solo_lectura=True) as con:
        actual = _columnas(con)
    faltan = []
    for tabla, columnas in esperado.items():
        if tabla not in actual:
            faltan.append(f"tabla {tabla}")
        else:
            faltan += [f"columna {tabla}.{c}" for c in sorted(columnas - actual[tabla])]
    return faltan


def verificar(ruta: Path, esquema: Path = ESQUEMA) -> None:
    """Falla con un mensaje claro si la base no existe o no tiene todas las tablas y columnas de `esquema`."""
    try:
        faltan = diferencias_de_esquema(ruta, esquema)
    except sqlite3.Error as e:
        raise ErrorBaseDatos(f"{MENSAJE_ESQUEMA_VIEJO} (la base {ruta.name} no se pudo leer: {e}).") from e
    if faltan:
        raise ErrorBaseDatos(f"{MENSAJE_ESQUEMA_VIEJO} (a {ruta.name} le falta: {', '.join(faltan)}).")


def a_pesos(monto: Decimal) -> int:
    """Convierte un monto a pesos enteros, que es como se guarda. Nunca redondea en silencio."""
    if monto != monto.to_integral_value():
        raise ValueError(f"El monto {monto} tiene centavos; se esperan pesos enteros.")
    return int(monto)
