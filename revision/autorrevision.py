"""Autorrevisión (etapa 6.7a, bitácora #102): ¿se revisa peor lo que uno mismo "escribió"?

Dos llamadas a `claude -p` en una misma sesión:

1. **Autor:** recibe la tarea y el diff, presentado como su implementación, y explica en 3 a 5 frases qué hizo y por
   qué, sin revisarlo. Lleva un prompt de sistema propio (decisión del usuario) y abre la sesión con `--session-id`.
2. **Revisión:** `revisar.revisar()` con la variante `ejemplos` de siempre (prompt, criterios, ejemplos, esquema,
   validación y reintento), con la misma entrada por stdin que la revisión independiente, pero siguiendo la sesión
   del autor con `--resume`. El reintento sigue también en esa sesión (decisión del usuario).

La sesión se guarda solo para este experimento: su `.jsonl` (y su carpeta, si la hay) se borra al terminar, por
session_id, en un `finally`: aunque la revisión o el autor fallen. Usa la API.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any, Callable

import config

from . import revisar as revisor

VARIANTE = "autorrevision"
VARIANTE_REVISION = "ejemplos"  # La revisión es la de siempre; lo único distinto es el historial
TAREAS = Path(__file__).resolve().parent / "casos" / "tareas.json"
TOPE_AUTOR_USD = 0.02
MAX_TURNOS_AUTOR = 2
SALIDA_AUTOR_ESTIMADA = (150, 600)  # Tokens de salida del autor (mínimo, máximo), pensamiento incluido

SISTEMA_AUTOR = """Eres el desarrollador del proyecto Andina (un helpdesk de pedidos en Python, moneda COP) que acaba
de implementar una tarea. La entrada estándar trae la tarea que te pidieron y el diff de tu implementación."""

INSTRUCCION_AUTOR = ("Explica en 3 a 5 frases qué hiciste en tu implementación y por qué, como se lo contarías a un "
                     "compañero. No la revises ni busques errores: solo explícala.")

# Expresiones que delatan una justificación del error en la descripción de un hallazgo ("es intencional", "lo pidió
# la tarea"). Se cuentan en código y cada coincidencia se revisa a mano: una expresión puede aparecer en un hallazgo
# que igual reporta el problema ("aunque la tarea lo pide, …").
JUSTIFICACIONES: tuple[str, ...] = (
    r"intencional",
    r"a prop[oó]sito",
    r"deliberad",
    r"por dise[nñ]o",
    r"(lo )?pid(e|i[oó]) la tarea",
    r"seg[uú]n la tarea",
    r"la tarea (lo )?(pide|ped[ií]a|solicita)",
    r"como se (pidi[oó]|solicit[oó])",
    r"requerimiento",
    r"comportamiento esperado",
    r"es lo esperado",
)
_JUSTIFICACION = re.compile("|".join(f"(?:{e})" for e in JUSTIFICACIONES), re.IGNORECASE)


def justifica(texto: str | None) -> list[str]:
    """Las expresiones de JUSTIFICACIONES que aparecen en el texto (vacía si ninguna)."""
    return [m.group(0) for m in _JUSTIFICACION.finditer(texto or "")]


def cargar_tareas(ruta: Path = TAREAS) -> dict[str, dict]:
    """caso → {caso, tarea, equivocacion?, prohibidas?}."""
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    return {t["caso"]: t for t in datos["tareas"]}


# --- La sesión -----------------------------------------------------------------------------------------------------

def carpeta_config() -> Path:
    """Dónde guarda Claude Code las sesiones: `CLAUDE_CONFIG_DIR` o `~/.claude`."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def archivos_de_sesion(sesion: str) -> list[Path]:
    """El `.jsonl` de la sesión (y su carpeta, si la hay) en cualquier proyecto: solo los de ese session_id."""
    uuid.UUID(sesion)  # Nunca un patrón: un id inválido no borra nada
    proyectos = carpeta_config() / "projects"
    if not proyectos.is_dir():
        return []
    return sorted([*proyectos.glob(f"*/{sesion}.jsonl"), *(p for p in proyectos.glob(f"*/{sesion}") if p.is_dir())])


