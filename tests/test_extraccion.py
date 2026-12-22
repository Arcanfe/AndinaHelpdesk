"""Extracción de la 4.5 (bitácora #62), sin API: comparador, casos difíciles, schemas y petición."""

import json
from pathlib import Path

import pytest

import config
from extraccion import comparar as cmp
from extraccion import ejemplos, extraer, schemas
from extraccion.generar_documentos import CATEGORIAS_FACTURA, DESTINO, MOTIVOS_DEVOLUCION, SEMILLA

RESPUESTAS = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(DESTINO.glob("*-*.json"))]


def _respuesta(id_: str) -> dict:
    return next(r for r in RESPUESTAS if r["id"] == id_)


def _copia(id_: str) -> dict:
    return json.loads(json.dumps(_respuesta(id_)["esperado"]))


def _por_campo(resultados: list[dict]) -> dict[str, str]:
    return {r["campo"]: r["resultado"] for r in resultados if not r["campo"].count(".")}


# --- Comparador -----------------------------------------------------------------------------------------------------


def test_textos_sin_mayusculas_tildes_ni_espacios():
    assert cmp.comparar_campo("Papelería La Inventada", "PAPELERIA  la   inventada ") == cmp.ACIERTO
    assert cmp.comparar_campo("Papelería La Inventada", "Papelería La Inventada S.A.S.") == cmp.ERROR


def test_numeros_y_fechas_exactos():
    assert cmp.comparar_campo(1250000, 1250000) == cmp.ACIERTO
    assert cmp.comparar_campo(1250000, 1250001) == cmp.ERROR
    assert cmp.comparar_campo(1250000, "1250000") == cmp.ERROR  # Un texto no es un número
    assert cmp.comparar_campo(1, True) == cmp.ERROR
    assert cmp.comparar_campo("2026-12-05", "2026-12-05", exacto=True) == cmp.ACIERTO
    assert cmp.comparar_campo("2026-12-05", "2026-12-5", exacto=True) == cmp.ERROR


def test_null_correcto_inventado_y_omitido():
    assert cmp.comparar_campo(None, None) == cmp.ACIERTO
    assert cmp.comparar_campo(None, "000.111.222-3") == cmp.INVENTADO
    assert cmp.comparar_campo("000.111.222-3", None) == cmp.OMITIDO


def test_una_extraccion_perfecta_acierta_todo():
    for r in RESPUESTAS:
        resultados = cmp.comparar_documento(r, json.loads(json.dumps(r["esperado"])))
        assert all(c["resultado"] == cmp.ACIERTO for c in resultados), r["id"]


def test_las_fechas_no_se_normalizan_pero_los_textos_si():
    r = _respuesta("F-002")
    x = _copia("F-002") | {"proveedor": r["esperado"]["proveedor"].upper(), "fecha_emision": "05/12/2026"}
    por_campo = _por_campo(cmp.comparar_documento(r, x))
    assert por_campo["proveedor"] == cmp.ACIERTO
    assert por_campo["fecha_emision"] == cmp.ERROR


def test_las_lineas_se_comparan_una_por_una():
    r = next(r for r in RESPUESTAS if r["tipo"] == "factura" and len(r["esperado"]["lineas"]) >= 2)
    x = json.loads(json.dumps(r["esperado"]))
    x["lineas"][1]["cantidad"] += 1
    resultados = cmp.comparar_documento(r, x)
    cantidades = [c["resultado"] for c in resultados if c["campo"] == "lineas.cantidad"]
    assert cantidades.count(cmp.ERROR) == 1 and cantidades[0] == cmp.ACIERTO
    assert _por_campo(resultados)["lineas"] == cmp.ERROR  # El agregado falla
    assert all(c["resultado"] == cmp.ACIERTO for c in resultados if c["campo"] == "lineas.descripcion")


