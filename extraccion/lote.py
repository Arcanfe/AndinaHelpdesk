"""Extracción por lotes con la Message Batches API y guardado en la base (etapa 4.8, bitácora #66).

Uso: python -m extraccion.lote [--ids F-001,D-003] [--retomar <id_de_lote>] [--base RUTA] [--intervalo 30]

ATENCIÓN: llama a la API de Claude y cuesta (la mitad que la extracción síncrona: los lotes cobran el 50 %). Antes de
enviar muestra el costo estimado y pide confirmación. No corre con pytest: tests/test_lote.py lo prueba con un cliente
falso.

La misma lógica de la 4.7, con otro transporte:
- Fase 1: un lote con todos los documentos (custom_id = id del documento), con la petición de la 4.6.
- Fase 2: se valida (4.7) y los documentos con fallas van en un segundo lote con su reintento (tool_result con
  is_error). Un solo reintento; el estado final es valido, corregido_en_reintento o revision_humana.
- En cada fase, las solicitudes que el lote devuelve como errored (salvo invalid_request_error), expired o canceled se
  reenvían en un lote nuevo, solo ellas, como máximo MAX_REENVIOS veces. Los resultados se recogen por custom_id, sin
  suponer el orden.
- El estado de la corrida (ids de los lotes, resultados ya recogidos) se guarda en registros/extraccion/lotes/ apenas se
  crea cada lote: --retomar <id> sigue desde donde quedó sin volver a enviar lo que ya se envió.
- Al final guarda cada documento en las tablas de la base (extraccion/repositorio.py) y escribe en
  registros/extraccion/lote-<fecha-hora>/ el reporte de la 4.7 más revision_humana.md, con una muestra estratificada.
"""

import argparse
import json
import random
import sys
import time
from datetime import datetime
from pathlib import Path

import config
from base_datos.conexion import ErrorBaseDatos, conectar, verificar

from . import extraer
from .extraer import (
    FECHA_RECEPCION,
    REVISION,
    aplicar_primer_intento,
    aplicar_reintento,
    llamada_fallida,
    interpretar_mensaje,
    nuevo_resultado,
    parametros_peticion,
    parametros_reintento,
)
from .generar_documentos import FORMATOS, TIPOS
from .repositorio import contar_por_estado, guardar_resultado
from .schemas import HERRAMIENTAS_POR_TIPO

CARPETA_LOTES = extraer.CARPETA_RESULTADOS / "lotes"
DESCUENTO_LOTE = 0.5  # La Batches API cobra la mitad de los tokens
MAX_REENVIOS = 2  # Rondas de reenvío por fase: un lote con lo que falló, como mucho dos veces
INTERVALO = 30  # Segundos entre consultas del estado de un lote
SEMILLA_MUESTRA = 4408
FASES = ("extraccion", "reintento")
# Las 3 corridas sin lote de la #65, para comparar el costo.
CORRIDAS_SIN_LOTE = ("20261222-143611", "20261222-143638", "20261222-143706")


# --- Estado de la corrida (para retomar) ------------------------------------------------------------------------------


def _lotes(carpeta: Path | None) -> Path:
    return carpeta if carpeta is not None else CARPETA_LOTES  # Se resuelve al llamar: las pruebas la cambian


def ruta_estado(lote_id: str, carpeta: Path | None = None) -> Path:
    return _lotes(carpeta) / f"{lote_id}.json"


