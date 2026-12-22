"""Extracción de los documentos de prueba con tool_use, y su medición (etapa 4.5, bitácora #62).

Uso: python -m extraccion.extraer [--ids F-001,D-003] [--paralelo N]

ATENCIÓN: llama a la API de Claude y cuesta (necesita ANTHROPIC_API_KEY). Antes de empezar muestra el costo estimado y
pide confirmación. No corre con pytest; la petición, el costo estimado y la comparación sí se prueban, sin API, en
tests/test_extraccion.py.

Una llamada por documento, con la herramienta de su tipo forzada (tool_choice) y strict: Claude siempre devuelve una
entrada que cumple el schema, así que lo que se mide es la lectura. Sin few-shot (4.6), sin validación ni reintentos
(4.7) y sin batches (4.8). Los resultados van a registros/extraccion/<fecha-hora>/ (fuera de git).
"""

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import config

from .comparar import ACIERTO, casos_dificiles, comparar_documento, resumir
from .generar_documentos import ARCHIVO_INDICE, DESTINO
from .schemas import HERRAMIENTAS_POR_TIPO

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_RESULTADOS = RAIZ / "registros" / "extraccion"
MAX_TOKENS = 4096
PARALELO = 4
PRECIO_ENTRADA, PRECIO_SALIDA = 0.10 / 1e6, 0.50 / 1e6  # Haiku 5.5, USD por token (como evals/conversaciones.py)
CARACTERES_POR_TOKEN = 3.5
TOKENS_FIJOS_POR_LLAMADA = 350  # Lo que la API agrega por usar herramientas
SALIDA_ESTIMADA = (400, 900)  # Tokens de salida por documento, mínimo y máximo

INSTRUCCIONES = """\
Extraes datos de documentos de una tienda en Colombia (facturas de proveedores y solicitudes de devolución de clientes)
y los registras con la herramienta indicada.

Reglas:
- Extrae lo que dice el documento. No corrijas montos ni totales, aunque no cuadren con las líneas: copia lo escrito.
- Si un dato no aparece en el documento, escribe null. No lo inventes, no lo deduzcas de otros datos y no lo calcules.
- Corrige solo errores evidentes de escaneo en el texto, como "0" en lugar de "o", "1" en lugar de "l" o "rn" en
  lugar de "m". En los montos, una "O" en lugar de "0" también es un error de escaneo.
- Escribe las fechas en formato AAAA-MM-DD y los montos en pesos enteros, sin símbolos, puntos ni centavos.
- Usa "otro" en la categoría o el motivo solo si ninguna opción de la lista corresponde. En ese caso, escribe el
  detalle con las palabras del documento. Si usas otra opción, el detalle es null.
- Las líneas o productos van en el mismo orden del documento."""


def leer_indice(carpeta: Path = DESTINO) -> list[dict]:
    return json.loads((carpeta / ARCHIVO_INDICE).read_text(encoding="utf-8"))


def leer_documento(entrada: dict, carpeta: Path = DESTINO) -> str:
    return (carpeta / f"{entrada['id']}.txt").read_text(encoding="utf-8")


def leer_respuesta(entrada: dict, carpeta: Path = DESTINO) -> dict:
    return json.loads((carpeta / f"{entrada['id']}.json").read_text(encoding="utf-8"))


def parametros_peticion(entrada: dict, texto: str) -> dict:
    """La llamada de un documento. El tipo (y con él la herramienta) sale del índice, nunca del texto."""
    herramienta = HERRAMIENTAS_POR_TIPO[entrada["tipo"]]
    return {
        "model": config.ANTHROPIC_MODEL,
        "max_tokens": MAX_TOKENS,
        "system": INSTRUCCIONES,
        "tools": [herramienta],
        "tool_choice": {"type": "tool", "name": herramienta["name"]},
        "messages": [{
            "role": "user",
            "content": f"Registra este documento con {herramienta['name']}.\n\n<documento>\n{texto}\n</documento>",
        }],
    }