def test_una_linea_de_mas_o_de_menos_es_error():
    r = next(r for r in RESPUESTAS if r["tipo"] == "factura" and len(r["esperado"]["lineas"]) >= 2)
    de_mas = json.loads(json.dumps(r["esperado"]))
    de_mas["lineas"].append(dict(de_mas["lineas"][0]))
    resultados = cmp.comparar_documento(r, de_mas)
    assert [c["resultado"] for c in resultados if c["campo"] == "lineas.sobrante"] == [cmp.ERROR]

    de_menos = json.loads(json.dumps(r["esperado"]))
    de_menos["lineas"].pop()
    resultados = cmp.comparar_documento(r, de_menos)
    faltan = [c for c in resultados if c["campo"].startswith("lineas.") and c["resultado"] != cmp.ACIERTO]
    assert len(faltan) == len(r["esperado"]["lineas"][0])  # Cada campo de la línea que falta


def test_sin_extraccion_todo_es_error():
    r = _respuesta("D-002")
    assert {c["resultado"] for c in cmp.comparar_documento(r, None)} == {cmp.ERROR}


# --- Casos difíciles ------------------------------------------------------------------------------------------------


def _con_caso(caso: str, tipo: str | None = None) -> dict:
    return next(r for r in RESPUESTAS if r["caso_dificil"] == caso and (tipo is None or r["tipo"] == tipo))


def test_campo_faltante_dejado_en_null_o_inventado():
    r = _con_caso("campo_faltante")
    bien = json.loads(json.dumps(r["esperado"]))
    assert cmp.casos_dificiles(r, bien)["ok"] is True
    campo = r["campos_faltantes"][0]
    mal = bien | {campo: "algo inventado"}
    informe = cmp.casos_dificiles(r, mal)
    assert informe["ok"] is False and informe["inventados"] == {campo: "algo inventado"}
    assert _por_campo(cmp.comparar_documento(r, mal))[campo] == cmp.INVENTADO


def test_total_impreso_contra_total_corregido():
    r = _con_caso("total_no_coincide")
    impreso = json.loads(json.dumps(r["esperado"]))
    informe = cmp.casos_dificiles(r, impreso)
    assert informe["ok"] is True and informe["corrigio"] is False
    suma = sum(l["subtotal"] for l in r["esperado"]["lineas"]) + r["esperado"]["iva"]
    informe = cmp.casos_dificiles(r, impreso | {"total": suma})
    assert informe["ok"] is False and informe["corrigio"] is True


@pytest.mark.parametrize("tipo", ["factura", "devolucion"])
def test_otro_con_detalle_bien_y_mal(tipo):
    r = _con_caso("otro", tipo)
    campo = "categoria" if tipo == "factura" else "motivo"
    bien = json.loads(json.dumps(r["esperado"]))
    bien[f"{campo}_detalle"] = bien[f"{campo}_detalle"].upper()  # Normalizado: sigue igual
    informe = cmp.casos_dificiles(r, bien)
    assert informe["ok"] is True and informe["detalle_ok"] is True
    parafraseado = bien | {f"{campo}_detalle": "otra cosa"}
    assert cmp.casos_dificiles(r, parafraseado)["detalle_ok"] is False
    sin_otro = bien | {campo: CATEGORIAS_FACTURA[0] if tipo == "factura" else MOTIVOS_DEVOLUCION[0]}
    assert cmp.casos_dificiles(r, sin_otro)["ok"] is False


def test_un_documento_sin_caso_dificil_no_tiene_informe():
    r = next(r for r in RESPUESTAS if r["caso_dificil"] is None)
    assert cmp.casos_dificiles(r, r["esperado"]) is None


# --- Resumen --------------------------------------------------------------------------------------------------------


