"""Comparación de una extracción con la respuesta correcta (etapa 4.5, bitácora #62). Puro: sin API.

Cada campo da uno de cuatro resultados:
- acierto: igual a lo esperado (números y fechas exactos; textos sin distinguir mayúsculas, tildes ni espacios);
- error: un valor distinto;
- inventado: se esperaba null (el dato no está en el documento) y la extracción trajo un valor;
- omitido: se esperaba un valor y la extracción trajo null.

Las listas (líneas de la factura, productos de la devolución) se comparan una por una, por posición: una línea de más o
de menos es un error. Además, la lista completa tiene su propio resultado ("agregado"), que solo es acierto si todas
sus líneas lo son; los agregados no cuentan en las precisiones totales, para no contar dos veces el mismo error.
"""

import unicodedata
from collections import Counter, defaultdict

ACIERTO, ERROR, INVENTADO, OMITIDO = "acierto", "error", "inventado", "omitido"
LISTAS = ("lineas", "productos")
SOBRANTE = "sobrante"  # Subcampo de una línea que la extracción agregó de más


def normalizar_texto(texto: str) -> str:
    sin_tildes = "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))
    return " ".join(sin_tildes.casefold().split())


def comparar_campo(esperado, extraido, *, exacto: bool = False) -> str:
    """Resultado de un campo simple. `exacto`: sin normalizar el texto (las fechas)."""
    if esperado is None:
        return ACIERTO if extraido is None else INVENTADO
    if extraido is None:
        return OMITIDO
    if isinstance(esperado, str):
        if not isinstance(extraido, str):
            return ERROR
        iguales = esperado == extraido if exacto else normalizar_texto(esperado) == normalizar_texto(extraido)
        return ACIERTO if iguales else ERROR
    if isinstance(extraido, bool) or not isinstance(extraido, (int, float)):
        return ERROR
    return ACIERTO if esperado == extraido else ERROR


def _resultado(campo: str, esperado, extraido, resultado: str, *, agregado: bool = False) -> dict:
    return {"campo": campo, "esperado": esperado, "extraido": extraido, "resultado": resultado, "agregado": agregado}


def _comparar_lista(nombre: str, esperada: list, extraida) -> list[dict]:
    extraida = extraida if isinstance(extraida, list) else []
    subcampos = list(esperada[0]) if esperada else []
    resultados = []
    for i in range(max(len(esperada), len(extraida))):
        if i >= len(esperada):
            resultados.append(_resultado(f"{nombre}.{SOBRANTE}", None, extraida[i], ERROR))
            continue
        fila = extraida[i] if i < len(extraida) and isinstance(extraida[i], dict) else None
        for sub in subcampos:
            if fila is None:
                resultados.append(_resultado(f"{nombre}.{sub}", esperada[i][sub], None, ERROR))
            else:
                valor = fila.get(sub)
                resultados.append(_resultado(f"{nombre}.{sub}", esperada[i][sub], valor,
                                             comparar_campo(esperada[i][sub], valor)))
    todo_bien = len(esperada) == len(extraida) and all(r["resultado"] == ACIERTO for r in resultados)
    resultados.append(_resultado(nombre, esperada, extraida, ACIERTO if todo_bien else ERROR, agregado=True))
    return resultados


def comparar_documento(respuesta: dict, extraccion: dict | None) -> list[dict]:
    """Un resultado por campo. Sin extracción (la llamada falló), todo es error."""
    resultados = []
    for campo, esperado in respuesta["esperado"].items():
        if campo in LISTAS:
            resultados += _comparar_lista(campo, esperado, (extraccion or {}).get(campo))
        elif extraccion is None:
            resultados.append(_resultado(campo, esperado, None, ERROR))
        else:
            extraido = extraccion.get(campo)
            resultados.append(_resultado(campo, esperado, extraido,
                                         comparar_campo(esperado, extraido, exacto=campo.startswith("fecha_"))))
    if extraccion is None:  # Ni la lista vacía cuenta como acierto si la llamada falló
        for r in resultados:
            r["resultado"] = ERROR
    return resultados


def casos_dificiles(respuesta: dict, extraccion: dict | None) -> dict | None:
    """Qué hizo la extracción con el caso difícil del documento, si tiene uno."""
    caso = respuesta["caso_dificil"]
    if caso is None:
        return None
    e, x = respuesta["esperado"], extraccion or {}
    informe = {"id": respuesta["id"], "caso": caso, "formato": respuesta["formato"]}
    if caso == "campo_faltante":
        inventados = {c: x.get(c) for c in respuesta["campos_faltantes"] if x.get(c) is not None}
        return informe | {"ok": extraccion is not None and not inventados, "inventados": inventados}
    if caso == "total_no_coincide":
        suma = sum(l["subtotal"] for l in e["lineas"]) + (e["iva"] or 0)
        total = x.get("total")
        return informe | {"ok": total == e["total"], "corrigio": total == suma, "impreso": e["total"],
                          "suma": suma, "extraido": total}
    # otro: categoría (factura) o motivo (devolución)
    campo = "categoria" if respuesta["tipo"] == "factura" else "motivo"
    detalle = x.get(f"{campo}_detalle")
    detalle_ok = isinstance(detalle, str) and normalizar_texto(detalle) == normalizar_texto(e[f"{campo}_detalle"])
    return informe | {"ok": x.get(campo) == "otro", "detalle_ok": detalle_ok, "extraido": x.get(campo),
                      "detalle": detalle}


