"""Corre UN subagente solo, con un encargo de prueba (etapa 5.2, bitácora #72). Usa la API: cuesta.

Uso: python -m investigacion.probar {datos|tickets|sintesis|revision|redaccion} [--hallazgos CARPETA ...] [--si]

El subagente corre como agente principal, con las opciones armadas desde su misma definición (decisión del usuario):
sin coordinador. Antes de gastar, comprueba sin costo que vea exactamente sus herramientas. Recoge los fuente_id que
devolvieron las herramientas (con su fuente completa) para validar que los citados existan (#74), y cuenta las llamadas
al modelo, que es lo que limita max_turns (#74). Guarda todo en registros/investigacion/ (fuera de
git). Síntesis toma los hallazgos de las últimas corridas válidas de datos y tickets (o de --hallazgos); redacción,
la última síntesis válida.
"""

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from claude_agent_sdk import (AssistantMessage, ClaudeSDKClient, ResultMessage, TextBlock, ToolResultBlock,
                              ToolUseBlock, UserMessage)

from agente.configuracion import inspeccionar
from mcp_investigacion.consultas import VARIABLE_FALLAR, ErrorArranqueInvestigacion, fecha_de_corte

from .fallas import FINES_INCOMPLETOS, FallaCorrida, clasificar, falla_de_resultado
from .encargos import armar_encargo, encargo_de_prueba, fuentes_citadas
from .salidas import ErrorSalidaSubagente, validar
from .subagentes import SUBAGENTES, TOPE_COSTO_USD, comprobar_herramientas, opciones

RAIZ = Path(__file__).resolve().parent.parent
REGISTROS = RAIZ / "registros" / "investigacion"
ARCHIVO_RESULTADOS = "resultados.json"  # 5.4: fuente_id → resultado de la herramienta


@dataclass
class Corrida:
    texto_final: str = ""
    fuentes_vistas: dict[str, str] = field(default_factory=dict)  # fuente_id → fuente completa
    # fuente_id → resultado JSON completo de la herramienta (5.4): contra él se verifica cada número
    resultados_vistos: dict[str, dict] = field(default_factory=dict)
    llamadas: list[str] = field(default_factory=list)  # Herramientas llamadas, en orden
    # Llamadas al modelo: message_id distintos (#74). Es lo que limita max_turns. Una llamada puede pedir varias
    # herramientas en paralelo, y el CLI parte cada respuesta en un AssistantMessage por bloque, con el mismo id.
    mensajes_modelo: list[str] = field(default_factory=list)
    errores_herramienta: int = 0
    # 5.5 (#86): herramienta (nombre corto) → tipo de error → cuántas veces. Un error de herramienta no es "no hay datos"
    errores_por_herramienta: dict[str, dict[str, int]] = field(default_factory=dict)
    usos_herramienta: dict[str, str] = field(default_factory=dict)  # tool_use_id → herramienta, para los errores
    costo_usd: float | None = None
    turnos: int | None = None  # num_turns del SDK: NO es lo que limita max_turns (cuenta ~1 por herramienta, #74)
    uso: dict[str, Any] | None = None
    fin: str | None = None  # subtype del ResultMessage (success, error_max_turns, error_max_budget_usd, …)
    sesion: str | None = None  # session_id: el coordinador la reanuda para el reintento (5.3)
    es_error: bool = False  # is_error del ResultMessage (5.5): error de la API o fin por tope
    api_error_status: int | None = None  # Estado HTTP de la llamada que falló, si lo dice el CLI


def _tipo_error(bloque: ToolResultBlock) -> str:
    """El `tipo` del JSON de error de la herramienta ({"error": {"tipo", …}}), o "desconocido"."""
    for texto in _textos_resultado(bloque):
        try:
            datos = json.loads(texto)
        except ValueError:
            continue
        error = datos.get("error") if isinstance(datos, dict) else None
        if isinstance(error, dict) and isinstance(error.get("tipo"), str):
            return error["tipo"]
    return "desconocido"


