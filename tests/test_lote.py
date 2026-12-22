"""Extracción por lotes y guardado en la base (etapa 4.8, bitácora #66). Sin API: un cliente de lotes falso.

Resultados en desorden, reenvío de solicitudes fallidas (y su límite), retomar una corrida guardada (en la fase 1 y en
la 2), el segundo lote de reintentos, guardar dos veces sin duplicar, la muestra estratificada y las tablas nuevas.
"""

import json
import random
import sqlite3
from datetime import datetime
from types import SimpleNamespace

import pytest

from base_datos.conexion import conectar
from extraccion import extraer, lote
from extraccion.generar_documentos import FORMATOS, TIPOS
from extraccion.repositorio import contar_por_estado, guardar_resultado, leer_resultado

INDICE = {e["id"]: e for e in extraer.leer_indice()}
ESPERADO = {id_: extraer.leer_respuesta(e)["esperado"] for id_, e in INDICE.items()}
AHORA = datetime(2026, 12, 22, 10, 0, 0)


def _documentos(*ids):
    return [(INDICE[i], extraer.leer_documento(INDICE[i])) for i in ids]


def _es_reintento(params: dict) -> bool:
    ultimo = params["messages"][-1]["content"]
    return isinstance(ultimo, list) and ultimo[0].get("is_error") is True


class LotesFalsos:
    """Imita client.messages.batches. responder(custom_id, params, ronda) -> ("ok", input) | ("errored", tipo) |
    ("expired",). Entrega los resultados en desorden. caer_en: ids de lote cuyo retrieve lanza (el programa se cae)."""

    def __init__(self, responder=None):
        self.responder = responder or (lambda cid, params, ronda: ("ok", ESPERADO[cid]))
        self.lotes: dict[str, list[dict]] = {}
        self.caer_en: set[str] = set()
        self.messages = SimpleNamespace(batches=self)

    def create(self, requests):
        id_ = f"msgbatch_{len(self.lotes) + 1:03d}"
        self.lotes[id_] = [json.loads(json.dumps(r)) for r in requests]  # Copia, como lo recibiría la API
        return SimpleNamespace(id=id_)

    def retrieve(self, id_):
        if id_ in self.caer_en:
            raise KeyboardInterrupt("el programa se cerró")
        return SimpleNamespace(processing_status="ended", request_counts=None)

    def results(self, id_):
        ronda = list(self.lotes).index(id_)
        resultados = [self._resultado(r["custom_id"], r["params"], ronda) for r in self.lotes[id_]]
        random.Random(ronda).shuffle(resultados)
        return list(reversed(resultados))

    def _resultado(self, custom_id, params, ronda):
        respuesta = self.responder(custom_id, params, ronda)
        if respuesta[0] == "ok":
            bloque = SimpleNamespace(type="tool_use", id=f"toolu_{custom_id}_{ronda}",
                                     name=params["tool_choice"]["name"], input=respuesta[1])
            mensaje = SimpleNamespace(content=[bloque], stop_reason="tool_use",
                                      usage=SimpleNamespace(input_tokens=1000, output_tokens=300))
            return SimpleNamespace(custom_id=custom_id, result=SimpleNamespace(type="succeeded", message=mensaje))
        if respuesta[0] == "errored":
            error = SimpleNamespace(error=SimpleNamespace(type=respuesta[1], message="falla simulada"))
            return SimpleNamespace(custom_id=custom_id, result=SimpleNamespace(type="errored", error=error))
        return SimpleNamespace(custom_id=custom_id, result=SimpleNamespace(type=respuesta[0]))

    def solicitudes(self, id_):
        return [r["custom_id"] for r in self.lotes[id_]]


def _procesar(cliente, documentos, carpeta, estado=None):
    estado = estado or lote.nuevo_estado([e["id"] for e, _ in documentos])
    return lote.procesar(cliente, documentos, estado, esperar=lambda s: None, carpeta=carpeta), estado


# --- Resultados en desorden y fases -----------------------------------------------------------------------------------


def test_los_resultados_en_desorden_llegan_a_su_documento(tmp_path):
    documentos = _documentos("F-002", "F-003", "D-001", "D-002", "D-003")
    cliente = LotesFalsos()
    resultados, _ = _procesar(cliente, documentos, tmp_path)
    for (entrada, _), resultado in zip(documentos, resultados):
        assert resultado["id"] == entrada["id"]
        assert resultado["extraccion"] == ESPERADO[entrada["id"]]
        assert resultado["estado"] == extraer.VALIDO
    (unico,) = cliente.lotes  # Sin fallas: no hay segundo lote
    assert cliente.solicitudes(unico) == ["F-002", "F-003", "D-001", "D-002", "D-003"]  # custom_id = id