def estimar_costo(documentos: list[tuple[dict, str]]) -> tuple[float, float]:
    """(mínimo, máximo) en USD, estimado sin llamar a la API: caracteres / 3,5 por token, más la salida esperada."""
    entrada = 0.0
    for indice, texto in documentos:
        p = parametros_peticion(indice, texto)
        caracteres = len(p["system"]) + len(json.dumps(p["tools"], ensure_ascii=False)) + len(p["messages"][0]["content"])
        entrada += caracteres / CARACTERES_POR_TOKEN + TOKENS_FIJOS_POR_LLAMADA
    minimo = entrada * PRECIO_ENTRADA + len(documentos) * SALIDA_ESTIMADA[0] * PRECIO_SALIDA
    maximo = entrada * PRECIO_ENTRADA + len(documentos) * SALIDA_ESTIMADA[1] * PRECIO_SALIDA
    return minimo, maximo


def extraer_documento(cliente, entrada: dict, texto: str) -> dict:
    """Una llamada. Nunca lanza: un fallo de la API o una respuesta sin la herramienta queda en "fallo" (sin reintento)."""
    import anthropic

    resultado = {"id": entrada["id"], "extraccion": None, "fallo": None, "tokens_entrada": 0, "tokens_salida": 0}
    try:
        respuesta = cliente.messages.create(**parametros_peticion(entrada, texto))
    except anthropic.APIError as e:
        resultado["fallo"] = f"error de la API: {type(e).__name__}: {e}"
        return resultado
    resultado["tokens_entrada"] = respuesta.usage.input_tokens
    resultado["tokens_salida"] = respuesta.usage.output_tokens
    nombre = HERRAMIENTAS_POR_TIPO[entrada["tipo"]]["name"]
    bloque = next((b for b in respuesta.content if b.type == "tool_use" and b.name == nombre), None)
    if respuesta.stop_reason != "tool_use" or bloque is None:
        resultado["fallo"] = f"sin llamada a {nombre} (stop_reason={respuesta.stop_reason})"
        return resultado
    resultado["extraccion"] = bloque.input
    return resultado


# --- Reporte --------------------------------------------------------------------------------------------------------


def _pct(grupo: dict) -> str:
    return f"{grupo['precision'] * 100:5.1f} % ({grupo['aciertos']}/{grupo['total']})"


def imprimir_resumen(resumen: dict, costo: float, carpeta: Path) -> None:
    print(f"\nPrecisión total: {resumen['precision_total'] * 100:.1f} % de {resumen['campos_evaluados']} campos")
    print(f"Documentos perfectos: {resumen['documentos_perfectos']}/{resumen['documentos']}"
          f" | fallos de llamada: {resumen['fallos_de_llamada']}")
    print(f"Errores por clase: {resumen['clases_de_error'] or 'ninguno'}")
    for titulo, clave in (("Por tipo", "por_tipo"), ("Por formato", "por_formato"),
                          ("Por formato de fecha", "por_formato_fecha"), ("Por formato de monto", "por_formato_monto"),
                          ("Por caso difícil", "por_caso_dificil")):
        print(f"\n{titulo}:")
        for nombre, grupo in resumen[clave].items():
            print(f"  {nombre:<24} {_pct(grupo)}")
    debiles = sorted(resumen["por_campo"].items(), key=lambda kv: kv[1]["precision"])
    print("\nCampos más débiles:")
    for nombre, grupo in [kv for kv in debiles if kv[1]["precision"] < 1][:10] or [("(ninguno)", None)]:
        print(f"  {nombre:<32} {_pct(grupo) if grupo else ''}")
    print("\nCasos difíciles:")
    for c in resumen["casos_dificiles"]:
        extra = ""
        if c["caso"] == "total_no_coincide":
            extra = f" impreso {c['impreso']}, suma {c['suma']}, extraído {c['extraido']}" + (
                " (lo corrigió)" if c["corrigio"] else "")
        elif c["caso"] == "otro":
            extra = f" usó {c['extraido']!r}, detalle {'igual' if c['detalle_ok'] else 'distinto'}: {c['detalle']!r}"
        elif c["inventados"]:
            extra = f" inventó {c['inventados']}"
        print(f"  {c['id']} {c['caso']:<18} {c['formato']:<22} {'✓' if c['ok'] else '✗'}{extra}")
    print(f"\nCosto real: {costo:.4f} USD")
    print(f"Resultados: {carpeta}")