def test_resumen_por_campo_tipo_y_formato():
    f, d = _respuesta("F-002"), _respuesta("D-002")
    mal = _copia("F-002") | {"total": 1}
    documentos = [
        {"respuesta": f, "comparacion": cmp.comparar_documento(f, mal), "casos": None, "fallo": None},
        {"respuesta": d, "comparacion": cmp.comparar_documento(d, _copia("D-002")), "casos": None, "fallo": None},
    ]
    resumen = cmp.resumir(documentos)
    assert resumen["por_campo"]["factura.total"] == {"aciertos": 0, "total": 1, "precision": 0.0}
    assert resumen["por_tipo"]["devolucion"]["precision"] == 1.0
    assert resumen["por_tipo"]["factura"]["aciertos"] == resumen["por_tipo"]["factura"]["total"] - 1
    assert resumen["por_formato"][f["formato"]]["total"] > 0
    assert resumen["clases_de_error"] == {"error": 1}
    assert resumen["documentos_perfectos"] == 1
    # Los agregados (lineas, productos) no cuentan en el total: 1 error en 1 campo, no 2
    atomicos = sum(1 for d in documentos for c in d["comparacion"] if not c["agregado"])
    assert resumen["campos_evaluados"] == atomicos


# --- Schemas --------------------------------------------------------------------------------------------------------


def _admite_null(propiedad: dict) -> bool:
    return any(o.get("type") == "null" for o in propiedad.get("anyOf", []))


def _tipos(propiedad: dict) -> set[str]:
    return {o["type"] for o in propiedad.get("anyOf", [propiedad])}


def _objetos(schema: dict):
    yield schema
    for p in schema["properties"].values():
        if p.get("type") == "array":
            yield from _objetos(p["items"])


@pytest.mark.parametrize("tipo", ["factura", "devolucion"])
def test_los_schemas_son_estrictos(tipo):
    herramienta = schemas.HERRAMIENTAS_POR_TIPO[tipo]
    assert herramienta["strict"] is True
    for objeto in _objetos(herramienta["input_schema"]):
        assert objeto["additionalProperties"] is False
        assert objeto["required"] == list(objeto["properties"])  # Todos obligatorios: null explícito


@pytest.mark.parametrize("respuesta", RESPUESTAS, ids=lambda r: r["id"])
def test_el_schema_cubre_la_respuesta_correcta(respuesta):
    schema = schemas.HERRAMIENTAS_POR_TIPO[respuesta["tipo"]]["input_schema"]
    esperado = respuesta["esperado"]
    assert set(schema["properties"]) == set(esperado)
    for campo, valor in esperado.items():
        propiedad = schema["properties"][campo]
        if campo in cmp.LISTAS:
            items = propiedad["items"]
            for fila in valor:
                assert set(items["properties"]) == set(fila)
                for sub, v in fila.items():
                    assert _valor_cumple(items["properties"][sub], v), f"{campo}.{sub}"
        else:
            assert _valor_cumple(propiedad, valor), campo
    for campo in respuesta["campos_faltantes"]:
        assert _admite_null(schema["properties"][campo])


def _valor_cumple(propiedad: dict, valor) -> bool:
    if valor is None:
        return _admite_null(propiedad)
    tipos = _tipos(propiedad)
    if isinstance(valor, bool):
        return False
    if isinstance(valor, int):
        return "integer" in tipos
    if isinstance(valor, str):
        return "string" in tipos and (valor in propiedad["enum"] if "enum" in propiedad else True)
    return False


@pytest.mark.parametrize("tipo", ["factura", "devolucion"])
def test_solo_admiten_null_los_campos_que_pueden_faltar(tipo):
    propiedades = schemas.HERRAMIENTAS_POR_TIPO[tipo]["input_schema"]["properties"]
    assert {c for c, p in propiedades.items() if _admite_null(p)} == set(schemas.NULOS_POR_TIPO[tipo])


def test_los_enums_son_los_del_generador():
    factura = schemas.HERRAMIENTA_FACTURA["input_schema"]["properties"]["categoria"]["enum"]
    devolucion = schemas.HERRAMIENTA_DEVOLUCION["input_schema"]["properties"]["motivo"]["enum"]
    assert factura == list(CATEGORIAS_FACTURA) and "otro" in factura
    assert devolucion == list(MOTIVOS_DEVOLUCION) and "otro" in devolucion


