"""Extracción de los documentos de prueba con tool_use, y su medición (etapa 4.5, bitácora #62).

Uso: python -m extraccion.extraer [--ids F-001,D-003] [--paralelo N] [--sin-ejemplos] [--comparar-con CARPETA]

ATENCIÓN: llama a la API de Claude y cuesta (necesita ANTHROPIC_API_KEY). Antes de empezar muestra el costo estimado y
pide confirmación. No corre con pytest; la petición, el costo estimado y la comparación sí se prueban, sin API, en
tests/test_extraccion.py.

Una llamada por documento, con la herramienta de su tipo forzada (tool_choice) y strict: Claude siempre devuelve una
entrada que cumple el schema, así que lo que se mide es la lectura. Desde la 4.6 (#63), las instrucciones fijan el orden
día/mes/año y, por defecto, cada llamada lleva ejemplos few-shot de su tipo (extraccion/ejemplos.py); --sin-ejemplos
los quita. Desde la 4.7 (#65), lo extraído se valida en código (extraccion/validar.py); si hay fallas, se le devuelven
al modelo en un tool_result con is_error y se reintenta UNA vez. Cada documento termina en valido,
corregido_en_reintento o revision_humana. Sin batches (4.8). Los resultados van a registros/extraccion/<fecha-hora>/
(fuera de git); --comparar-con compara documento por documento con otra corrida.
"""

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

import config

from .comparar import ACIERTO, casos_dificiles, comparar_corridas, comparar_documento, resumir
from .ejemplos import ejemplos_del_tipo
from .generar_documentos import ARCHIVO_INDICE, DESTINO
from .schemas import HERRAMIENTAS_POR_TIPO
from .validar import validar

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_RESULTADOS = RAIZ / "registros" / "extraccion"
MAX_TOKENS = 4096
PARALELO = 4
PRECIO_ENTRADA, PRECIO_SALIDA = 0.10 / 1e6, 0.50 / 1e6  # Haiku 5.5, USD por token (como evals/conversaciones.py)
CARACTERES_POR_TOKEN = 3.5
TOKENS_FIJOS_POR_LLAMADA = 350  # Lo que la API agrega por usar herramientas
SALIDA_ESTIMADA = (400, 900)  # Tokens de salida por documento, mínimo y máximo
MAX_REINTENTOS = 1  # Un documento que sigue fallando después va a revisión humana: no se reintenta sin fin
# "Hoy" de la evaluación: el día en que se "recibieron" los documentos de prueba (fijo, como sus fechas). La última
# solicitud de los documentos es del 2026-12-17. La app pasaría la fecha real.
FECHA_RECEPCION = date(2026, 12, 20)

VALIDO, CORREGIDO, REVISION = "valido", "corregido_en_reintento", "revision_humana"
ESTADOS = (VALIDO, CORREGIDO, REVISION)

INSTRUCCIONES = """\
Extraes datos de documentos de una tienda en Colombia (facturas de proveedores y solicitudes de devolución de clientes)
y los registras con la herramienta indicada.

Reglas:
- Extrae lo que dice el documento. No corrijas montos ni totales, aunque no cuadren con las líneas: copia lo escrito.
- Si un dato no aparece en el documento, escribe null. No lo inventes, no lo deduzcas de otros datos y no lo calcules.
- Corrige solo errores evidentes de escaneo en el texto, como "0" en lugar de "o", "1" en lugar de "l" o "rn" en
  lugar de "m". En los montos, una "O" en lugar de "0" también es un error de escaneo.
- Escribe las fechas en formato AAAA-MM-DD y los montos en pesos enteros, sin símbolos, puntos ni centavos.
- Las fechas con barras (como 07/11/2026) están en orden día/mes/año, como se escriben en Colombia: 07/11/2026 es el
  7 de noviembre de 2026, no el 11 de julio.
- Usa "otro" en la categoría o el motivo solo si ninguna opción de la lista corresponde. En ese caso, escribe el
  detalle con las palabras del documento. Si usas otra opción, el detalle es null.
- Las líneas o productos van en el mismo orden del documento."""