def _errores_md(documentos: list[dict]) -> str:
    lineas = ["# Errores de la extracción", "",
              "| Documento | Tipo | Formato | Caso difícil | Campo | Esperado | Extraído | Clase |",
              "|---|---|---|---|---|---|---|---|"]
    for d in documentos:
        r = d["respuesta"]
        if d["fallo"]:
            lineas.append(f"| {r['id']} | {r['tipo']} | {r['formato']} | {r['caso_dificil'] or ''} | (llamada) | | "
                          f"{d['fallo']} | fallo_llamada |")
        for c in d["comparacion"]:
            if c["resultado"] != ACIERTO and not c["agregado"]:
                esperado = json.dumps(c["esperado"], ensure_ascii=False)
                extraido = json.dumps(c["extraido"], ensure_ascii=False)
                lineas.append(f"| {r['id']} | {r['tipo']} | {r['formato']} | {r['caso_dificil'] or ''} | {c['campo']} "
                              f"| {esperado} | {extraido} | {c['resultado']} |")
    return "\n".join(lineas) + "\n"


def guardar(documentos: list[dict], resumen: dict, costo: float) -> Path:
    carpeta = CARPETA_RESULTADOS / datetime.now().strftime("%Y%m%d-%H%M%S")
    carpeta.mkdir(parents=True, exist_ok=True)
    extracciones = {d["respuesta"]["id"]: {"extraccion": d["extraccion"], "fallo": d["fallo"]} for d in documentos}
    (carpeta / "extracciones.json").write_text(json.dumps(extracciones, indent=2, ensure_ascii=False), encoding="utf-8")
    (carpeta / "resumen.json").write_text(
        json.dumps(resumen | {"costo_usd": round(costo, 5), "modelo": config.ANTHROPIC_MODEL}, indent=2,
                   ensure_ascii=False), encoding="utf-8")
    (carpeta / "errores.md").write_text(_errores_md(documentos), encoding="utf-8")
    return carpeta


def confirmar_costo(documentos: list[tuple[dict, str]]) -> bool:
    minimo, maximo = estimar_costo(documentos)
    print(f"Modelo: {config.ANTHROPIC_MODEL} | documentos: {len(documentos)}")
    print(f"Costo estimado: entre {minimo:.3f} y {maximo:.3f} USD")
    try:
        return input("Llama a la API de Claude y cuesta. ¿Continuar? (s/n) ").strip().lower() == "s"
    except EOFError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extracción de los documentos de prueba (usa la API: cuesta).")
    parser.add_argument("--ids", help="Solo estos documentos, separados por comas (ej. F-001,D-003)")
    parser.add_argument("--paralelo", type=int, default=PARALELO, help="Llamadas a la vez (por defecto 4)")
    args = parser.parse_args(argv)

    indice = leer_indice()
    if args.ids:
        pedidos = {i.strip() for i in args.ids.split(",") if i.strip()}
        desconocidos = pedidos - {e["id"] for e in indice}
        if desconocidos:
            print(f"No existen: {', '.join(sorted(desconocidos))}")
            return 2
        indice = [e for e in indice if e["id"] in pedidos]
    documentos = [(e, leer_documento(e)) for e in indice]
    if not confirmar_costo(documentos):
        print("Cancelado: no se llamó a la API.")
        return 1

    import anthropic

    cliente = anthropic.Anthropic(api_key=config.requerir_api_key())
    with ThreadPoolExecutor(max_workers=max(1, args.paralelo)) as grupo:
        extraidos = list(grupo.map(lambda par: extraer_documento(cliente, *par), documentos))

    resultados = []
    for (entrada, _), extraido in zip(documentos, extraidos):  # El orden es el del índice
        respuesta = leer_respuesta(entrada)
        resultados.append({
            "respuesta": respuesta,
            "extraccion": extraido["extraccion"],
            "fallo": extraido["fallo"],
            "comparacion": comparar_documento(respuesta, extraido["extraccion"]),
            "casos": casos_dificiles(respuesta, extraido["extraccion"]),
        })
    costo = sum(x["tokens_entrada"] * PRECIO_ENTRADA + x["tokens_salida"] * PRECIO_SALIDA for x in extraidos)
    resumen = resumir(resultados)
    carpeta = guardar(resultados, resumen, costo)
    imprimir_resumen(resumen, costo, carpeta)
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
