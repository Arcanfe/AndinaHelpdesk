"""Nombres cortos de las conversaciones del agente (etapa 3.6, bitácora #50).

El Agent SDK guarda el historial de cada conversación en su propio archivo, fuera del proyecto; aquí solo se guarda
qué `session_id` corresponde a cada nombre, para poder reanudarla o bifurcarla. Nada de la conversación.

Recuperar una sesión recupera la MEMORIA, no la IDENTIDAD: el servidor MCP arranca de nuevo, sin cliente verificado.
"""

import json
import os
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

RUTA_SESIONES = Path(__file__).resolve().parent.parent / "registros" / "sesiones.json"

MAX_NOMBRE = 30
_NOMBRE_VALIDO = re.compile(rf"[a-z0-9][a-z0-9-]{{0,{MAX_NOMBRE - 1}}}")


class ErrorSesiones(ValueError):
    """Un problema con el registro de sesiones. El mensaje se le muestra a quien usa la consola."""


class NombreInvalido(ErrorSesiones):
    """El nombre está mal escrito o ya lo usa otra conversación: se puede pedir otro."""


@dataclass(frozen=True)
class SesionGuardada:
    nombre: str
    session_id: str
    fecha: str
    origen: str | None = None  # Nombre de la conversación de la que se bifurcó


class RegistroSesiones:
    """Archivo JSON con las sesiones guardadas, por nombre."""

    def __init__(self, ruta: Path = RUTA_SESIONES):
        self.ruta = Path(ruta)

    def listar(self) -> list[SesionGuardada]:
        """De la más antigua a la más reciente."""
        return sorted(self._leer().values(), key=lambda s: s.fecha)

    def buscar(self, nombre: str) -> SesionGuardada:
        sesion = self._leer().get(nombre.strip().lower())
        if sesion is None:
            raise ErrorSesiones(f"No hay una conversación guardada con el nombre '{nombre}'. Usa /sesiones para verlas.")
        return sesion

    def guardar(self, nombre: str, session_id: str, origen: str | None = None) -> SesionGuardada:
        """Guarda una conversación. Repetir el nombre con el mismo session_id solo actualiza la fecha."""
        nombre = nombre.strip().lower()
        if not _NOMBRE_VALIDO.fullmatch(nombre):
            raise NombreInvalido(
                f"Nombre no válido: usa solo letras sin tildes, números y guiones, máximo {MAX_NOMBRE} caracteres."
            )
        sesiones = self._leer()
        anterior = sesiones.get(nombre)
        if anterior is not None and anterior.session_id != session_id:
            raise NombreInvalido(f"Ya hay otra conversación guardada con el nombre '{nombre}'.")
        if anterior is not None:
            origen = anterior.origen
        nueva = SesionGuardada(nombre, session_id, datetime.now().isoformat(timespec="seconds"), origen)
        sesiones[nombre] = nueva
        self._escribir(sesiones)
        return nueva

    def nombre_libre(self, origen: str | None = None) -> str:
        """Nombre automático: sesion-1, sesion-2...; en una bifurcación, <origen>-b1, <origen>-b2..."""
        usados = self._leer()
        n = 1
        while True:
            sufijo = f"-b{n}" if origen else f"-{n}"
            nombre = (origen or "sesion")[: MAX_NOMBRE - len(sufijo)] + sufijo
            if nombre not in usados:
                return nombre
            n += 1

    def _leer(self) -> dict[str, SesionGuardada]:
        try:
            datos = json.loads(self.ruta.read_text(encoding="utf-8"))
            return {nombre: SesionGuardada(nombre=nombre, **valores) for nombre, valores in datos.items()}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError, AttributeError) as e:
            # No se trata como vacío: el próximo guardado borraría los nombres que aún se puedan rescatar.
            raise ErrorSesiones(f"No se pudo leer el archivo de sesiones ({self.ruta}). Revísalo o muévelo.") from e

    def _escribir(self, sesiones: dict[str, SesionGuardada]) -> None:
        datos = {}
        for nombre, sesion in sesiones.items():
            datos[nombre] = asdict(sesion)
            del datos[nombre]["nombre"]
        temporal = self.ruta.with_suffix(".tmp")
        try:
            self.ruta.parent.mkdir(parents=True, exist_ok=True)
            temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporal, self.ruta)  # Nunca queda un archivo a medio escribir
        except OSError as e:
            raise ErrorSesiones(f"No se pudo guardar el archivo de sesiones ({self.ruta}): {e}") from e
