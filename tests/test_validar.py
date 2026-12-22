"""Validación de significado y reintento de la extracción (etapa 4.7, bitácora #65). Sin API.

Las comprobaciones (pasa y falla, con los números en el mensaje), las 50 respuestas correctas, el ciclo de reintento con
un cliente falso (máximo 1, estado final, una llamada que falla no se reintenta) y la frecuencia de fallos.
"""

import ast
import copy
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import anthropic
import pytest

from extraccion import comparar as cmp
from extraccion import extraer, frecuencias, validar as val
from extraccion.schemas import HERRAMIENTAS_POR_TIPO

HOY = date(2026, 12, 20)
INDICE = extraer.leer_indice()
RESPUESTAS = {e["id"]: extraer.leer_respuesta(e) for e in INDICE}


def _factura(**cambios) -> dict:
    f = {
        "proveedor": "Proveedor Ejemplo S.A.S.",
        "nit_proveedor": "000.123.456-7",
        "numero_factura": "PE-1",
        "fecha_emision": "2026-11-10",
        "fecha_vencimiento": "2026-12-10",
        "lineas": [
            {"descripcion": "Silla", "cantidad": 3, "precio_unitario": 90000, "subtotal": 270000},
            {"descripcion": "Mesa", "cantidad": 1, "precio_unitario": 130000, "subtotal": 130000},
        ],
        "subtotal": 400000,
        "iva": 76000,
        "total": 476000,
        "categoria": "muebles_oficina",
        "categoria_detalle": None,
    }
    return f | cambios


def _devolucion(**cambios) -> dict:
    d = {
        "cliente_nombre": "Ana Gómez", "email": "ana@example.com", "numero_pedido": "PED-0001",
        "fecha_solicitud": "2026-12-15", "productos": [{"producto": "Mouse", "cantidad": 1}],
        "motivo": "defectuoso", "motivo_detalle": None, "monto_solicitado": 50000,
    }
    return d | cambios


# --- Comprobaciones: pasa y falla, con los números --------------------------------------------------------------------


def test_una_factura_coherente_no_tiene_fallas():
    assert val.validar("factura", _factura(), hoy=HOY) == []


def test_cantidad_por_precio_distinto_del_subtotal_de_la_linea():
    f = _factura()
    f["lineas"][0]["subtotal"] = 2700000
    f["subtotal"] = 2830000
    f["total"] = 2830000 + 76000
    (falla,) = val.validar("factura", f, hoy=HOY)
    assert falla == "Línea 1 (Silla): 3 × 90.000 = 270.000; el subtotal extraído de la línea es 2.700.000."


def test_las_lineas_no_suman_el_subtotal():
    (falla,) = val.validar("factura", _factura(subtotal=410000, total=486000), hoy=HOY)
    assert falla == "Las líneas suman 400.000; el subtotal extraído es 410.000."


def test_subtotal_mas_iva_distinto_del_total():
    (falla,) = val.validar("factura", _factura(total=486000), hoy=HOY)
    assert falla == "Subtotal 400.000 + IVA 76.000 = 476.000; el total extraído es 486.000."


def test_vencimiento_anterior_a_la_emision():
    (falla,) = val.validar("factura", _factura(fecha_vencimiento="2026-07-11", fecha_emision="2026-11-07"), hoy=HOY)
    assert falla == "El vencimiento (2026-07-11) es anterior a la emisión (2026-11-07)."
    assert val.validar("factura", _factura(fecha_vencimiento="2026-11-10"), hoy=HOY) == []  # El mismo día pasa


@pytest.mark.parametrize("nit", ["000.9O7.115-2", "000907115-2", "000.907.115", "NIT 000.907.115-2"])
def test_nit_sin_formato(nit):
    (falla,) = val.validar("factura", _factura(nit_proveedor=nit), hoy=HOY)
    assert falla == f"El NIT extraído {nit!r} no tiene el formato 000.000.000-0."


def test_los_campos_en_null_no_se_validan():
    f = _factura(nit_proveedor=None, fecha_vencimiento=None, iva=None, total=999)  # Sin IVA no se revisa el total
    assert val.validar("factura", f, hoy=HOY) == []
    assert val.validar("devolucion", _devolucion(numero_pedido=None), hoy=HOY) == []