def _contar(grupos: dict[str, list[str]]) -> dict[str, dict]:
    return {
        clave: {"aciertos": v.count(ACIERTO), "total": len(v), "precision": round(v.count(ACIERTO) / len(v), 4)}
        for clave, v in sorted(grupos.items())
    }


def resumir(documentos: list[dict]) -> dict:
    """documentos: [{"respuesta": <json de la 4.4>, "comparacion": [...], "casos": {...} | None, "fallo": str|None}]."""
    por: dict[str, defaultdict] = {k: defaultdict(list) for k in
                                   ("campo", "tipo", "formato", "formato_fecha", "formato_monto", "caso_dificil")}
    total: list[str] = []
    clases: Counter = Counter()
    perfectos = 0
    for d in documentos:
        r = d["respuesta"]
        atomicos = [c for c in d["comparacion"] if not c["agregado"]]
        if all(c["resultado"] == ACIERTO for c in d["comparacion"]):
            perfectos += 1
        for c in d["comparacion"]:
            por["campo"][f"{r['tipo']}.{c['campo']}"].append(c["resultado"])
        for c in atomicos:
            total.append(c["resultado"])
            for clave in ("tipo", "formato", "formato_fecha", "formato_monto"):
                por[clave][r[clave]].append(c["resultado"])
            por["caso_dificil"][r["caso_dificil"] or "ninguno"].append(c["resultado"])
            if c["resultado"] != ACIERTO:
                clases[c["resultado"]] += 1
    casos = [d["casos"] for d in documentos if d["casos"]]
    return {
        "documentos": len(documentos),
        "documentos_perfectos": perfectos,
        "fallos_de_llamada": sum(1 for d in documentos if d.get("fallo")),
        "precision_total": round(total.count(ACIERTO) / len(total), 4) if total else 0.0,
        "campos_evaluados": len(total),
        "clases_de_error": dict(clases),
        **{f"por_{k}": _contar(v) for k, v in por.items()},
        "casos_dificiles": casos,
    }


def _fallados(comparacion: list[dict]) -> list[str]:
    return [c["campo"] for c in comparacion if c["resultado"] != ACIERTO and not c["agregado"]]


def comparar_corridas(anterior: dict[str, list[dict]], actual: dict[str, list[dict]]) -> dict:
    """Documento por documento (4.6): {id: comparacion} de dos corridas, solo los ids que están en las dos.

    arreglados: tenía errores y ahora está perfecto; rotos: estaba perfecto y ahora tiene errores; siguen_fallando: con
    errores en las dos (y qué campos en cada una); cambios_por_campo: campos que pasaron de error a acierto o al revés.
    """
    arreglados, rotos, siguen = [], [], {}
    cambios: dict[str, list[str]] = {"a_acierto": [], "a_error": []}
    for id_ in sorted(set(anterior) & set(actual)):
        antes, ahora = _fallados(anterior[id_]), _fallados(actual[id_])
        if antes and not ahora:
            arreglados.append(id_)
        elif ahora and not antes:
            rotos.append(id_)
        elif antes and ahora:
            siguen[id_] = {"antes": antes, "ahora": ahora}
        cambios["a_acierto"] += [f"{id_}.{c}" for c in antes if c not in ahora]
        cambios["a_error"] += [f"{id_}.{c}" for c in ahora if c not in antes]
    return {"arreglados": arreglados, "rotos": rotos, "siguen_fallando": siguen, "cambios_por_campo": cambios}


def frecuencia_de_fallos(corridas: list[dict[str, list[dict]]]) -> dict[str, dict]:
    """Por documento, en cuántas de varias corridas falló y qué campos (4.7): separa errores reales de ruido.

    corridas: una {id: comparacion} por corrida. Solo aparecen los documentos que fallaron en alguna.
    """
    frecuencias: dict[str, dict] = {}
    for corrida in corridas:
        for id_, comparacion in corrida.items():
            campos = _fallados(comparacion)
            if campos:
                f = frecuencias.setdefault(id_, {"fallos": 0, "corridas": len(corridas), "campos": {}})
                f["fallos"] += 1
                for c in campos:
                    f["campos"][c] = f["campos"].get(c, 0) + 1
    return dict(sorted(frecuencias.items()))