def guardar_estado(estado: dict, carpeta: Path | None = None) -> None:
    """Escribe el estado completo; el archivo se llama como el primer lote de la corrida."""
    carpeta = _lotes(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    temporal = ruta_estado(estado["lotes"][0]["id"], carpeta).with_suffix(".tmp")
    temporal.write_text(json.dumps(estado, indent=2, ensure_ascii=False), encoding="utf-8")
    temporal.replace(ruta_estado(estado["lotes"][0]["id"], carpeta))  # Reemplazo atómico: nunca queda a medias


def buscar_estado(lote_id: str, carpeta: Path | None = None) -> dict:
    """El estado de la corrida que contiene ese lote (el primero o cualquiera de sus reenvíos)."""
    carpeta = _lotes(carpeta)
    for archivo in sorted(carpeta.glob("*.json")):
        estado = json.loads(archivo.read_text(encoding="utf-8"))
        if any(lote["id"] == lote_id for lote in estado["lotes"]):
            return estado
    raise FileNotFoundError(f"No hay una corrida guardada con el lote {lote_id} en {carpeta}")


def nuevo_estado(ids: list[str]) -> dict:
    return {"ids": ids, "lotes": [], "respuestas": {f: {} for f in FASES}, "inicio": None, "fin": None}


# --- Una fase: enviar, esperar, recoger y reenviar lo que falló --------------------------------------------------------


def esperar_lote(cliente, lote_id: str, *, esperar, intervalo: float) -> None:
    while True:
        lote = cliente.messages.batches.retrieve(lote_id)
        if lote.processing_status == "ended":
            return
        cuentas = getattr(lote, "request_counts", None)
        if cuentas is not None:
            print(f"  {lote_id}: {lote.processing_status} (procesando {cuentas.processing}, listas {cuentas.succeeded})")
        esperar(intervalo)


def interpretar_resultado(resultado, nombre: str) -> dict:
    """Un resultado del lote -> {llamada, reenviar}. Reenviar solo lo que puede salir bien al enviarlo de nuevo."""
    tipo = resultado.result.type
    if tipo == "succeeded":
        return {"llamada": interpretar_mensaje(resultado.result.message, nombre), "reenviar": False}
    if tipo == "errored":
        error = resultado.result.error.error
        motivo = f"lote: errored ({error.type}): {getattr(error, 'message', '')}"
        # Una petición inválida fallaría igual: no se reenvía. Un error del servidor o de sobrecarga, sí.
        return {"llamada": llamada_fallida(motivo), "reenviar": error.type != "invalid_request_error"}
    return {"llamada": llamada_fallida(f"lote: {tipo}"), "reenviar": True}  # expired o canceled


def ejecutar_fase(cliente, estado: dict, fase: str, peticiones: dict[str, dict], nombres: dict[str, str], *,
                  esperar=time.sleep, intervalo: float = INTERVALO, carpeta: Path | None = None) -> dict[str, dict]:
    """Lleva una fase hasta el final: {custom_id: {llamada, reenviar, lote}} con una respuesta por petición.

    Si hay un lote de esta fase sin recoger (al retomar), lo espera: nunca lo vuelve a enviar.
    """
    respuestas = estado["respuestas"][fase]
    while True:
        pendiente = next((l for l in estado["lotes"] if l["fase"] == fase and not l["recogido"]), None)
        if pendiente is None:
            faltan = [c for c in peticiones if c not in respuestas or respuestas[c]["reenviar"]]
            enviados = sum(1 for l in estado["lotes"] if l["fase"] == fase)
            if not faltan:
                break
            if enviados > MAX_REENVIOS:  # Ya hubo el lote original y MAX_REENVIOS reenvíos
                for c in faltan:
                    respuestas[c]["reenviar"] = False
                    respuestas[c]["llamada"]["fallo"] += f" (sin más reenvíos tras {enviados} lotes)"
                guardar_estado(estado, carpeta)
                break
            lote = cliente.messages.batches.create(
                requests=[{"custom_id": c, "params": peticiones[c]} for c in faltan])
            if estado["inicio"] is None:
                estado["inicio"] = time.time()
            pendiente = {"id": lote.id, "fase": fase, "ronda": enviados, "custom_ids": faltan, "recogido": False}
            estado["lotes"].append(pendiente)
            guardar_estado(estado, carpeta)  # Antes de esperar: si el programa se cierra, se puede retomar
            print(f"Lote {lote.id} ({fase}, ronda {enviados}): {len(faltan)} solicitudes")
        esperar_lote(cliente, pendiente["id"], esperar=esperar, intervalo=intervalo)
        recibidos = set()
        for resultado in cliente.messages.batches.results(pendiente["id"]):  # En cualquier orden
            custom_id = resultado.custom_id
            if custom_id not in pendiente["custom_ids"]:
                continue
            respuestas[custom_id] = interpretar_resultado(resultado, nombres[custom_id]) | {"lote": pendiente["id"]}
            recibidos.add(custom_id)
        for custom_id in set(pendiente["custom_ids"]) - recibidos:  # Sin resultado: se trata como no procesada
            respuestas[custom_id] = {"llamada": llamada_fallida("lote: sin resultado"), "reenviar": True,
                                     "lote": pendiente["id"]}
        pendiente["recogido"] = True
        guardar_estado(estado, carpeta)
    return respuestas


# --- La corrida completa -----------------------------------------------------------------------------------------------


def procesar(cliente, documentos: list[tuple[dict, str]], estado: dict, *, esperar=time.sleep,
             intervalo: float = INTERVALO, carpeta: Path | None = None) -> list[dict]:
    """Las dos fases. Devuelve un resultado por documento (como extraer_documento), en el orden de documentos."""
    hoy = FECHA_RECEPCION
    nombres = {e["id"]: HERRAMIENTAS_POR_TIPO[e["tipo"]]["name"] for e, _ in documentos}
    peticiones = {e["id"]: parametros_peticion(e, texto) for e, texto in documentos}
    primeras = ejecutar_fase(cliente, estado, "extraccion", peticiones, nombres,
                             esperar=esperar, intervalo=intervalo, carpeta=carpeta)

    resultados, reintentos = {}, {}
    for entrada, _ in documentos:
        id_ = entrada["id"]
        resultados[id_] = nuevo_resultado(id_)
        resultados[id_]["lote"] = primeras[id_].get("lote")
        if aplicar_primer_intento(resultados[id_], primeras[id_]["llamada"], entrada["tipo"], hoy=hoy):
            reintentos[id_] = parametros_reintento(peticiones[id_], resultados[id_])

    if reintentos:
        segundas = ejecutar_fase(cliente, estado, "reintento", reintentos, nombres,
                                 esperar=esperar, intervalo=intervalo, carpeta=carpeta)
        for entrada, _ in documentos:
            id_ = entrada["id"]
            if id_ in reintentos:
                aplicar_reintento(resultados[id_], segundas[id_]["llamada"], entrada["tipo"], hoy=hoy)
                resultados[id_]["lote"] = segundas[id_].get("lote")
    if estado["fin"] is None:
        estado["fin"] = time.time()
        if estado["lotes"]:
            guardar_estado(estado, carpeta)
    return [resultados[e["id"]] for e, _ in documentos]


def guardar_en_base(ruta: Path, documentos: list[tuple[dict, str]], resultados: list[dict], *,
                    ahora: datetime) -> None:
    with conectar(ruta) as con:
        for (entrada, _), resultado in zip(documentos, resultados, strict=True):
            guardar_resultado(con, entrada, resultado, lote_id=resultado.get("lote"), ahora=ahora)


# --- Revisión humana ---------------------------------------------------------------------------------------------------


def muestra_estratificada(documentos: list[dict], semilla: int = SEMILLA_MUESTRA) -> dict[tuple[str, str], str | None]:
    """1 documento válido (valido o corregido_en_reintento) por cada tipo × formato; None si el grupo no tiene.

    documentos: [{id, tipo, formato, estado}]. Determinista: la misma semilla da la misma muestra.
    """
    rng = random.Random(semilla)
    muestra = {}
    for tipo in TIPOS:
        for formato in FORMATOS:
            validos = sorted(d["id"] for d in documentos
                             if d["tipo"] == tipo and d["formato"] == formato and d["estado"] != REVISION)
            muestra[(tipo, formato)] = rng.choice(validos) if validos else None
    return muestra


def _bloque_json(valor) -> list[str]:
    return ["```json", json.dumps(valor, indent=2, ensure_ascii=False), "```"]


def reporte_revision(documentos: list[tuple[dict, str]], resultados: list[dict]) -> str:
    """Markdown para una persona: los documentos en revision_humana con sus fallas y la muestra de los válidos.

    No muestra la respuesta correcta: quien revisa compara lo extraído con el documento, sin sesgo.
    """
    por_id = {e["id"]: (e, r) for (e, _), r in zip(documentos, resultados, strict=True)}
    lineas = ["# Revisión humana de la extracción", "",
              "Compara lo extraído con el documento original (`extraccion/docs/<id>.txt`).", "",
              "## Documentos en revisión humana", ""]
    en_revision = [(e, r) for e, r in por_id.values() if r["estado"] == REVISION]
    if not en_revision:
        lineas += ["Ninguno.", ""]
    for entrada, resultado in en_revision:
        lineas += [f"### {entrada['id']} ({entrada['tipo']}, {entrada['formato']})", "",
                   f"Documento: `extraccion/docs/{entrada['id']}.txt`", "", "Fallas:", ""]
        lineas += [f"- {f}" for f in resultado["fallas_finales"]] + [""]
        lineas += (["Extraído:", "", *_bloque_json(resultado["extraccion"]), ""] if resultado["extraccion"]
                   else ["Sin datos extraídos.", ""])
    muestra = muestra_estratificada([{"id": e["id"], "tipo": e["tipo"], "formato": e["formato"],
                                      "estado": r["estado"]} for e, r in por_id.values()])
    lineas += ["## Muestra estratificada de los válidos", "",
               "Un documento por cada tipo y formato, elegido al azar con semilla fija, para revisar que la precisión "
               "se mantiene en cada grupo. Anota en cada uno si lo extraído coincide con el documento.", ""]
    for (tipo, formato), id_ in muestra.items():
        if id_ is None:
            lineas += [f"### {tipo} / {formato}: sin documentos válidos en este grupo", ""]
            continue
        entrada, resultado = por_id[id_]
        lineas += [f"### {tipo} / {formato}: {id_} ({resultado['estado']})", "",
                   f"Documento: `extraccion/docs/{id_}.txt`", "", *_bloque_json(resultado["extraccion"]), "",
                   "- [ ] Coincide con el documento", ""]
    return "\n".join(lineas)


# --- Costo y salida ----------------------------------------------------------------------------------------------------


def costo_lote(resultado: dict) -> float:
    return extraer.costo_de(resultado) * DESCUENTO_LOTE


def estimar_costo_lote(documentos: list[tuple[dict, str]]) -> tuple[float, float]:
    minimo, maximo = extraer.estimar_costo(documentos)
    return minimo * DESCUENTO_LOTE, maximo * DESCUENTO_LOTE


def costos_sin_lote(carpeta: Path | None = None) -> dict[str, float]:
    carpeta = carpeta if carpeta is not None else extraer.CARPETA_RESULTADOS
    costos = {}
    for nombre in CORRIDAS_SIN_LOTE:
        archivo = carpeta / nombre / "resumen.json"
        if archivo.is_file():
            costos[nombre] = json.loads(archivo.read_text(encoding="utf-8"))["costo_usd"]
    return costos


def confirmar(documentos: list[tuple[dict, str]]) -> bool:
    minimo, maximo = estimar_costo_lote(documentos)
    print(f"Modelo: {config.ANTHROPIC_MODEL} | documentos: {len(documentos)} | lote (50 % del precio)")
    print(f"Costo estimado: entre {minimo:.3f} y {maximo:.3f} USD (sin reintentos / con un reintento en todos)")
    try:
        return input("Envía lotes a la API de Claude y cuesta. ¿Continuar? (s/n) ").strip().lower() == "s"
    except EOFError:
        return False


def _documentos(ids: list[str] | None) -> list[tuple[dict, str]]:
    indice = extraer.leer_indice()
    if ids is not None:
        conocidos = {e["id"] for e in indice}
        desconocidos = set(ids) - conocidos
        if desconocidos:
            raise ValueError(f"No existen: {', '.join(sorted(desconocidos))}")
        indice = [e for e in indice if e["id"] in set(ids)]
    return [(e, extraer.leer_documento(e)) for e in indice]


def main(argv: list[str] | None = None, *, cliente=None, esperar=time.sleep) -> int:
    parser = argparse.ArgumentParser(description="Extracción por lotes (Message Batches API; cuesta).")
    parser.add_argument("--ids", help="Solo estos documentos, separados por comas (ej. F-001,D-003)")
    parser.add_argument("--retomar", metavar="ID_DE_LOTE", help="Sigue una corrida guardada, sin reenviar sus lotes")
    parser.add_argument("--base", type=Path, default=config.RUTA_BD, help="Base de datos (por defecto andina.db)")
    parser.add_argument("--intervalo", type=float, default=INTERVALO, help="Segundos entre consultas (por defecto 30)")
    args = parser.parse_args(argv)

    try:
        verificar(args.base)  # Antes de cualquier llamada: sin las tablas, no se envía nada
    except ErrorBaseDatos as e:
        print(e)
        return 2

    if args.retomar:
        try:
            estado = buscar_estado(args.retomar)
        except FileNotFoundError as e:
            print(e)
            return 2
        documentos = _documentos(estado["ids"])
        print(f"Retomando la corrida del lote {estado['lotes'][0]['id']} ({len(documentos)} documentos)")
    else:
        try:
            documentos = _documentos([i.strip() for i in args.ids.split(",") if i.strip()] if args.ids else None)
        except ValueError as e:
            print(e)
            return 2
        if not confirmar(documentos):
            print("Cancelado: no se envió ningún lote.")
            return 1
        estado = nuevo_estado([e["id"] for e, _ in documentos])

    if cliente is None:
        import anthropic

        cliente = anthropic.Anthropic(api_key=config.requerir_api_key())
    resultados = procesar(cliente, documentos, estado, esperar=esperar, intervalo=args.intervalo)
    guardar_en_base(args.base, documentos, resultados, ahora=datetime.now())

    filas = extraer.armar_resultados(documentos, resultados)
    resumen = extraer.resumir(filas)
    validacion = extraer.resumir_validacion(filas, resultados)
    costo = sum(costo_lote(r) for r in resultados)
    duracion = (estado["fin"] - estado["inicio"]) if estado["inicio"] and estado["fin"] else 0.0
    sin_lote = costos_sin_lote()
    extra = {
        "variante": "lote (fechas+ejemplos, validación y reintento)",
        "lotes": [{k: l[k] for k in ("id", "fase", "ronda")} | {"solicitudes": len(l["custom_ids"])}
                  for l in estado["lotes"]],
        "duracion_s": round(duracion, 1),
        "descuento_lote": DESCUENTO_LOTE,
        "validacion": validacion,
        "costo_sin_lote_65": sin_lote,
    }
    carpeta = extraer.guardar(filas, resumen, costo, extra, prefijo="lote-")
    (carpeta / "revision_humana.md").write_text(reporte_revision(documentos, resultados), encoding="utf-8")
    with conectar(args.base) as con:
        en_base = contar_por_estado(con)

    extraer.imprimir_resumen(resumen, costo, carpeta)
    extraer.imprimir_validacion(validacion, resumen)
    print(f"\nLotes: {', '.join(f'{l['id']} ({l['fase']}, {len(l['custom_ids'])})' for l in estado['lotes'])}")
    print(f"Tiempo: {duracion / 60:.1f} min desde el primer lote")
    if sin_lote:
        promedio = sum(sin_lote.values()) / len(sin_lote)
        print(f"Costo sin lote (#65): {' / '.join(f'{c:.4f}' for c in sin_lote.values())} USD; promedio "
              f"{promedio:.4f}. Con lote: {costo:.4f} USD ({costo / promedio * 100:.0f} %)")
    print(f"En la base ({args.base.name}): {en_base}")
    print(f"Revisión humana: {carpeta / 'revision_humana.md'}")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