def test_el_segundo_lote_lleva_solo_los_reintentos_con_is_error(tmp_path):
    corregible = dict(ESPERADO["F-002"], total=ESPERADO["F-002"]["total"] + 1)

    def responder(cid, params, ronda):
        if cid == "F-002" and not _es_reintento(params):
            return ("ok", corregible)  # El primer intento lee mal el total; el reintento lo corrige
        return ("ok", ESPERADO[cid])

    cliente = LotesFalsos(responder)
    documentos = _documentos("F-001", "F-002", "D-001")  # F-001 está mal sumado en el documento
    resultados, estado = _procesar(cliente, documentos, tmp_path)
    primero, segundo = cliente.lotes
    assert cliente.solicitudes(segundo) == ["F-001", "F-002"]
    for peticion in cliente.lotes[segundo]:
        llamada, error = peticion["params"]["messages"][-2:]
        assert llamada["content"][0]["type"] == "tool_use"
        assert error["content"][0]["is_error"] is True
        assert error["content"][0]["tool_use_id"] == llamada["content"][0]["id"]
    por_id = {r["id"]: r for r in resultados}
    assert por_id["F-002"]["estado"] == extraer.CORREGIDO and por_id["F-002"]["lote"] == segundo
    assert por_id["F-001"]["estado"] == extraer.REVISION  # Conserva el total impreso: sigue fallando
    assert por_id["F-001"]["extraccion"]["total"] == ESPERADO["F-001"]["total"]
    assert por_id["D-001"]["estado"] == extraer.VALIDO and por_id["D-001"]["lote"] == primero
    assert [l["fase"] for l in estado["lotes"]] == ["extraccion", "reintento"]


# --- Reenvío de lo que falló --------------------------------------------------------------------------------------------


def test_las_solicitudes_fallidas_se_reenvian_solas(tmp_path):
    def responder(cid, params, ronda):
        if ronda == 0 and cid == "D-001":
            return ("errored", "api_error")
        if ronda == 0 and cid == "F-002":
            return ("expired",)
        if cid == "D-002":
            return ("errored", "invalid_request_error")  # No se arregla reenviando
        return ("ok", ESPERADO[cid])

    cliente = LotesFalsos(responder)
    documentos = _documentos("F-002", "F-003", "D-001", "D-002")
    resultados, _ = _procesar(cliente, documentos, tmp_path)
    primero, reenvio = cliente.lotes
    assert cliente.solicitudes(reenvio) == ["F-002", "D-001"]  # Solo las fallidas que vale la pena reenviar
    por_id = {r["id"]: r for r in resultados}
    assert por_id["F-002"]["estado"] == por_id["D-001"]["estado"] == extraer.VALIDO
    assert por_id["D-002"]["estado"] == extraer.REVISION and "invalid_request_error" in por_id["D-002"]["fallo"]


def test_los_reenvios_tienen_un_limite(tmp_path):
    cliente = LotesFalsos(lambda cid, params, ronda: ("errored", "overloaded_error") if cid == "D-001"
                          else ("ok", ESPERADO[cid]))
    resultados, _ = _procesar(cliente, _documentos("D-001", "D-003"), tmp_path)
    assert len(cliente.lotes) == 1 + lote.MAX_REENVIOS
    assert [cliente.solicitudes(i) for i in list(cliente.lotes)[1:]] == [["D-001"]] * lote.MAX_REENVIOS
    d001 = resultados[0]
    assert d001["estado"] == extraer.REVISION and "sin más reenvíos" in d001["fallo"]


# --- Retomar ---------------------------------------------------------------------------------------------------------------


def test_retomar_en_la_fase_1_no_vuelve_a_enviar_el_lote(tmp_path):
    documentos = _documentos("F-001", "D-001")
    cliente = LotesFalsos()
    cliente.caer_en = {"msgbatch_001"}
    with pytest.raises(KeyboardInterrupt):
        _procesar(cliente, documentos, tmp_path)
    assert lote.ruta_estado("msgbatch_001", tmp_path).is_file()  # Se guardó antes de esperar

    cliente.caer_en = set()
    estado = lote.buscar_estado("msgbatch_001", tmp_path)
    resultados, _ = _procesar(cliente, documentos, tmp_path, estado)
    assert list(cliente.lotes) == ["msgbatch_001", "msgbatch_002"]  # El 002 es el reintento de F-001, no un reenvío
    assert cliente.solicitudes("msgbatch_002") == ["F-001"]
    assert [r["estado"] for r in resultados] == [extraer.REVISION, extraer.VALIDO]