def test_varias_fallas_a_la_vez():
    fallas = val.validar("factura", _factura(subtotal=1, total=2, nit_proveedor="x"), hoy=HOY)
    assert len(fallas) == 3


@pytest.mark.parametrize("numero", ["PED-001", "PED-00011", "ped-0001", "PED 0001", "P-0001"])
def test_numero_de_pedido_sin_formato(numero):
    (falla,) = val.validar("devolucion", _devolucion(numero_pedido=numero), hoy=HOY)
    assert falla == f"El número de pedido extraído {numero!r} no tiene el formato PED-0000."


def test_fecha_de_solicitud_futura():
    assert val.validar("devolucion", _devolucion(fecha_solicitud="2026-12-20"), hoy=HOY) == []  # Hoy pasa
    (falla,) = val.validar("devolucion", _devolucion(fecha_solicitud="2026-12-21"), hoy=HOY)
    assert falla == "La fecha de la solicitud extraída (2026-12-21) es posterior a hoy (2026-12-20)."


def test_hoy_es_obligatorio_y_el_tipo_debe_existir():
    with pytest.raises(TypeError):
        val.validar("devolucion", _devolucion())  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        val.validar("recibo", {}, hoy=HOY)


# --- Las 50 respuestas correctas ---------------------------------------------------------------------------------------


MAL_SUMADOS = [e["id"] for e in INDICE if e["caso_dificil"] == "total_no_coincide"]


def test_los_mal_sumados_son_los_tres_esperados():
    assert MAL_SUMADOS == ["F-001", "F-011", "F-022"]


@pytest.mark.parametrize("id_", [e["id"] for e in INDICE if e["id"] not in MAL_SUMADOS])
def test_cada_respuesta_correcta_pasa_la_validacion(id_):
    r = RESPUESTAS[id_]
    assert val.validar(r["tipo"], r["esperado"], hoy=extraer.FECHA_RECEPCION) == []


@pytest.mark.parametrize("id_", MAL_SUMADOS)
def test_un_total_mal_sumado_falla_solo_en_el_total_con_sus_numeros(id_):
    e = RESPUESTAS[id_]["esperado"]
    (falla,) = val.validar("factura", e, hoy=extraer.FECHA_RECEPCION)
    assert falla == (f"Subtotal {val.pesos(e['subtotal'])} + IVA {val.pesos(e['iva'])} = "
                     f"{val.pesos(e['subtotal'] + e['iva'])}; el total extraído es {val.pesos(e['total'])}.")


def test_la_fecha_de_recepcion_no_deja_ninguna_solicitud_en_el_futuro():
    fechas = [r["esperado"]["fecha_solicitud"] for r in RESPUESTAS.values() if r["tipo"] == "devolucion"]
    assert max(fechas) <= extraer.FECHA_RECEPCION.isoformat()


# --- El reintento, con un cliente falso --------------------------------------------------------------------------------


class ClienteFalso:
    """Responde con las entradas dadas, en orden; una excepción en la lista se lanza. Guarda cada petición."""

    def __init__(self, *respuestas):
        self.respuestas = list(respuestas)
        self.peticiones: list[dict] = []
        self.messages = self

    def create(self, **parametros):
        self.peticiones.append(copy.deepcopy(parametros))
        siguiente = self.respuestas.pop(0)
        if isinstance(siguiente, Exception):
            raise siguiente
        nombre = parametros["tool_choice"]["name"]
        bloque = SimpleNamespace(type="tool_use", id=f"toolu_{len(self.peticiones)}", name=nombre, input=siguiente)
        return SimpleNamespace(content=[bloque], stop_reason="tool_use",
                               usage=SimpleNamespace(input_tokens=1000 * len(self.peticiones), output_tokens=300))


class FallaDeConexion(anthropic.APIConnectionError):
    """Una falla de conexión de la API, sin httpx (no está en requirements.txt).

    Hereda de la excepción de anthropic, así que extraer.py la captura como cualquier anthropic.APIError. No llama al
    constructor de la clase, que pide un httpx.Request: solo deja los atributos que esa clase define.
    """

    def __init__(self) -> None:
        Exception.__init__(self, "Connection error.")
        self.message, self.request, self.body = "Connection error.", None, None