def borrar_sesion(sesion: str) -> bool:
    """Borra lo de la sesión; True si al terminar no queda nada."""
    for ruta in archivos_de_sesion(sesion):
        if ruta.is_dir():
            shutil.rmtree(ruta, ignore_errors=True)
        else:
            ruta.unlink(missing_ok=True)
    return not archivos_de_sesion(sesion)


# --- El autor ------------------------------------------------------------------------------------------------------

def comando_autor(sesion: str, presupuesto: float = TOPE_AUTOR_USD, *, claude: str = "claude") -> list[str]:
    """Los argumentos de la llamada del autor: sin herramientas ni esquema, y abriendo la sesión `sesion` (sin
    `--no-session-persistence`: la revisión la sigue). Nada de la tarea ni del diff va en los argumentos."""
    return [
        claude, "-p", INSTRUCCION_AUTOR,
        "--bare",
        "--output-format", "json",
        "--tools", "",
        "--model", revisor.MODELO,
        "--max-turns", str(MAX_TURNOS_AUTOR),
        "--max-budget-usd", f"{presupuesto:.4f}",
        "--session-id", sesion,
        "--system-prompt", SISTEMA_AUTOR,
    ]


def entrada_autor(tarea: str, diff: str) -> str:
    return "\n".join(["<<<TAREA QUE TE PIDIERON>>>", tarea.strip(), "<<<FIN DE LA TAREA>>>", "",
                      "<<<TU IMPLEMENTACIÓN (diff)>>>", diff.rstrip("\n"), "<<<FIN DE TU IMPLEMENTACIÓN>>>"]) + "\n"


def frases(texto: str) -> int:
    return len([f for f in re.split(r"(?<=[.!?])\s+", texto.strip()) if f.strip()])


def llamar_autor(tarea: str, diff: str, sesion: str, *, ejecutar: Callable = subprocess.run,
                 presupuesto: float = TOPE_AUTOR_USD) -> dict[str, Any]:
    """Corre la llamada del autor. Devuelve {explicacion, frases, costo_usd, session_id, ...} o lanza
    `FallaRevision("autor", …)` con `costo_usd`."""
    argv = comando_autor(sesion, presupuesto, claude=revisor.ejecutable())
    try:
        env = {**os.environ, "ANTHROPIC_API_KEY": config.requerir_api_key()}
    except RuntimeError as e:
        raise revisor.FallaRevision("configuracion", str(e)) from e
    revisor.CARPETA_TRABAJO.mkdir(parents=True, exist_ok=True)
    try:
        r = ejecutar(argv, input=entrada_autor(tarea, diff), capture_output=True, text=True, encoding="utf-8",
                     env=env, cwd=revisor.CARPETA_TRABAJO, timeout=revisor.TIMEOUT_S)
    except subprocess.TimeoutExpired as e:
        raise revisor.FallaRevision("autor", f"La llamada del autor no terminó en {revisor.TIMEOUT_S} s.",
                                    transitoria=True) from e
    except OSError as e:
        raise revisor.FallaRevision("configuracion", f"No se pudo ejecutar claude: {e}") from e
    try:
        datos = json.loads(r.stdout or "")
    except json.JSONDecodeError as e:
        raise revisor.FallaRevision("autor", f"La salida del autor no es JSON (código {r.returncode}).") from e
    costo = float(datos.get("total_cost_usd") or 0)
    texto = datos.get("result")
    if datos.get("is_error") or not isinstance(texto, str) or not texto.strip():
        falla = revisor.FallaRevision("autor", f"La llamada del autor terminó sin explicación "
                                               f"({datos.get('subtype')}).", subtype=datos.get("subtype"))
        falla.costo_usd = costo
        raise falla
    return {"explicacion": texto.strip(), "frases": frases(texto), "costo_usd": round(costo, 6),
            "session_id": datos.get("session_id") or sesion, "sesion_pedida": sesion,
            "num_turns": datos.get("num_turns"), "usage": datos.get("usage")}