def test_retomar_en_la_fase_2_no_reenvia_ninguna_fase(tmp_path):
    documentos = _documentos("F-001", "D-001")
    cliente = LotesFalsos()
    cliente.caer_en = {"msgbatch_002"}  # Se cae esperando el lote de reintentos
    with pytest.raises(KeyboardInterrupt):
        _procesar(cliente, documentos, tmp_path)
    cliente.caer_en = set()
    estado = lote.buscar_estado("msgbatch_002", tmp_path)  # Se puede retomar con el id de cualquier lote
    resultados, _ = _procesar(cliente, documentos, tmp_path, estado)
    assert list(cliente.lotes) == ["msgbatch_001", "msgbatch_002"]  # Ninguno nuevo
    assert resultados[0]["estado"] == extraer.REVISION and resultados[0]["llamadas"] == 2


def test_retomar_un_lote_que_no_existe(tmp_path):
    with pytest.raises(FileNotFoundError):
        lote.buscar_estado("msgbatch_999", tmp_path)


# --- Guardar en la base ----------------------------------------------------------------------------------------------------


def _resultado(id_, estado=extraer.VALIDO, extraccion=None, fallas=()):
    r = extraer.nuevo_resultado(id_)
    r.update(estado=estado, extraccion=extraccion if extraccion is not None else ESPERADO[id_],
             fallas_finales=list(fallas))
    return r


def test_guardar_dos_veces_no_duplica(bd):
    entrada = INDICE["F-002"]
    with conectar(bd) as con:
        guardar_resultado(con, entrada, _resultado("F-002", extraer.REVISION, fallas=["x"]), lote_id="a", ahora=AHORA)
        guardar_resultado(con, entrada, _resultado("F-002"), lote_id="b", ahora=AHORA)
        assert con.execute("SELECT COUNT(*) FROM facturas_extraidas").fetchone()[0] == 1
        lineas = con.execute("SELECT COUNT(*) FROM lineas_factura_extraida").fetchone()[0]
        assert lineas == len(ESPERADO["F-002"]["lineas"])
        guardado = leer_resultado(con, "factura", "F-002")
    assert (guardado["estado"], guardado["fallas"], guardado["lote_id"]) == (extraer.VALIDO, [], "b")
    assert guardado["lineas"] == ESPERADO["F-002"]["lineas"]
    assert guardado["total"] == ESPERADO["F-002"]["total"]


def test_guardar_una_devolucion_y_una_sin_datos(bd):
    with conectar(bd) as con:
        guardar_resultado(con, INDICE["D-001"], _resultado("D-001"), lote_id="a", ahora=AHORA)
        sin_datos = extraer.nuevo_resultado("D-002")  # La llamada falló: revision_humana sin extracción
        sin_datos["fallas_finales"] = ["La llamada falló: lote: expired"]
        guardar_resultado(con, INDICE["D-002"], sin_datos, lote_id="a", ahora=AHORA)
        d001 = leer_resultado(con, "devolucion", "D-001")
        d002 = leer_resultado(con, "devolucion", "D-002")
        assert contar_por_estado(con)["devoluciones_extraidas"] == {"revision_humana": 1, "valido": 1}
    assert d001["productos"] == ESPERADO["D-001"]["productos"] and d001["numero_pedido"] == ESPERADO["D-001"]["numero_pedido"]
    assert d002["cliente_nombre"] is None and d002["productos"] == [] and d002["fallas"][0].startswith("La llamada")


def test_un_pedido_inexistente_se_guarda_tal_cual(bd):
    extraccion = dict(ESPERADO["D-001"], numero_pedido="PED-9999")  # No hay clave foránea a pedidos
    with conectar(bd) as con:
        guardar_resultado(con, INDICE["D-001"], _resultado("D-001", extraccion=extraccion), lote_id=None, ahora=AHORA)
        assert leer_resultado(con, "devolucion", "D-001")["numero_pedido"] == "PED-9999"


# --- Las tablas -------------------------------------------------------------------------------------------------------------


def _insertar(con, **cambios):
    fila = {"documento_id": "F-X", "estado": "valido", "fallas": "[]", "fecha_procesamiento": "2026-12-22T10:00:00",
            "proveedor": "P", "fecha_emision": "2026-11-01", "subtotal": 1, "total": 1, "categoria": "otro"} | cambios
    con.execute(f"INSERT INTO facturas_extraidas ({', '.join(fila)}) VALUES ({', '.join('?' * len(fila))})",
                tuple(fila.values()))


@pytest.mark.parametrize("cambios", [{"estado": "aprobado"}, {"fallas": "no es json"}, {"fallas": '{"a": 1}'},
                                     {"proveedor": None}, {"total": None}])
def test_las_tablas_rechazan_datos_incoherentes(bd, cambios):
    with pytest.raises(sqlite3.IntegrityError):
        with conectar(bd) as con:
            _insertar(con, **cambios)