def _textos_resultado(bloque: ToolResultBlock) -> list[str]:
    if isinstance(bloque.content, str):
        return [bloque.content]
    return [c.get("text", "") for c in bloque.content or [] if isinstance(c, dict)]


def procesar(mensaje: Any, corrida: Corrida) -> None:
    """Acumula lo que importa de un mensaje del stream. Puro: lo prueban sin CLI."""
    if isinstance(mensaje, AssistantMessage):
        if mensaje.message_id and mensaje.message_id not in corrida.mensajes_modelo:
            corrida.mensajes_modelo.append(mensaje.message_id)
        for bloque in mensaje.content:
            if isinstance(bloque, ToolUseBlock):
                corrida.llamadas.append(bloque.name)
                corrida.usos_herramienta[bloque.id] = bloque.name.rsplit("__", 1)[-1]
            elif isinstance(bloque, TextBlock) and bloque.text.strip():
                corrida.texto_final = bloque.text
    elif isinstance(mensaje, UserMessage) and isinstance(mensaje.content, list):
        for bloque in mensaje.content:
            if not isinstance(bloque, ToolResultBlock):
                continue
            if bloque.is_error:
                corrida.errores_herramienta += 1
                herramienta = corrida.usos_herramienta.get(bloque.tool_use_id, "desconocida")
                por_tipo = corrida.errores_por_herramienta.setdefault(herramienta, {})
                tipo = _tipo_error(bloque)
                por_tipo[tipo] = por_tipo.get(tipo, 0) + 1
                continue
            for texto in _textos_resultado(bloque):
                try:
                    datos = json.loads(texto)
                except ValueError:
                    continue
                if isinstance(datos, dict) and isinstance(datos.get("fuente_id"), str):
                    corrida.fuentes_vistas[datos["fuente_id"]] = datos.get("fuente", "")
                    corrida.resultados_vistos[datos["fuente_id"]] = datos
    elif isinstance(mensaje, ResultMessage):
        corrida.costo_usd, corrida.turnos, corrida.uso, corrida.fin = (mensaje.total_cost_usd, mensaje.num_turns,
                                                                       mensaje.usage, mensaje.subtype)
        corrida.sesion = mensaje.session_id or corrida.sesion
        corrida.es_error, corrida.api_error_status = bool(mensaje.is_error), mensaje.api_error_status
        if mensaje.result:
            corrida.texto_final = mensaje.result


def recoger(mensajes: Iterable[Any]) -> Corrida:
    corrida = Corrida()
    for m in mensajes:
        procesar(m, corrida)
    return corrida


async def correr(nombre: str, encargo: str, *, tope_usd: float = TOPE_COSTO_USD,
                 reanudar: str | None = None, modelo: str | None = None) -> Corrida:
    """Corre el subagente con `encargo` como mensaje. `reanudar`: session_id de una corrida anterior, para seguir la
    misma conversación (el reintento del coordinador, 5.3). `modelo` (5.6): otro modelo para esta corrida."""
    corrida = Corrida()
    try:
        async with ClaudeSDKClient(options=opciones(nombre, tope_usd=tope_usd, reanudar=reanudar, modelo=modelo)) as cliente:
            await cliente.query(encargo)
            async for mensaje in cliente.receive_response():
                procesar(mensaje, corrida)
    except FallaCorrida:
        raise
    except Exception as e:
        # 5.5 (#86): un fin por tope puede llegar también como excepción, después del ResultMessage: es incompleta
        if corrida.fin in FINES_INCOMPLETOS:
            return corrida
        raise clasificar(e) from e
    falla = falla_de_resultado(corrida.es_error, corrida.fin, corrida.api_error_status, corrida.texto_final)
    if falla is not None:
        raise falla
    return corrida


# ---- Hallazgos de corridas anteriores (síntesis y redacción) ----

def _ultima_valida(subagente: str) -> Path:
    carpetas = sorted(REGISTROS.glob(f"*-{subagente}"), reverse=True) if REGISTROS.exists() else []
    for carpeta in carpetas:
        if (carpeta / "salida.json").exists():
            return carpeta
    raise SystemExit(f"No hay una corrida válida de {subagente} en {REGISTROS}: corre antes "
                     f"python -m investigacion.probar {subagente}")