def _error_api():
    return FallaDeConexion()


def test_la_falla_simulada_es_un_error_de_la_api():
    assert isinstance(_error_api(), anthropic.APIError)


ENTRADA_FACTURA = {"id": "F-XXX", "tipo": "factura"}


def _extraer(cliente):
    return extraer.extraer_documento(cliente, ENTRADA_FACTURA, "texto", hoy=HOY)


def test_sin_fallas_una_sola_llamada_y_queda_valido():
    cliente = ClienteFalso(_factura())
    r = _extraer(cliente)
    assert (r["estado"], r["llamadas"], len(cliente.peticiones)) == (extraer.VALIDO, 1, 1)
    assert r["fallas_iniciales"] == r["fallas_finales"] == []
    assert r["tokens_entrada_reintento"] == 0


def test_falla_y_el_reintento_la_corrige():
    cliente = ClienteFalso(_factura(total=486000), _factura())
    r = _extraer(cliente)
    assert (r["estado"], r["llamadas"]) == (extraer.CORREGIDO, 2)
    assert r["primer_intento"]["total"] == 486000 and r["extraccion"]["total"] == 476000
    assert len(r["fallas_iniciales"]) == 1 and r["fallas_finales"] == []
    assert (r["tokens_entrada"], r["tokens_entrada_reintento"]) == (1000, 2000)


def test_si_sigue_fallando_va_a_revision_humana_sin_un_tercer_intento():
    cliente = ClienteFalso(_factura(total=486000), _factura(total=486000), _factura())  # El tercero nunca se pide
    r = _extraer(cliente)
    assert (r["estado"], r["llamadas"], len(cliente.peticiones)) == (extraer.REVISION, 2, 2)
    assert r["fallas_finales"] == ["Subtotal 400.000 + IVA 76.000 = 476.000; el total extraído es 486.000."]
    assert len(cliente.respuestas) == 1


def test_el_maximo_de_reintentos_es_uno():
    assert extraer.MAX_REINTENTOS == 1


def test_una_llamada_que_falla_no_se_reintenta():
    cliente = ClienteFalso(_error_api(), _factura())
    r = _extraer(cliente)
    assert (r["estado"], r["llamadas"], r["extraccion"]) == (extraer.REVISION, 1, None)
    assert r["fallo"].startswith("error de la API") and r["fallas_finales"][0].startswith("La llamada falló")


def test_si_el_reintento_falla_queda_el_primer_intento_en_revision():
    cliente = ClienteFalso(_factura(total=486000), _error_api())
    r = _extraer(cliente)
    assert (r["estado"], r["llamadas"]) == (extraer.REVISION, 2)
    assert r["extraccion"]["total"] == 486000 and r["fallo"] is None
    assert r["fallas_finales"][-1].startswith("El reintento no se pudo hacer")


def test_la_conversacion_del_reintento():
    cliente = ClienteFalso(_factura(total=486000), _factura())
    _extraer(cliente)
    primera, segunda = cliente.peticiones
    nombre = HERRAMIENTAS_POR_TIPO["factura"]["name"]
    assert segunda["messages"][: len(primera["messages"])] == primera["messages"]  # Misma conversación, más dos
    llamada, resultado = segunda["messages"][len(primera["messages"]):]
    (uso,) = llamada["content"]
    assert llamada["role"] == "assistant" and uso["type"] == "tool_use"
    assert (uso["id"], uso["name"], uso["input"]["total"]) == ("toolu_1", nombre, 486000)
    (error,) = resultado["content"]
    assert resultado["role"] == "user" and error["type"] == "tool_result"
    assert error["tool_use_id"] == "toolu_1" and error["is_error"] is True
    assert "el total extraído es 486.000" in error["content"]
    assert "Relee el documento" in error["content"] and "mantenlos tal como están escritos" in error["content"]
    assert segunda["tool_choice"] == {"type": "tool", "name": nombre}  # Sigue forzada