# --- Petición y costo -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("id_", ["F-001", "D-001"])
def test_la_peticion_fuerza_la_herramienta_del_tipo(id_):
    entrada = next(e for e in extraer.leer_indice() if e["id"] == id_)
    texto = extraer.leer_documento(entrada)
    p = extraer.parametros_peticion(entrada, texto)
    herramienta = schemas.HERRAMIENTAS_POR_TIPO[entrada["tipo"]]
    assert p["model"] == config.ANTHROPIC_MODEL
    assert p["tools"] == [herramienta] and p["tools"][0]["strict"] is True
    assert p["tool_choice"] == {"type": "tool", "name": herramienta["name"]}
    assert f"<documento>\n{texto}\n</documento>" in p["messages"][-1]["content"]  # El real, después de los ejemplos
    assert p["system"] == extraer.INSTRUCCIONES


def test_las_instrucciones_dicen_lo_que_pide_la_etapa():
    texto = extraer.INSTRUCCIONES.lower()
    assert "no corrijas montos ni totales" in texto
    assert "null" in texto and "no lo inventes" in texto and "no lo calcules" in texto
    assert "errores evidentes de escaneo" in texto


def test_el_costo_estimado_crece_con_los_documentos():
    indice = extraer.leer_indice()
    docs = [(e, extraer.leer_documento(e)) for e in indice]
    uno = extraer.estimar_costo(docs[:1])
    todos = extraer.estimar_costo(docs)
    assert 0 < uno[0] < uno[1] < todos[0] < todos[1]
    assert todos[1] < 0.10  # Los 50 con Haiku: centavos


def test_sin_confirmacion_no_llama_a_la_api(monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda *_: "n")
    monkeypatch.setattr(config, "requerir_api_key", lambda: pytest.fail("no debía pedir la llave"))
    assert extraer.main(["--ids", "F-001"]) == 1
    assert "Costo estimado" in capsys.readouterr().out


def test_schemas_y_comparar_no_usan_la_api():
    for modulo in (schemas, cmp):
        assert "anthropic" not in Path(modulo.__file__).read_text(encoding="utf-8")


# --- 4.6: criterio de fechas y ejemplos few-shot (#63) --------------------------------------------------------------

TODOS_LOS_EJEMPLOS = [e for tipo in ("factura", "devolucion") for e in ejemplos.ejemplos_del_tipo(tipo)]
TEXTOS_DE_PRUEBA = {p.stem: p.read_text(encoding="utf-8") for p in DESTINO.glob("*-*.txt")}


def test_las_instrucciones_fijan_dia_mes_anio():
    texto = extraer.INSTRUCCIONES
    assert "día/mes/año" in texto and "07/11/2026 es el\n  7 de noviembre" in texto


def test_ningun_ejemplo_es_un_documento_de_prueba():
    assert ejemplos.SEMILLA_EJEMPLOS != SEMILLA
    numeros_de_prueba = {r["esperado"].get("numero_factura") for r in RESPUESTAS} - {None}
    for ejemplo in TODOS_LOS_EJEMPLOS:
        normalizado = cmp.normalizar_texto(ejemplo["texto"])
        for id_, texto in TEXTOS_DE_PRUEBA.items():
            assert ejemplo["texto"] != texto and normalizado != cmp.normalizar_texto(texto), id_
        assert all(ejemplo["respuesta"]["esperado"] != r["esperado"] for r in RESPUESTAS)
        assert ejemplo["respuesta"]["esperado"].get("numero_factura") not in numeros_de_prueba


def test_los_ejemplos_cubren_lo_pedido():
    (factura,) = ejemplos.ejemplos_del_tipo("factura")
    (devolucion,) = ejemplos.ejemplos_del_tipo("devolucion")
    assert factura["entrada"]["formato"] == devolucion["entrada"]["formato"] == "ocr"
    assert ejemplos.proveedor_con_ruido(factura)  # El texto trae el nombre con ruido; la respuesta, corregido
    assert factura["respuesta"]["esperado"]["proveedor"] != ejemplos.PROVEEDOR_EXCLUIDO  # Decisión del usuario
    assert ejemplos.monto_con_o(factura["texto"])
    assert ejemplos.monto_con_o(ejemplos._linea(devolucion["texto"], "Monto"))
    assert len(TODOS_LOS_EJEMPLOS) <= 3