def _leer_salida(carpeta: Path) -> tuple[str, Any, dict[str, str], dict[str, dict]]:
    resumen = json.loads((carpeta / "resumen.json").read_text(encoding="utf-8"))
    archivo = carpeta / ARCHIVO_RESULTADOS
    if not archivo.exists():
        raise SystemExit(f"{carpeta.name} no tiene {ARCHIVO_RESULTADOS} (es anterior a la 5.4): corre de nuevo datos "
                         "y tickets (y síntesis, si es para redacción).")
    return (resumen["subagente"], json.loads((carpeta / "salida.json").read_text(encoding="utf-8")),
            resumen.get("fuentes", {}), json.loads(archivo.read_text(encoding="utf-8")))


def hallazgos_para(subagente: str, carpetas: list[Path] | None
                   ) -> tuple[dict | None, dict[str, str] | None, dict[str, dict] | None]:
    """Hallazgos que recibe síntesis, revisión o redacción, las fuentes completas de sus fuente_id y los resultados de
    las herramientas de toda la cadena (5.4)."""
    if subagente in ("sintesis", "revision"):
        leidas = [_leer_salida(c) for c in carpetas or [_ultima_valida("datos"), _ultima_valida("tickets")]]
        return ({n: s for n, s, _, _ in leidas}, {i: f for _, _, fuentes, _ in leidas for i, f in fuentes.items()},
                {i: r for *_, resultados in leidas for i, r in resultados.items()})
    if subagente == "redaccion":
        _, salida, fuentes, resultados = _leer_salida((carpetas or [_ultima_valida("sintesis")])[0])
        return salida, fuentes, resultados
    return None, None, None


# ---- Principal ----