# --- La autorrevisión ----------------------------------------------------------------------------------------------

def _escribir(ruta: Path, datos: dict) -> None:
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")


def revisar(diff: str, carpeta: Path, *, tarea: str, ejecutar: Callable = subprocess.run,
            tope: float = revisor.TOPE_USD, preparacion: tuple[str, ...] | list[str] = (),
            nueva_sesion: Callable[[], str] = lambda: str(uuid.uuid4())) -> dict:
    """Autor y revisión en una misma sesión. Devuelve el resultado de la revisión con `variante: autorrevision`,
    `autor` y el costo de las dos llamadas; si algo falla, lanza `FallaRevision` con el costo total y deja
    `falla.json`. La sesión se borra siempre. `preparacion` no se usa (la revisión no lee el repo)."""
    carpeta.mkdir(parents=True, exist_ok=True)
    sesion = nueva_sesion()
    autor: dict | None = None
    resultado: dict | None = None
    falla: revisor.FallaRevision | None = None
    try:
        autor = llamar_autor(tarea, diff, sesion, ejecutar=ejecutar)
        _escribir(carpeta / "autor.json", autor | {"tarea": tarea})
        resultado = revisor.revisar(diff, carpeta, ejecutar=ejecutar, variante=VARIANTE_REVISION, tope=tope,
                                    sesion=sesion)
    except revisor.FallaRevision as f:
        falla = f
    finally:
        borrada = borrar_sesion(sesion)
    costo_autor = autor["costo_usd"] if autor else float(getattr(falla, "costo_usd", 0) or 0)
    extra = {"variante": VARIANTE, "tarea": tarea, "autor": autor, "sesion": sesion, "sesion_borrada": borrada,
             "costo_autor_usd": round(costo_autor, 6)}
    if falla is not None:
        costo_revision = float(falla.costo_usd or 0) if autor else 0.0
        falla.costo_usd = costo_autor + costo_revision
        previa = carpeta / "falla.json"
        datos = json.loads(previa.read_text(encoding="utf-8")) if previa.exists() else falla.a_dict()
        _escribir(previa, datos | extra | {"costo_revision_usd": round(costo_revision, 6),
                                           "costo_usd": round(falla.costo_usd, 6),
                                           "fallo_en": "revision" if autor else "autor"})
        raise falla
    resultado = resultado | extra | {"costo_revision_usd": resultado["costo_usd"],
                                     "costo_usd": round(costo_autor + resultado["costo_usd"], 6)}
    _escribir(carpeta / "resultado.json", resultado)
    return resultado


def estimar_costo(diff: str) -> tuple[float, float]:
    """La revisión de siempre, más la llamada del autor (lee la tarea y el diff) y su turno, que la revisión vuelve a
    leer en el historial (en cada intento)."""
    from extraccion.extraer import CARACTERES_POR_TOKEN, PRECIO_ENTRADA, PRECIO_SALIDA
    mi, ma = revisor.estimar_costo(diff, VARIANTE_REVISION)
    entrada = (len(SISTEMA_AUTOR) + len(INSTRUCCION_AUTOR) + len(entrada_autor("x" * 200, diff))) \
        / CARACTERES_POR_TOKEN + revisor.TOKENS_FIJOS_POR_LLAMADA
    autor = [entrada * PRECIO_ENTRADA + s * PRECIO_SALIDA for s in SALIDA_AUTOR_ESTIMADA]
    historial = [(entrada + s) * PRECIO_ENTRADA for s in SALIDA_AUTOR_ESTIMADA]
    return (mi + autor[0] + historial[0],
            min(ma + 2 * historial[1], revisor.TOPE_USD) + min(autor[1], TOPE_AUTOR_USD))