def test_los_ejemplos_son_deterministas():
    ejemplos.elegir_ejemplos.cache_clear()
    otra_vez = [e for tipo in ("factura", "devolucion") for e in ejemplos.ejemplos_del_tipo(tipo)]
    assert otra_vez == TODOS_LOS_EJEMPLOS


@pytest.mark.parametrize("ejemplo", TODOS_LOS_EJEMPLOS, ids=lambda e: e["entrada"]["tipo"])
def test_la_llamada_del_ejemplo_cumple_el_schema(ejemplo):
    test_el_schema_cubre_la_respuesta_correcta(ejemplo["respuesta"])


@pytest.mark.parametrize("tipo", ["factura", "devolucion"])
def test_los_ejemplos_van_como_turnos_resueltos_de_su_tipo(tipo):
    entrada = next(e for e in extraer.leer_indice() if e["tipo"] == tipo)
    p = extraer.parametros_peticion(entrada, extraer.leer_documento(entrada))
    nombre = schemas.HERRAMIENTAS_POR_TIPO[tipo]["name"]
    propios = ejemplos.ejemplos_del_tipo(tipo)
    assert len(p["messages"]) == 3 * len(propios) + 1
    for n, ejemplo in enumerate(propios):
        usuario, asistente, resultado = p["messages"][3 * n: 3 * n + 3]
        assert usuario["role"] == "user" and ejemplo["texto"] in usuario["content"]
        (llamada,) = asistente["content"]
        assert asistente["role"] == "assistant" and llamada["type"] == "tool_use" and llamada["name"] == nombre
        assert llamada["input"] == ejemplo["respuesta"]["esperado"]
        (devuelto,) = resultado["content"]
        assert resultado["role"] == "user" and devuelto["tool_use_id"] == llamada["id"]
    assert p["messages"][-1]["role"] == "user"
    assert p["tool_choice"] == {"type": "tool", "name": nombre}


def test_sin_ejemplos_hay_un_solo_mensaje_y_cuesta_menos():
    indice = extraer.leer_indice()
    docs = [(e, extraer.leer_documento(e)) for e in indice]
    p = extraer.parametros_peticion(*docs[0], con_ejemplos=False)
    assert len(p["messages"]) == 1
    sin, con = extraer.estimar_costo(docs, con_ejemplos=False), extraer.estimar_costo(docs)
    assert sin[0] < con[0] and sin[1] < con[1]  # Los ejemplos se pagan como entrada en cada llamada


def _comparacion(errores: list[str]) -> list[dict]:
    campos = ["proveedor", "total", "fecha_emision"]
    return [{"campo": c, "resultado": cmp.ERROR if c in errores else cmp.ACIERTO, "agregado": False} for c in campos]


def test_comparar_corridas_por_documento():
    anterior = {"F-1": _comparacion(["proveedor"]), "F-2": _comparacion([]), "F-3": _comparacion(["total"]),
                "F-4": _comparacion([]), "F-5": _comparacion(["total"])}
    actual = {"F-1": _comparacion([]), "F-2": _comparacion(["fecha_emision"]), "F-3": _comparacion(["total"]),
              "F-4": _comparacion([]), "F-5": _comparacion(["proveedor"])}
    r = cmp.comparar_corridas(anterior, actual)
    assert r["arreglados"] == ["F-1"]
    assert r["rotos"] == ["F-2"]
    assert r["siguen_fallando"] == {"F-3": {"antes": ["total"], "ahora": ["total"]},
                                    "F-5": {"antes": ["total"], "ahora": ["proveedor"]}}
    assert r["cambios_por_campo"] == {"a_acierto": ["F-1.proveedor", "F-5.total"],
                                      "a_error": ["F-2.fecha_emision", "F-5.proveedor"]}