def _guardar(carpeta: Path, nombre: str, encargo: str, corrida: Corrida, salida: Any, error: str | None,
             fuentes: dict[str, str], resultados: dict[str, dict] | None = None) -> None:
    """`resultados` (5.4): los de la cadena que recibió un receptor; sin él, los que vio la corrida."""
    carpeta.mkdir(parents=True)
    (carpeta / ARCHIVO_RESULTADOS).write_text(
        json.dumps(dict(sorted((corrida.resultados_vistos if resultados is None else resultados).items())),
                   ensure_ascii=False, indent=2), encoding="utf-8")
    (carpeta / "encargo.md").write_text(encargo, encoding="utf-8")
    (carpeta / "respuesta.txt").write_text(corrida.texto_final, encoding="utf-8")
    if salida is not None:
        contenido = salida if isinstance(salida, str) else json.dumps(salida, ensure_ascii=False, indent=2)
        (carpeta / ("informe.md" if nombre == "redaccion" else "salida.json")).write_text(contenido, encoding="utf-8")
        if nombre == "redaccion":  # Para que _ultima_valida la encuentre como las demás
            (carpeta / "salida.json").write_text(json.dumps(salida, ensure_ascii=False), encoding="utf-8")
    resumen = {"subagente": nombre, "valida": salida is not None, "error": json.loads(error) if error else None,
               "costo_usd": corrida.costo_usd, "llamadas_modelo": len(corrida.mensajes_modelo),
               "max_turnos": SUBAGENTES[nombre].max_turnos, "num_turns_sdk": corrida.turnos, "fin": corrida.fin,
               "uso": corrida.uso, "llamadas": corrida.llamadas, "errores_herramienta": corrida.errores_herramienta,
               "errores_por_herramienta": corrida.errores_por_herramienta,  # 5.5: herramienta → tipo → n
               # Investigadores: los que devolvieron sus herramientas; síntesis y redacción: los que recibieron
               "fuentes": dict(sorted(fuentes.items()))}
    (carpeta / "resumen.json").write_text(json.dumps(resumen, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Corre un subagente de investigación solo (usa la API: cuesta).")
    parser.add_argument("subagente", choices=list(SUBAGENTES))
    parser.add_argument("--hallazgos", nargs="+", type=Path,
                        help="Carpetas de corridas anteriores (síntesis: datos y tickets; redacción: síntesis).")
    parser.add_argument("--si", action="store_true", help="No pedir confirmación.")
    args = parser.parse_args(argv)
    nombre = args.subagente

    try:
        hoy = fecha_de_corte()  # Todos la necesitan (#77): comprueba la base y lee el corte de metadatos
    except ErrorArranqueInvestigacion as e:
        print(e, file=sys.stderr)
        return 1
    hallazgos, fuentes_corridas, resultados_recibidos = hallazgos_para(nombre, args.hallazgos)
    pedido_encargo = encargo_de_prueba(nombre, hallazgos, fuentes_corridas, hoy=hoy)
    fuentes_recibidas = fuentes_citadas(pedido_encargo)  # Solo lo citado en los hallazgos (#77)
    encargo = armar_encargo(pedido_encargo)

    print(f"Comprobando sin costo las herramientas de {nombre}…")
    herramientas, servidores = asyncio.run(inspeccionar(opciones(nombre)))
    if problemas := comprobar_herramientas(nombre, herramientas, servidores):
        print(f"{nombre} no corre: " + "; ".join(problemas), file=sys.stderr)
        return 1
    print(f"Ve exactamente sus herramientas: {', '.join(herramientas) or 'ninguna'}.\n")
    print(encargo)
    if fallar := os.environ.get(VARIABLE_FALLAR):
        print(f"⚠️  Inyección de fallas activa ({VARIABLE_FALLAR}): {fallar} devolverá siempre no_disponible.")
    if not args.si:
        respuesta = input(f"Esto llama a la API ({SUBAGENTES[nombre].max_turnos} llamadas al modelo como máximo, tope "
                          f"{TOPE_COSTO_USD} USD). ¿Correr {nombre}? (s/n) ").strip().lower()
        if respuesta != "s":
            print("No se corrió.")
            return 0

    try:
        corrida = asyncio.run(correr(nombre, encargo))
    except FallaCorrida as f:  # 5.5 (#86)
        print(f"La corrida falló ({f.clase}, {f.tipo}): {f.mensaje}", file=sys.stderr)
        return 1
    salida, error = None, None
    try:
        salida = validar(nombre, corrida.texto_final, fuentes_vistas=set(corrida.fuentes_vistas),
                         errores_herramienta=corrida.errores_por_herramienta if SUBAGENTES[nombre].herramientas
                         else None,
                         hallazgos_recibidos=hallazgos, resultados=(corrida.resultados_vistos if SUBAGENTES[nombre]
                                                                    .herramientas else resultados_recibidos or {}))
    except ErrorSalidaSubagente as e:
        error = e.a_json()
    carpeta = REGISTROS / f"{datetime.now():%Y-%m-%d_%H%M%S}-{nombre}"
    _guardar(carpeta, nombre, encargo, corrida, salida, error,
             corrida.fuentes_vistas if SUBAGENTES[nombre].herramientas else fuentes_recibidas,
             None if SUBAGENTES[nombre].herramientas else resultados_recibidos or {})

    print(corrida.texto_final if nombre == "redaccion" or salida is None
          else json.dumps(salida, ensure_ascii=False, indent=2))
    print(f"\nFin: {corrida.fin} · llamadas al modelo: {len(corrida.mensajes_modelo)} de "
          f"{SUBAGENTES[nombre].max_turnos} · herramientas: {len(corrida.llamadas)} · costo: {corrida.costo_usd} USD")
    if corrida.errores_por_herramienta:
        print("Errores de herramienta: " + "; ".join(f"{h}: {por_tipo}" for h, por_tipo in
                                                      sorted(corrida.errores_por_herramienta.items())))
    if corrida.fin in FINES_INCOMPLETOS:
        print(f"Incompleta: terminó por un tope ({corrida.fin}).")
    print("Salida válida." if salida is not None else f"Salida inválida: {error}")
    print(f"Guardado en {carpeta.relative_to(RAIZ)}")
    return 0 if salida is not None else 2


if __name__ == "__main__":
    sys.exit(main())