def test_la_devolucion_usa_hoy_inyectado():
    entrada = {"id": "D-XXX", "tipo": "devolucion"}
    cliente = ClienteFalso(_devolucion(fecha_solicitud="2026-12-21"), _devolucion(fecha_solicitud="2026-12-15"))
    r = extraer.extraer_documento(cliente, entrada, "texto", hoy=HOY)
    assert r["estado"] == extraer.CORREGIDO


def test_la_estimacion_incluye_los_reintentos():
    docs = [(e, extraer.leer_documento(e)) for e in INDICE]
    minimo, maximo = extraer.estimar_costo(docs)
    solo_salida = len(docs) * (extraer.SALIDA_ESTIMADA[1] - extraer.SALIDA_ESTIMADA[0]) * extraer.PRECIO_SALIDA
    assert maximo - minimo > solo_salida * 2  # El máximo paga una segunda llamada por documento


def test_resumir_validacion_ve_lo_que_arreglo_y_lo_que_empeoro():
    respuesta = {"id": "F-XXX", "tipo": "factura", "formato": "tabla", "caso_dificil": None, "formato_fecha": "iso",
                 "formato_monto": "puntos", "campos_faltantes": [], "esperado": _factura()}
    primero = _factura(total=486000)
    final = _factura(proveedor="Otro")  # Arregla el total, pero cambia el proveedor
    extraido = {"id": "F-XXX", "primer_intento": primero, "estado": extraer.CORREGIDO, "llamadas": 2,
                "fallas_iniciales": ["x"], "fallas_finales": [], "tokens_entrada": 1000, "tokens_salida": 300,
                "tokens_entrada_reintento": 2000, "tokens_salida_reintento": 300}
    resultados = [{"respuesta": respuesta, "comparacion": cmp.comparar_documento(respuesta, final),
                   "casos": None, "fallo": None}]
    v = extraer.resumir_validacion(resultados, [extraido])
    assert v["estados"][extraer.CORREGIDO] == ["F-XXX"] and v["activaron_validacion"] == ["F-XXX"]
    assert v["reintento_arreglo"] == ["F-XXX.total"] and v["reintento_empeoro"] == ["F-XXX.proveedor"]
    assert v["costo_reintentos_usd"] == round(2000 * extraer.PRECIO_ENTRADA + 300 * extraer.PRECIO_SALIDA, 5)


# --- Frecuencia de fallos entre corridas -------------------------------------------------------------------------------


def _comparacion(errores: list[str]) -> list[dict]:
    return [{"campo": c, "resultado": cmp.ERROR if c in errores else cmp.ACIERTO, "agregado": False}
            for c in ("proveedor", "total")]


def test_frecuencia_de_fallos():
    corridas = [{"F-1": _comparacion(["proveedor"]), "F-2": _comparacion([])},
                {"F-1": _comparacion(["proveedor", "total"]), "F-2": _comparacion(["total"])},
                {"F-1": _comparacion(["proveedor"]), "F-2": _comparacion([])}]
    assert cmp.frecuencia_de_fallos(corridas) == {
        "F-1": {"fallos": 3, "corridas": 3, "campos": {"proveedor": 3, "total": 1}},
        "F-2": {"fallos": 1, "corridas": 3, "campos": {"total": 1}},
    }


def test_comparar_series_antes_y_despues():
    antes = [{"F-1": _comparacion(["proveedor"])}] * 3
    despues = [{"F-1": _comparacion([]), "F-2": _comparacion(["total"])}, {"F-1": _comparacion([])}]
    filas = frecuencias.comparar_series(antes, despues)
    assert [(f["id"], f["antes"], f["n_antes"], f["despues"], f["n_despues"]) for f in filas] == [
        ("F-1", 3, 3, 0, 2), ("F-2", 0, 3, 1, 2)]


def test_validar_no_usa_la_api():
    arbol = ast.parse(Path(val.__file__).read_text(encoding="utf-8"))
    importados = {n.names[0].name for n in ast.walk(arbol) if isinstance(n, ast.Import)}
    importados |= {n.module for n in ast.walk(arbol) if isinstance(n, ast.ImportFrom) and n.module}
    assert "anthropic" not in importados