def leer_indice(carpeta: Path = DESTINO) -> list[dict]:
    return json.loads((carpeta / ARCHIVO_INDICE).read_text(encoding="utf-8"))


def leer_documento(entrada: dict, carpeta: Path = DESTINO) -> str:
    return (carpeta / f"{entrada['id']}.txt").read_text(encoding="utf-8")


def leer_respuesta(entrada: dict, carpeta: Path = DESTINO) -> dict:
    return json.loads((carpeta / f"{entrada['id']}.json").read_text(encoding="utf-8"))


def _mensaje_documento(nombre_herramienta: str, texto: str) -> dict:
    return {
        "role": "user",
        "content": f"Registra este documento con {nombre_herramienta}.\n\n<documento>\n{texto}\n</documento>",
    }


def mensajes_de_ejemplos(tipo: str) -> list[dict]:
    """Cada ejemplo como un turno ya resuelto: documento -> llamada con la respuesta correcta -> "Registrado."."""
    nombre = HERRAMIENTAS_POR_TIPO[tipo]["name"]
    mensajes = []
    for n, ejemplo in enumerate(ejemplos_del_tipo(tipo), start=1):
        id_ = f"ejemplo_{n}"
        mensajes += [
            _mensaje_documento(nombre, ejemplo["texto"]),
            {"role": "assistant", "content": [
                {"type": "tool_use", "id": id_, "name": nombre, "input": ejemplo["respuesta"]["esperado"]}
            ]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": id_, "content": "Registrado."}]},
        ]
    return mensajes


def parametros_peticion(entrada: dict, texto: str, *, con_ejemplos: bool = True) -> dict:
    """La llamada de un documento. El tipo (y con él la herramienta y los ejemplos) sale del índice, nunca del texto."""
    herramienta = HERRAMIENTAS_POR_TIPO[entrada["tipo"]]
    ejemplos = mensajes_de_ejemplos(entrada["tipo"]) if con_ejemplos else []
    return {
        "model": config.ANTHROPIC_MODEL,
        "max_tokens": MAX_TOKENS,
        "system": INSTRUCCIONES,
        "tools": [herramienta],
        "tool_choice": {"type": "tool", "name": herramienta["name"]},
        "messages": [*ejemplos, _mensaje_documento(herramienta["name"], texto)],
    }


def estimar_costo(documentos: list[tuple[dict, str]], *, con_ejemplos: bool = True) -> tuple[float, float]:
    """(mínimo, máximo) en USD, estimado sin llamar a la API: caracteres / 3,5 por token, más la salida esperada.

    Cuenta todos los mensajes: los ejemplos se pagan como entrada en cada llamada. El mínimo supone que ningún documento
    se reintenta; el máximo, que todos se reintentan una vez (el reintento reenvía la conversación, más la primera
    respuesta y las fallas).
    """
    entrada = 0.0
    for indice, texto in documentos:
        p = parametros_peticion(indice, texto, con_ejemplos=con_ejemplos)
        caracteres = (len(p["system"]) + len(json.dumps(p["tools"], ensure_ascii=False))
                      + len(json.dumps(p["messages"], ensure_ascii=False)))
        entrada += caracteres / CARACTERES_POR_TOKEN + TOKENS_FIJOS_POR_LLAMADA
    n = len(documentos)
    minimo = entrada * PRECIO_ENTRADA + n * SALIDA_ESTIMADA[0] * PRECIO_SALIDA
    reintentos = (entrada + n * (SALIDA_ESTIMADA[1] + 150)) * PRECIO_ENTRADA + n * SALIDA_ESTIMADA[1] * PRECIO_SALIDA
    maximo = entrada * PRECIO_ENTRADA + n * SALIDA_ESTIMADA[1] * PRECIO_SALIDA + reintentos
    return minimo, maximo


def mensajes_reintento(bloque: dict, fallas: list[str]) -> list[dict]:
    """Lo que se agrega a la conversación para reintentar: la llamada del modelo y su resultado con is_error.

    El mensaje dice qué falló, con los números, y pide releer el documento. Si el documento realmente dice esos valores,
    se mantienen: la validación detecta incoherencias, pero no sabe si el error es de lectura o del documento.
    """
    lista = "\n".join(f"- {f}" for f in fallas)
    return [
        {"role": "assistant", "content": [
            {"type": "tool_use", "id": bloque["id"], "name": bloque["name"], "input": bloque["input"]}
        ]},
        {"role": "user", "content": [{
            "type": "tool_result",
            "tool_use_id": bloque["id"],
            "is_error": True,
            "content": (
                f"La validación encontró estas incoherencias en los datos registrados:\n{lista}\n\n"
                f"Relee el documento y vuelve a llamar {bloque['name']} con todos los campos. Si leíste mal algún "
                "valor, corrígelo. Si el documento realmente dice esos valores, mantenlos tal como están escritos: "
                "no los cambies para que las cuentas cuadren."
            ),
        }]},
    ]


def interpretar_mensaje(respuesta, nombre: str) -> dict:
    """Lo que importa de una respuesta de la API: el bloque tool_use de la herramienta, o por qué no está, y los tokens.

    La usan la llamada síncrona y el lote (4.8): la respuesta de un lote es el mismo Message.
    """
    llamada = {"bloque": None, "fallo": None,
               "tokens_entrada": respuesta.usage.input_tokens, "tokens_salida": respuesta.usage.output_tokens}
    bloque = next((b for b in respuesta.content if b.type == "tool_use" and b.name == nombre), None)
    if respuesta.stop_reason != "tool_use" or bloque is None:
        llamada["fallo"] = f"sin llamada a {nombre} (stop_reason={respuesta.stop_reason})"
        return llamada
    llamada["bloque"] = {"id": bloque.id, "name": bloque.name, "input": bloque.input}
    return llamada


def llamada_fallida(motivo: str) -> dict:
    """Una llamada que no dio respuesta (error de la API, o en un lote: errored, expired o canceled)."""
    return {"bloque": None, "fallo": motivo, "tokens_entrada": 0, "tokens_salida": 0}


def _llamar(cliente, parametros: dict, nombre: str) -> dict:
    """Una llamada. Nunca lanza: un fallo de la API o una respuesta sin la herramienta queda en "fallo"."""
    import anthropic

    try:
        respuesta = cliente.messages.create(**parametros)
    except anthropic.APIError as e:
        return llamada_fallida(f"error de la API: {type(e).__name__}: {e}")
    return interpretar_mensaje(respuesta, nombre)


def nuevo_resultado(id_: str) -> dict:
    return {"id": id_, "extraccion": None, "primer_intento": None, "fallo": None, "estado": REVISION,
            "fallas_iniciales": [], "fallas_finales": [], "llamadas": 0, "bloque": None,
            "tokens_entrada": 0, "tokens_salida": 0, "tokens_entrada_reintento": 0, "tokens_salida_reintento": 0}


def aplicar_primer_intento(resultado: dict, llamada: dict, tipo: str, *, hoy: date) -> bool:
    """Registra el primer intento y lo valida. Devuelve True si hay que reintentar (hay fallas de significado).

    Una llamada fallida queda en revision_humana y no se reintenta: es un error de transporte, no de significado.
    """
    resultado["llamadas"] += 1
    resultado["tokens_entrada"] += llamada["tokens_entrada"]
    resultado["tokens_salida"] += llamada["tokens_salida"]
    if llamada["fallo"]:
        resultado["fallo"] = llamada["fallo"]
        resultado["fallas_finales"] = [f"La llamada falló: {llamada['fallo']}"]
        resultado["estado"] = REVISION
        return False
    bloque = llamada["bloque"]
    resultado["bloque"] = bloque
    resultado["primer_intento"] = resultado["extraccion"] = bloque["input"]
    fallas = validar(tipo, bloque["input"], hoy=hoy)
    resultado["fallas_iniciales"] = resultado["fallas_finales"] = fallas
    resultado["estado"] = REVISION if fallas else VALIDO
    return bool(fallas)


def aplicar_reintento(resultado: dict, llamada: dict, tipo: str, *, hoy: date) -> None:
    """Registra el reintento y decide el estado final: corregido_en_reintento o revision_humana. No hay otro."""
    resultado["llamadas"] += 1
    resultado["tokens_entrada_reintento"] += llamada["tokens_entrada"]
    resultado["tokens_salida_reintento"] += llamada["tokens_salida"]
    if llamada["fallo"]:  # Queda el primer intento, con sus fallas, para revisión
        resultado["fallas_finales"] = [*resultado["fallas_iniciales"],
                                       f"El reintento no se pudo hacer: {llamada['fallo']}"]
        resultado["estado"] = REVISION
        return
    resultado["bloque"] = llamada["bloque"]
    resultado["extraccion"] = llamada["bloque"]["input"]
    fallas = validar(tipo, resultado["extraccion"], hoy=hoy)
    resultado["fallas_finales"] = fallas
    resultado["estado"] = REVISION if fallas else CORREGIDO


def parametros_reintento(parametros: dict, resultado: dict) -> dict:
    """La misma petición con la conversación del reintento: la llamada del modelo y su tool_result con is_error."""
    return {**parametros,
            "messages": [*parametros["messages"], *mensajes_reintento(resultado["bloque"], resultado["fallas_iniciales"])]}


def extraer_documento(cliente, entrada: dict, texto: str, *, hoy: date, con_ejemplos: bool = True) -> dict:
    """Extrae, valida y, si hay fallas, reintenta como máximo MAX_REINTENTOS veces. Nunca lanza.

    Estado final: valido (sin fallas al primer intento), corregido_en_reintento (el reintento ya no tiene fallas) o
    revision_humana (siguen las fallas, o una llamada falló). Una llamada que falla (API o sin herramienta) no se
    reintenta aquí: es un error de transporte, no de significado.
    """
    tipo = entrada["tipo"]
    nombre = HERRAMIENTAS_POR_TIPO[tipo]["name"]
    parametros = parametros_peticion(entrada, texto, con_ejemplos=con_ejemplos)
    resultado = nuevo_resultado(entrada["id"])
    if not aplicar_primer_intento(resultado, _llamar(cliente, parametros, nombre), tipo, hoy=hoy):
        return resultado
    for _ in range(MAX_REINTENTOS):
        aplicar_reintento(resultado, _llamar(cliente, parametros_reintento(parametros, resultado), nombre), tipo, hoy=hoy)
        if resultado["estado"] == CORREGIDO:
            break
    return resultado  # Si sigue con fallas: revision_humana, sin más reintentos


def costo_de(extraido: dict, *, solo_reintento: bool = False) -> float:
    entrada = extraido["tokens_entrada_reintento"] + (0 if solo_reintento else extraido["tokens_entrada"])
    salida = extraido["tokens_salida_reintento"] + (0 if solo_reintento else extraido["tokens_salida"])
    return entrada * PRECIO_ENTRADA + salida * PRECIO_SALIDA


def resumir_validacion(resultados: list[dict], extraidos: list[dict]) -> dict:
    """Qué hizo la validación en una corrida: estados, qué activó el reintento, qué arregló y qué empeoró.

    "Arregló" y "empeoró" comparan el primer intento con la extracción final, campo por campo, contra la respuesta
    correcta (comparar_corridas): así se ve si el reintento ayudó, no solo si la validación quedó contenta.
    """
    primeros = {r["respuesta"]["id"]: comparar_documento(r["respuesta"], x["primer_intento"])
                for r, x in zip(resultados, extraidos)}
    finales = {r["respuesta"]["id"]: r["comparacion"] for r in resultados}
    cambios = comparar_corridas(primeros, finales)
    precision_primer_intento = resumir([{**r, "comparacion": primeros[r["respuesta"]["id"]]} for r in resultados])
    return {
        "estados": {e: [x["id"] for x in extraidos if x["estado"] == e] for e in ESTADOS},
        "activaron_validacion": [x["id"] for x in extraidos if x["fallas_iniciales"]],
        "fallas_iniciales": {x["id"]: x["fallas_iniciales"] for x in extraidos if x["fallas_iniciales"]},
        "fallas_finales": {x["id"]: x["fallas_finales"] for x in extraidos if x["estado"] == REVISION},
        "precision_primer_intento": precision_primer_intento["precision_total"],
        "reintento_arreglo": cambios["cambios_por_campo"]["a_acierto"],
        "reintento_empeoro": cambios["cambios_por_campo"]["a_error"],
        "costo_reintentos_usd": round(sum(costo_de(x, solo_reintento=True) for x in extraidos), 5),
        "tokens_entrada_reintento": sum(x["tokens_entrada_reintento"] for x in extraidos),
    }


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


def imprimir_validacion(v: dict, resumen: dict) -> None:
    print("\nValidación (4.7):")
    for estado, ids in v["estados"].items():
        print(f"  {estado:<24} {len(ids):>2}  {', '.join(ids) if estado != VALIDO else ''}")
    print(f"  activaron la validación: {', '.join(v['activaron_validacion']) or 'ninguno'}")
    print(f"  precisión: primer intento {v['precision_primer_intento'] * 100:.1f} % → final "
          f"{resumen['precision_total'] * 100:.1f} %")
    print(f"  el reintento arregló: {', '.join(v['reintento_arreglo']) or 'nada'}")
    print(f"  el reintento empeoró: {', '.join(v['reintento_empeoro']) or 'nada'}")
    for id_, fallas in v["fallas_finales"].items():
        for f in fallas:
            print(f"  revisión {id_}: {f}")
    print(f"  costo de los reintentos: {v['costo_reintentos_usd']:.4f} USD ({v['tokens_entrada_reintento']} tokens de "
          f"entrada)")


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


_GUARDADOS_DE_VALIDACION = ("primer_intento", "estado", "fallas_iniciales", "fallas_finales", "llamadas")


def guardar(documentos: list[dict], resumen: dict, costo: float, extra: dict | None = None, *,
            prefijo: str = "") -> Path:
    carpeta = CARPETA_RESULTADOS / (prefijo + datetime.now().strftime("%Y%m%d-%H%M%S"))
    carpeta.mkdir(parents=True, exist_ok=True)
    extracciones = {d["respuesta"]["id"]: {"extraccion": d["extraccion"], "fallo": d["fallo"],
                                           **{k: d[k] for k in _GUARDADOS_DE_VALIDACION if k in d}}
                    for d in documentos}
    (carpeta / "extracciones.json").write_text(json.dumps(extracciones, indent=2, ensure_ascii=False), encoding="utf-8")
    (carpeta / "resumen.json").write_text(
        json.dumps(resumen | {"costo_usd": round(costo, 5), "modelo": config.ANTHROPIC_MODEL} | (extra or {}), indent=2,
                   ensure_ascii=False), encoding="utf-8")
    (carpeta / "errores.md").write_text(_errores_md(documentos), encoding="utf-8")
    return carpeta


def confirmar_costo(documentos: list[tuple[dict, str]], *, con_ejemplos: bool = True) -> bool:
    minimo, maximo = estimar_costo(documentos, con_ejemplos=con_ejemplos)
    print(f"Modelo: {config.ANTHROPIC_MODEL} | documentos: {len(documentos)} | variante: {_variante(con_ejemplos)}")
    print(f"Costo estimado: entre {minimo:.3f} y {maximo:.3f} USD")
    try:
        return input("Llama a la API de Claude y cuesta. ¿Continuar? (s/n) ").strip().lower() == "s"
    except EOFError:
        return False


def _variante(con_ejemplos: bool) -> str:
    return "fechas+ejemplos" if con_ejemplos else "fechas"


def comparaciones_de_corrida(carpeta: Path) -> dict[str, list[dict]]:
    """{id: comparación} de una corrida guardada, recalculada con las respuestas correctas actuales."""
    extracciones = json.loads((carpeta / "extracciones.json").read_text(encoding="utf-8"))
    indice = {e["id"]: e for e in leer_indice()}
    return {id_: comparar_documento(leer_respuesta(indice[id_]), x["extraccion"]) for id_, x in extracciones.items()}


def imprimir_comparacion(comparacion: dict, carpeta: Path) -> None:
    print(f"\nContra {carpeta.name}:")
    print(f"  arreglados:      {', '.join(comparacion['arreglados']) or 'ninguno'}")
    print(f"  rotos:           {', '.join(comparacion['rotos']) or 'ninguno'}")
    for id_, campos in comparacion["siguen_fallando"].items():
        print(f"  sigue fallando:  {id_} antes {campos['antes']} ahora {campos['ahora']}")


def armar_resultados(documentos: list[tuple[dict, str]], extraidos: list[dict]) -> list[dict]:
    """Cada extracción junto a su respuesta correcta, comparada. extraidos va en el mismo orden que documentos."""
    resultados = []
    for (entrada, _), extraido in zip(documentos, extraidos, strict=True):
        respuesta = leer_respuesta(entrada)
        resultados.append({
            "respuesta": respuesta,
            "extraccion": extraido["extraccion"],
            "fallo": extraido["fallo"],
            "comparacion": comparar_documento(respuesta, extraido["extraccion"]),
            "casos": casos_dificiles(respuesta, extraido["extraccion"]),
            **{k: extraido[k] for k in _GUARDADOS_DE_VALIDACION},
        })
    return resultados


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extracción de los documentos de prueba (usa la API: cuesta).")
    parser.add_argument("--ids", help="Solo estos documentos, separados por comas (ej. F-001,D-003)")
    parser.add_argument("--paralelo", type=int, default=PARALELO, help="Llamadas a la vez (por defecto 4)")
    parser.add_argument("--sin-ejemplos", action="store_true", help="Sin ejemplos few-shot (paso (a) de la 4.6)")
    parser.add_argument("--comparar-con", type=Path, help="Carpeta de una corrida anterior en registros/extraccion/")
    args = parser.parse_args(argv)
    con_ejemplos = not args.sin_ejemplos
    if args.comparar_con and not (args.comparar_con / "extracciones.json").is_file():
        print(f"No hay extracciones.json en {args.comparar_con}")
        return 2

    indice = leer_indice()
    if args.ids:
        pedidos = {i.strip() for i in args.ids.split(",") if i.strip()}
        desconocidos = pedidos - {e["id"] for e in indice}
        if desconocidos:
            print(f"No existen: {', '.join(sorted(desconocidos))}")
            return 2
        indice = [e for e in indice if e["id"] in pedidos]
    documentos = [(e, leer_documento(e)) for e in indice]
    if not confirmar_costo(documentos, con_ejemplos=con_ejemplos):
        print("Cancelado: no se llamó a la API.")
        return 1

    import anthropic

    cliente = anthropic.Anthropic(api_key=config.requerir_api_key())
    with ThreadPoolExecutor(max_workers=max(1, args.paralelo)) as grupo:
        extraidos = list(grupo.map(
            lambda par: extraer_documento(cliente, *par, hoy=FECHA_RECEPCION, con_ejemplos=con_ejemplos), documentos))

    resultados = armar_resultados(documentos, extraidos)
    costo = sum(costo_de(x) for x in extraidos)
    resumen = resumir(resultados)
    validacion = resumir_validacion(resultados, extraidos)
    llamadas = [x for x in extraidos if x["tokens_entrada"]]
    extra = {
        "variante": _variante(con_ejemplos),
        "tokens_entrada_por_llamada": round(sum(x["tokens_entrada"] for x in llamadas) / len(llamadas)) if llamadas else 0,
        "tokens_salida_por_llamada": round(sum(x["tokens_salida"] for x in llamadas) / len(llamadas)) if llamadas else 0,
        "validacion": validacion,
    }
    comparacion = None
    if args.comparar_con:
        actual = {d["respuesta"]["id"]: d["comparacion"] for d in resultados}
        comparacion = comparar_corridas(comparaciones_de_corrida(args.comparar_con), actual)
        extra["comparacion_con"] = {"corrida": args.comparar_con.name, **comparacion}
    carpeta = guardar(resultados, resumen, costo, extra)
    print(f"\nVariante: {extra['variante']} | tokens por llamada: {extra['tokens_entrada_por_llamada']} de entrada, "
          f"{extra['tokens_salida_por_llamada']} de salida")
    imprimir_resumen(resumen, costo, carpeta)
    imprimir_validacion(validacion, resumen)
    if comparacion:
        imprimir_comparacion(comparacion, args.comparar_con)
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