def test_revision_humana_acepta_una_fila_sin_datos_y_las_lineas_se_borran_en_cascada(bd):
    with conectar(bd) as con:
        _insertar(con, documento_id="F-Y", estado="revision_humana", proveedor=None, fecha_emision=None,
                  subtotal=None, total=None, categoria=None)
        _insertar(con)
        con.execute("INSERT INTO lineas_factura_extraida (documento_id, posicion, descripcion, cantidad, "
                    "precio_unitario, subtotal) VALUES ('F-X', 1, 'a', 1, 1, 1)")
        con.execute("DELETE FROM facturas_extraidas WHERE documento_id = 'F-X'")
        assert con.execute("SELECT COUNT(*) FROM lineas_factura_extraida").fetchone()[0] == 0


def test_el_seed_deja_las_tablas_nuevas_vacias(bd):
    with conectar(bd) as con:
        for tabla in ("facturas_extraidas", "lineas_factura_extraida", "devoluciones_extraidas",
                      "productos_devolucion_extraida"):
            assert con.execute(f"SELECT COUNT(*) FROM {tabla}").fetchone()[0] == 0, tabla


# --- Muestra estratificada ------------------------------------------------------------------------------------------------


def _todos(estado_de=lambda e: extraer.VALIDO):
    return [{"id": e["id"], "tipo": e["tipo"], "formato": e["formato"], "estado": estado_de(e)}
            for e in INDICE.values()]


def test_la_muestra_tiene_uno_por_tipo_y_formato_y_es_determinista():
    muestra = lote.muestra_estratificada(_todos())
    assert set(muestra) == {(t, f) for t in TIPOS for f in FORMATOS} and len(muestra) == 10
    for (tipo, formato), id_ in muestra.items():
        assert (INDICE[id_]["tipo"], INDICE[id_]["formato"]) == (tipo, formato)
    assert lote.muestra_estratificada(_todos()) == muestra


def test_la_muestra_solo_toma_validos_y_avisa_si_un_grupo_no_tiene():
    def estado(e):
        if e["tipo"] == "factura" and e["formato"] == "ocr":
            return extraer.REVISION  # Ningún válido en este grupo
        return extraer.CORREGIDO if e["id"].endswith("1") else extraer.REVISION if e["id"].endswith("2") else "valido"

    documentos = _todos(estado)
    muestra = lote.muestra_estratificada(documentos)
    assert muestra[("factura", "ocr")] is None
    estados = {d["id"]: d["estado"] for d in documentos}
    assert all(estados[i] != extraer.REVISION for i in muestra.values() if i)


# --- El programa completo, con el cliente falso ----------------------------------------------------------------------------


@pytest.fixture
def carpetas(tmp_path, monkeypatch):
    monkeypatch.setattr(extraer, "CARPETA_RESULTADOS", tmp_path / "registros")
    monkeypatch.setattr(lote, "CARPETA_LOTES", tmp_path / "registros" / "lotes")
    return tmp_path / "registros"


def test_main_procesa_guarda_y_retomar_no_duplica(bd, carpetas, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "s")
    cliente = LotesFalsos()
    args = ["--ids", "F-001,D-001", "--base", str(bd)]
    assert lote.main(args, cliente=cliente, esperar=lambda s: None) == 0
    assert list(cliente.lotes) == ["msgbatch_001", "msgbatch_002"]
    (salida,) = [c for c in carpetas.iterdir() if c.name.startswith("lote-")]
    revision = (salida / "revision_humana.md").read_text(encoding="utf-8")
    assert "### F-001 (factura, tabla)" in revision and "el total extraído es 281.439" in revision
    assert "Muestra estratificada" in revision

    # Retomar una corrida terminada: ningún lote nuevo y la base sin duplicados
    assert lote.main(["--retomar", "msgbatch_001", "--base", str(bd)], cliente=cliente, esperar=lambda s: None) == 0
    assert len(cliente.lotes) == 2
    with conectar(bd) as con:
        assert contar_por_estado(con) == {"facturas_extraidas": {"revision_humana": 1},
                                          "devoluciones_extraidas": {"valido": 1}}


def test_main_sin_confirmar_no_envia(bd, carpetas, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "n")
    cliente = LotesFalsos()
    assert lote.main(["--ids", "F-001", "--base", str(bd)], cliente=cliente) == 1
    assert cliente.lotes == {}


def test_main_con_esquema_viejo_no_envia(bd, carpetas, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "s")
    with conectar(bd) as con:
        con.executescript("DROP TABLE lineas_factura_extraida; DROP TABLE facturas_extraidas;")
    cliente = LotesFalsos()
    assert lote.main(["--ids", "F-001", "--base", str(bd)], cliente=cliente) == 2
    assert cliente.lotes == {}


def test_la_estimacion_del_lote_es_la_mitad():
    documentos = _documentos("F-001", "D-001")
    assert lote.estimar_costo_lote(documentos) == tuple(c * 0.5 for c in extraer.estimar_costo(documentos))
