"""Coordinador de la investigación (etapa 5.3, bitácora #81). Sin API: `correr` se inyecta con subagentes falsos.

Paralelo en la primera vuelta, reintento por salida inválida en la misma conversación, validación de la revisión, tope
de costo, segunda vuelta con el encargo de la revisión y registro.
"""

import asyncio
import json
from collections import defaultdict

import pytest

from investigacion import coordinador as coord
from investigacion import encargos as enc
from investigacion.probar import Corrida
from investigacion.salidas import ErrorSalidaSubagente, validar_revision
from mcp_investigacion.consultas import fuente_id
from scripts import generar_analitica as g

HOY = g.CORTE.isoformat()
PERIODO = enc.PERIODO_PRUEBA
PREGUNTA = enc.PREGUNTA_PRUEBA

F_DATOS = fuente_id("tasa_devoluciones(agrupar_por='mes')")
F_ENTREGAS = fuente_id("entregas_tarde(agrupar_por='region')")
F_TICKETS = fuente_id("contar_tickets(agrupar_por='mes')")
F_VERIFICACION = fuente_id("tasa_devoluciones(agrupar_por='mes', filtros={'motivo': 'llego_tarde'})")
NUM = {"descripcion": "devoluciones sobre líneas", "origen": "medido", "conteo": 12, "base": 340, "tasa": 0.0353}


def resultado_de(fid: str, conteo: int = NUM["conteo"], base: int = NUM["base"]) -> dict:
    """Un resultado con la forma real de la herramienta del prefijo, cuyo total es (conteo, base) (5.4)."""
    total = {"TD": {"lineas": base, "devoluciones": conteo}, "ET": {"pedidos": base, "pedidos_tarde": conteo},
             "CT": {"tickets": base}}[fid[:2]]
    grupos = [{"grupo": "un grupo", "tickets": conteo}] if fid[:2] == "CT" else []
    return {"fuente_id": fid, "fuente": "consulta", "grupos": grupos, "total": total}


def _investigador(fuente: str, afirmacion: str = "Algo cambió en un grupo.") -> dict:
    return {"hallazgos": [{"afirmacion": afirmacion, "numeros": [NUM], "fuentes": [fuente]}], "no_cubierto": []}


VERIFICACION = {"subagente": "datos", "motivo": "Se midió 'llegó tarde' en toda la tienda.",
                "encargo": "Mide las devoluciones por llegó tarde dentro de la transportadora y región donde suben las "
                           "entregas tarde, por mes, frente al resto."}
SINTESIS = {"causas": [{"causa": "Un grupo.", "periodo": "Desde un mes.", "numeros": [NUM], "fuentes": [F_DATOS]}],
            "contradicciones": [], "no_cubierto": []}
INFORME = "# Informe\n\nRespuesta [" + F_DATOS + "]."
# 5.5: con cobertura en el encargo, la redacción agrega la sección de alcance (como pide su prompt)
INFORME_CON_ALCANCE = INFORME + "\n\n## Alcance de esta investigación\n\nNo se pudo hacer todo."


class Falso:
    """Subagentes falsos: cada llamada devuelve una Corrida armada y queda registrada (nombre, texto, opciones)."""

    def __init__(self, *, costo: float = 0.01, respuestas: dict | None = None, verificaciones=None):
        self.costo, self.llamadas = costo, []
        self.verificaciones = [VERIFICACION] if verificaciones is None else verificaciones
        self.respuestas = defaultdict(list, {k: list(v) for k, v in (respuestas or {}).items()})
        self.por_paso = defaultdict(int)

    def _por_defecto(self, nombre: str, texto: str) -> tuple[str, dict]:
        if nombre == "datos":
            if enc.SECCION_VERIFICACION in texto:
                return json.dumps(_investigador(F_VERIFICACION, "Verificado dentro del grupo.")), {
                    F_VERIFICACION: "tasa_devoluciones(llego_tarde)"}
            fuente = F_ENTREGAS if "entregas tarde (qué transportadora" in texto else F_DATOS
            return json.dumps(_investigador(fuente)), {fuente: "consulta"}
        if nombre == "tickets":
            return json.dumps(_investigador(F_TICKETS)), {F_TICKETS: "contar_tickets(agrupar_por='mes')"}
        if nombre == "revision":
            return json.dumps({"verificaciones": self.verificaciones}), {}
        if nombre == "sintesis":
            return json.dumps(SINTESIS), {}
        # Con cobertura en el encargo, o si el reintento pide la sección, la incluye
        con_alcance = enc.SECCION_COBERTURA in texto or "Alcance de esta investigación" in texto
        return (INFORME_CON_ALCANCE if con_alcance else INFORME), {}

    async def __call__(self, nombre: str, texto: str, *, tope_usd: float, reanudar: str | None = None) -> Corrida:
        self.llamadas.append({"nombre": nombre, "texto": texto, "tope_usd": tope_usd, "reanudar": reanudar})
        await asyncio.sleep(0)
        if self.respuestas[nombre]:
            respuesta, vistas = self.respuestas[nombre].pop(0)
        else:
            respuesta, vistas = self._por_defecto(nombre, texto)
        self.por_paso[nombre] += 1
        return Corrida(texto_final=respuesta, fuentes_vistas=vistas, costo_usd=self.costo, fin="success",
                       resultados_vistos={fid: resultado_de(fid) for fid in vistas},
                       sesion=f"sesion-{nombre}-{self.por_paso[nombre]}", mensajes_modelo=["m1"])

    def de(self, nombre: str) -> list[dict]:
        return [l for l in self.llamadas if l["nombre"] == nombre]


def _investigar(falso, tmp_path, **kw) -> coord.Investigacion:
    return asyncio.run(coord.investigar(PREGUNTA, PERIODO, correr=falso, hoy=HOY, carpeta=tmp_path, **kw))


# ---- El flujo completo ----

def test_flujo_completo_con_segunda_vuelta(tmp_path):
    falso = Falso()
    inv = _investigar(falso, tmp_path)
    assert [l["nombre"] for l in falso.llamadas] == ["datos", "datos", "tickets", "revision", "datos", "sintesis",
                                                     "redaccion"]
    assert [p.clave for p in inv.pasos] == ["datos·que_cambio", "datos·entregas", "tickets", "revision",
                                            "datos·verificacion-1", "sintesis", "redaccion"]
    assert all(p.valida for p in inv.pasos) and inv.informe == INFORME and inv.cobertura == []
    assert inv.verificaciones == [VERIFICACION]
    assert inv.costo_total == pytest.approx(0.07)


def test_los_encargos_de_la_primera_vuelta_van_enfocados(tmp_path):
    falso = Falso()
    _investigar(falso, tmp_path)
    datos = [l["texto"] for l in falso.de("datos")]
    assert enc.ENFOQUES["datos"]["que_cambio"] in datos[0] and enc.ENFOQUES["datos"]["entregas"] in datos[1]
    assert enc.SECCION_ENFOQUE not in falso.de("tickets")[0]["texto"]
    assert all(f"como si hoy fuera el {HOY}" in l["texto"] for l in falso.llamadas[:4])


# ---- Paralelo ----

def test_la_primera_vuelta_corre_en_paralelo(tmp_path):
    """Los tres arrancan antes de que termine el primero: cada falso espera a que hayan arrancado los tres."""
    arrancados, todos = [], asyncio.Event()
    falso = Falso()

    async def correr(nombre, texto, *, tope_usd, reanudar=None):
        if len(falso.llamadas) < 3:  # Primera vuelta
            arrancados.append(nombre)
            if len(arrancados) == 3:
                todos.set()
            await asyncio.wait_for(todos.wait(), timeout=2)  # En serie, el primero se quedaría esperando
        return await falso(nombre, texto, tope_usd=tope_usd, reanudar=reanudar)

    inv = _investigar(correr, tmp_path)
    assert arrancados == ["datos", "datos", "tickets"] and inv.informe


def test_la_segunda_vuelta_tambien_corre_en_paralelo(tmp_path):
    otra = {**VERIFICACION, "subagente": "tickets", "encargo": "Cuenta los tickets de envío por región y mes."}
    falso = Falso(verificaciones=[VERIFICACION, otra])
    inv = _investigar(falso, tmp_path)
    segunda = [p for p in inv.pasos if p.vuelta == 2]
    assert [p.clave for p in segunda] == ["datos·verificacion-1", "tickets·verificacion-2"]
    nombres = [l["nombre"] for l in falso.llamadas]
    assert nombres[4:6] == ["datos", "tickets"]  # Lanzadas juntas, antes de la síntesis


# ---- Reintento por salida inválida ----

def test_reintento_en_la_misma_conversacion_con_las_fallas(tmp_path):
    invalida = (json.dumps({"hallazgos": []}), {})  # Le falta no_cubierto
    falso = Falso(respuestas={"tickets": [invalida]})
    inv = _investigar(falso, tmp_path)
    tickets = falso.de("tickets")
    assert len(tickets) == 2
    assert tickets[1]["reanudar"] == "sesion-tickets-1"  # Misma conversación (decisión del usuario)
    assert "faltan no_cubierto" in tickets[1]["texto"] and "no cumple el formato" in tickets[1]["texto"]
    paso = next(p for p in inv.pasos if p.clave == "tickets")
    assert paso.valida and paso.intentos == 2 and paso.costo_usd == pytest.approx(0.02)
    assert (tmp_path / "03-tickets" / "resumen.json").exists() and (tmp_path / "03-tickets-reintento").exists()
    assert inv.cobertura == []


# ---- Números contra sus fuentes (5.4, bitácora #83) ----

def test_suma_a_mano_se_reintenta_con_el_mensaje_y_queda_valida(tmp_path):
    """168/2558 no está en el resultado citado (su total es 12/340): falla, el reintento lo dice y la corrección pasa."""
    sumado = {**NUM, "conteo": 168, "base": 2558, "tasa": 0.0657}
    mala = (json.dumps({"hallazgos": [{"afirmacion": "Sube.", "numeros": [sumado], "fuentes": [F_DATOS]}],
                        "no_cubierto": []}), {F_DATOS: "consulta"})
    falso = Falso(respuestas={"datos": [mala]})
    inv = _investigar(falso, tmp_path)
    reintento = next(l for l in falso.de("datos") if l["reanudar"] == "sesion-datos-1")
    assert "168/2558" in reintento["texto"] and "consulta ese rango y usa su total" in reintento["texto"]
    paso = next(p for p in inv.pasos if p.clave == "datos·que_cambio")
    assert paso.valida and paso.intentos == 2 and inv.cobertura == []
    assert F_DATOS in json.loads((tmp_path / "resultados.json").read_text(encoding="utf-8"))


def test_sintesis_y_redaccion_se_verifican_contra_los_resultados_de_la_cadena(tmp_path):
    sin_respaldo = {"causas": [{**SINTESIS["causas"][0], "numeros": [{**NUM, "conteo": 99, "tasa": 0.2912}]}],
                    "contradicciones": [], "no_cubierto": []}
    sin_par = (f"# Informe\n\n- Sube: 13 de 340 líneas [{F_DATOS}].", {})  # Ninguna fuente trae 13/340
    falso = Falso(respuestas={"sintesis": [(json.dumps(sin_respaldo), {})], "redaccion": [sin_par]})
    inv = _investigar(falso, tmp_path)
    assert "99/340" in falso.de("sintesis")[1]["texto"]
    assert "13 de 340" in falso.de("redaccion")[1]["texto"] and inv.informe == INFORME
    # Los receptores guardan los resultados de la cadena que recibieron
    guardados = json.loads((tmp_path / "06-sintesis" / "resultados.json").read_text(encoding="utf-8"))
    assert {F_DATOS, F_ENTREGAS, F_TICKETS} <= set(guardados)


# ---- Historial de intentos (#84) ----

def test_un_paso_que_falla_y_luego_pasa_conserva_las_fallas_en_el_historial(tmp_path):
    sumado = {**NUM, "conteo": 168, "base": 2558, "tasa": 0.0657}
    mala = (json.dumps({"hallazgos": [{"afirmacion": "Sube.", "numeros": [sumado], "fuentes": [F_DATOS]}],
                        "no_cubierto": []}), {F_DATOS: "consulta"})
    falso = Falso(respuestas={"datos": [mala]})
    inv = _investigar(falso, tmp_path)
    paso = next(p for p in inv.pasos if p.clave == "datos·que_cambio")
    assert paso.valida and paso.fallas == []  # fallas: las del último intento
    assert [(h["intento"], h["valida"]) for h in paso.historial] == [(1, False), (2, True)]
    assert any("168/2558" in f for f in paso.historial[0]["fallas"]) and paso.historial[1]["fallas"] == []
    # En resumen.json, aunque el segundo intento salió bien
    resumen = json.loads((tmp_path / "resumen.json").read_text(encoding="utf-8"))
    guardado = next(p for p in resumen["pasos"] if p["clave"] == "datos·que_cambio")
    assert guardado["fallas"] == [] and guardado["historial"][0]["fallas"] == paso.historial[0]["fallas"]
    # La salida del primer intento, junto al paso
    intento1 = json.loads((tmp_path / "01-datos-que_cambio" / "salida_intento1.json").read_text(encoding="utf-8"))
    assert intento1["hallazgos"][0]["numeros"][0]["conteo"] == 168
    # Un paso sin reintento tiene un solo intento en el historial y no guarda salida_intento1
    tickets = next(p for p in inv.pasos if p.clave == "tickets")
    assert tickets.historial == [{"intento": 1, "valida": True, "fallas": []}]
    assert not list((tmp_path / "03-tickets").glob("salida_intento1.*"))
    assert inv.reintentos_por_tipo() == (1, {"numero_sin_respaldo": 1, "cita": 0, "cobertura": 0, "formato": 0})


def test_salida_intento1_de_texto_y_de_redaccion(tmp_path):
    falso = Falso(respuestas={"tickets": [("no es JSON", {})], "redaccion": [("sin título", {})]})
    inv = _investigar(falso, tmp_path)
    assert (tmp_path / "03-tickets" / "salida_intento1.txt").read_text(encoding="utf-8") == "no es JSON"
    assert (tmp_path / "07-redaccion" / "salida_intento1.md").read_text(encoding="utf-8") == "sin título"
    assert inv.reintentos_por_tipo() == (2, {"numero_sin_respaldo": 0, "cita": 0, "cobertura": 0, "formato": 2})


def test_un_paso_que_falla_dos_veces_no_cuenta_un_tercer_reintento(tmp_path):
    invalida = ("no es JSON", {})
    inv = _investigar(Falso(respuestas={"tickets": [invalida, invalida]}), tmp_path)
    paso = next(p for p in inv.pasos if p.clave == "tickets")
    assert [h["valida"] for h in paso.historial] == [False, False] and paso.fallas == paso.historial[1]["fallas"]
    assert inv.reintentos_por_tipo()[0] == 1


@pytest.mark.parametrize("falla, tipo", [
    ("hallazgos[1].numeros[3] ('x': 168/2558): no aparece como grupo ni como total en TD-d248798d. …",
     "numero_sin_respaldo"),
    ("causas[0].numeros[0] ('x': 99/340): no coincide con ningún número de los hallazgos …", "numero_sin_respaldo"),
    ("«13 de 340» en «- Sube…»: no aparece en los resultados de [TD-1a2b3c4d]. …", "numero_sin_respaldo"),
    ("«13 de 340» en «- Sube…»: no tiene un [fuente_id] en la misma oración o viñeta. …", "cita"),
    ("hallazgos[0].fuentes[0]: el fuente_id 'TD-00000000' no lo devolvió ninguna herramienta", "cita"),
    ("no_cubierto[3]: faltan fuentes", "cita"),
    ("hallazgos[0]: un número declarado necesita citar la fuente que lo declara (informes_calidad o buscar_tickets)",
     "cita"),
    ("salida: faltan no_cubierto", "formato"),
    ("la respuesta no es JSON (ni un bloque ```json)", "formato"),
    ("hallazgos[0].numeros[0]: la tasa 0.1 no cuadra con 12/340 = 0.0353", "formato"),
])
def test_tipo_de_falla(falla, tipo):
    from investigacion.salidas import tipo_de_falla
    assert tipo_de_falla(falla) == tipo


def test_si_vuelve_a_fallar_sigue_sin_ella_y_lo_anota(tmp_path):
    invalida = ("no es JSON", {})
    falso = Falso(respuestas={"tickets": [invalida, invalida]})
    inv = _investigar(falso, tmp_path)
    assert len(falso.de("tickets")) == 2  # Un solo reintento
    assert any(c.startswith("tickets: salida inválida tras 2 intento(s)") for c in inv.cobertura)
    sintesis = falso.de("sintesis")[0]["texto"]
    assert '"tickets"' not in sintesis.split(enc.SECCION_HALLAZGOS)[1] and inv.informe


def test_el_reintento_acepta_las_fuentes_vistas_en_la_primera_corrida(tmp_path):
    """En la misma conversación, los resultados de herramientas de la primera corrida siguen valiendo."""
    otra = fuente_id("tasa_devoluciones(agrupar_por='proveedor')")
    mala = json.dumps(_investigador(F_DATOS) | {"extra": 1})
    buena = json.dumps(_investigador(F_DATOS))
    falso = Falso(respuestas={"datos": [(mala, {F_DATOS: "c", otra: "c"}), (buena, {})]})
    inv = _investigar(falso, tmp_path)
    assert inv.pasos[0].valida and inv.pasos[0].intentos == 2


def test_sin_sesion_no_hay_reintento(tmp_path):
    falso = Falso(respuestas={"tickets": [("no es JSON", {})]})

    async def correr(nombre, texto, *, tope_usd, reanudar=None):
        corrida = await falso(nombre, texto, tope_usd=tope_usd, reanudar=reanudar)
        if nombre == "tickets":
            corrida.sesion = None  # La corrida se cortó antes del ResultMessage
        return corrida

    inv = _investigar(correr, tmp_path)
    assert len(falso.de("tickets")) == 1 and any(c.startswith("tickets:") for c in inv.cobertura)


# ---- Revisión ----

@pytest.mark.parametrize(("salida", "en_falla"), [
    ({"verificaciones": [VERIFICACION] * 3}, "como máximo 2"),
    ({"verificaciones": [{**VERIFICACION, "subagente": "redaccion"}]}, "debe ser datos o tickets"),
    ({"verificaciones": [{**VERIFICACION, "subagente": "otro"}]}, "debe ser datos o tickets"),
    ({"verificaciones": [{**VERIFICACION, "encargo": "  "}]}, "encargo: debe ser texto no vacío"),
    ({"verificaciones": [{**VERIFICACION, "prioridad": 1}]}, "claves que no van: prioridad"),
    ({"verificaciones": "datos"}, "debe ser una lista"),
    ({}, "faltan verificaciones"),
])
def test_la_revision_invalida_se_rechaza(salida, en_falla):
    with pytest.raises(ErrorSalidaSubagente) as info:
        validar_revision(salida)
    assert any(en_falla in f for f in info.value.fallas), info.value.fallas


def test_la_revision_acepta_cero_a_dos():
    assert validar_revision({"verificaciones": []}) == {"verificaciones": []}
    assert validar_revision({"verificaciones": [VERIFICACION, VERIFICACION]})


def test_revision_invalida_dos_veces_no_hay_segunda_vuelta(tmp_path):
    demasiadas = (json.dumps({"verificaciones": [VERIFICACION] * 3}), {})
    falso = Falso(respuestas={"revision": [demasiadas, demasiadas]})
    inv = _investigar(falso, tmp_path)
    assert len(falso.de("revision")) == 2 and not [p for p in inv.pasos if p.vuelta == 2]
    assert "Sin segunda vuelta: la revisión no entregó una salida válida." in inv.cobertura
    assert inv.informe  # Sigue a síntesis y redacción con la primera vuelta


def test_la_revision_recibe_los_hallazgos_y_las_fuentes_citadas(tmp_path):
    falso = Falso()
    _investigar(falso, tmp_path)
    texto = falso.de("revision")[0]["texto"]
    for clave in ("datos·que_cambio", "datos·entregas", "tickets"):
        assert f'"{clave}"' in texto
    fuentes = texto.split(enc.SECCION_FUENTES)[1]
    assert all(f in fuentes for f in (F_DATOS, F_ENTREGAS, F_TICKETS))


# ---- Segunda vuelta ----

def test_la_segunda_vuelta_recibe_el_encargo_de_la_revision(tmp_path):
    falso = Falso()
    inv = _investigar(falso, tmp_path)
    verificacion = falso.de("datos")[2]["texto"]
    assert enc.SECCION_VERIFICACION in verificacion
    assert VERIFICACION["encargo"] in verificacion and VERIFICACION["motivo"] in verificacion
    assert enc.SECCION_ENFOQUE not in verificacion
    paso = inv.pasos[4]
    assert paso.vuelta == 2 and paso.verificacion == {"motivo": VERIFICACION["motivo"],
                                                      "encargo": VERIFICACION["encargo"]}


def test_los_hallazgos_de_la_segunda_vuelta_llegan_marcados_a_sintesis(tmp_path):
    falso = Falso()
    _investigar(falso, tmp_path)
    texto = falso.de("sintesis")[0]["texto"]
    recibidos = json.loads(texto.split(enc.SECCION_HALLAZGOS)[1].split("```json\n")[1].split("\n```")[0])
    assert recibidos["datos·verificacion-1"]["vuelta"] == 2
    assert recibidos["datos·verificacion-1"]["verificacion"] == VERIFICACION["motivo"]
    assert {recibidos[k]["vuelta"] for k in ("datos·que_cambio", "datos·entregas", "tickets")} == {1}
    assert F_VERIFICACION in texto.split(enc.SECCION_FUENTES)[1]


def test_sin_verificaciones_no_hay_segunda_vuelta(tmp_path):
    falso = Falso(verificaciones=[])
    inv = _investigar(falso, tmp_path)
    assert [l["nombre"] for l in falso.llamadas] == ["datos", "datos", "tickets", "revision", "sintesis",
                                                     "redaccion"]
    assert inv.informe and not inv.verificaciones


def test_nunca_hay_una_tercera_vuelta(tmp_path):
    falso = Falso()
    inv = _investigar(falso, tmp_path)
    assert len(falso.de("revision")) == 1 and max(p.vuelta or 0 for p in inv.pasos) == coord.MAX_VUELTAS == 2


# ---- Tope de costo ----

def test_el_tope_detiene_la_investigacion_y_lo_dice(tmp_path):
    falso = Falso(costo=0.4)  # Primera vuelta: 3 × 0,4 = 1,2 ≥ 1
    inv = _investigar(falso, tmp_path)
    assert [l["nombre"] for l in falso.llamadas] == ["datos", "datos", "tickets"]
    assert any("Se alcanzó el tope de 1.0 USD antes de revision" in c for c in inv.cobertura)
    assert inv.informe is None and not falso.de("sintesis")


def test_el_tope_por_corrida_reparte_lo_que_queda(tmp_path):
    falso = Falso(costo=0.1)
    _investigar(falso, tmp_path, tope_usd=0.6)
    primera = [l["tope_usd"] for l in falso.llamadas[:3]]
    assert primera == [pytest.approx(0.2)] * 3 and sum(primera) <= 0.6  # Nunca más que lo restante
    revision = falso.de("revision")[0]["tope_usd"]
    assert revision == pytest.approx(0.3)  # 0,6 − 0,3 gastado, una sola corrida
    assert all(l["tope_usd"] <= coord.TOPE_COSTO_USD for l in falso.llamadas)


def test_sin_presupuesto_no_se_reintenta(tmp_path):
    falso = Falso(costo=0.35, respuestas={"tickets": [("no es JSON", {})]})
    inv = _investigar(falso, tmp_path)
    assert len(falso.de("tickets")) == 1  # 3 × 0,35 = 1,05: ya no queda para el reintento
    assert any(c.startswith("tickets:") for c in inv.cobertura)


# ---- Registro ----

def test_el_resumen_registra_pasos_verificaciones_costo_y_cobertura(tmp_path):
    falso = Falso(respuestas={"tickets": [("no es JSON", {}), ("no es JSON", {})]})
    inv = _investigar(falso, tmp_path)
    resumen = json.loads((tmp_path / "resumen.json").read_text(encoding="utf-8"))
    assert resumen["costo_total_usd"] == pytest.approx(inv.costo_total)
    assert resumen["tope_usd"] == 1.0 and resumen["max_vueltas"] == 2 and resumen["hoy"] == HOY
    assert [p["clave"] for p in resumen["pasos"]] == [p.clave for p in inv.pasos]
    assert resumen["verificaciones"] == [VERIFICACION] and resumen["cobertura"] == inv.cobertura
    assert next(p for p in resumen["pasos"] if p["clave"] == "tickets")["intentos"] == 2
    assert (tmp_path / "informe.md").read_text(encoding="utf-8") == INFORME_CON_ALCANCE  # Hubo cobertura (5.5)
    assert next(p for p in resumen["pasos"] if p["clave"] == "tickets")["estado"] == "invalido"
    for numero, carpeta in enumerate(["datos-que_cambio", "datos-entregas", "tickets", "revision",
                                      "datos-verificacion-1", "sintesis", "redaccion"], start=1):
        assert (tmp_path / f"{numero:02d}-{carpeta}" / "encargo.md").exists(), carpeta


def test_el_plan_dice_las_vueltas_y_el_tope():
    plan = coord._plan(PREGUNTA, PERIODO, HOY)
    assert "datos·que_cambio" in plan and "datos·entregas" in plan and "tickets" in plan
    assert f"{coord.TOPE_INVESTIGACION_USD} USD" in plan and f"máximo de vueltas: {coord.MAX_VUELTAS}" in plan


# ---- Fallas y cobertura (5.5, bitácora #86) ----

from claude_agent_sdk import ResultError  # noqa: E402


def _api(estado: int) -> ResultError:
    return ResultError("API Error", data={"is_error": True, "subtype": "success", "api_error_status": estado,
                                          "terminal_reason": "api_error"}, exit_code=1)


def _con_excepciones(falso: Falso, lanzar: dict[str, list[Exception]]):
    """Envuelve el falso: las primeras llamadas de cada subagente lanzan las excepciones de la lista."""
    async def correr(nombre, texto, *, tope_usd, reanudar=None):
        if lanzar.get(nombre):
            raise lanzar[nombre].pop(0)
        return await falso(nombre, texto, tope_usd=tope_usd, reanudar=reanudar)
    return correr


def _investigar_con(correr, tmp_path) -> coord.Investigacion:
    return asyncio.run(coord.investigar(PREGUNTA, PERIODO, correr=correr, hoy=HOY, carpeta=tmp_path, espera=0))


def test_excepcion_transitoria_se_recupera_al_reintentar(tmp_path):
    falso = Falso()
    inv = _investigar_con(_con_excepciones(falso, {"tickets": [_api(429)]}), tmp_path)
    paso = next(p for p in inv.pasos if p.clave == "tickets")
    assert paso.estado == "valido" and paso.falla is None
    assert paso.fallas_api == [{"clase": "transitoria", "tipo": "limite_de_tasa", "mensaje": "API Error (exit code: 1)",
                                "intento_api": 1}]
    assert inv.cobertura == [] and inv.informe == INFORME and len(falso.de("tickets")) == 1


def test_transitoria_que_se_repite_deja_el_paso_en_fallo(tmp_path):
    inv = _investigar_con(_con_excepciones(Falso(), {"tickets": [_api(529), _api(529)]}), tmp_path)
    paso = next(p for p in inv.pasos if p.clave == "tickets")
    assert paso.estado == "fallo" and paso.falla["clase"] == "transitoria" and len(paso.fallas_api) == 2


def test_excepcion_permanente_la_investigacion_sigue_sin_ese_paso_y_lo_dice(tmp_path):
    lanzar = {"tickets": [_api(401), _api(401)]}
    falso = Falso()
    inv = _investigar_con(_con_excepciones(falso, lanzar), tmp_path)
    paso = next(p for p in inv.pasos if p.clave == "tickets")
    assert len(lanzar["tickets"]) == 1  # Permanente: no se reintentó
    assert paso.estado == "fallo" and not paso.valida
    assert paso.falla == {"clase": "permanente", "tipo": "autenticacion", "mensaje": "API Error (exit code: 1)",
                          "intentado": "tickets", "intento": 1}
    assert any(c.startswith("tickets: falló (permanente, autenticacion)") for c in inv.cobertura)
    # Los demás pasos siguieron, y síntesis y redacción recibieron la cobertura
    assert all(p.valida for p in inv.pasos if p.clave != "tickets") and inv.informe == INFORME_CON_ALCANCE
    sintesis, redaccion = falso.de("sintesis")[0]["texto"], falso.de("redaccion")[0]["texto"]
    assert enc.SECCION_COBERTURA in sintesis and "falló (permanente, autenticacion)" in redaccion
    assert '"tickets"' not in sintesis.split(enc.SECCION_HALLAZGOS)[1].split(enc.SECCION_FUENTES)[0]
    # Registro: falla.json y encargo.md del paso, y el estado en resumen.json
    assert json.loads((tmp_path / "03-tickets" / "falla.json").read_text(encoding="utf-8"))["tipo"] == "autenticacion"
    assert (tmp_path / "03-tickets" / "encargo.md").exists()
    resumen = json.loads((tmp_path / "resumen.json").read_text(encoding="utf-8"))
    assert next(p for p in resumen["pasos"] if p["clave"] == "tickets")["estado"] == "fallo"


def _con_fin(falso: Falso, nombre: str, fin: str):
    async def correr(n, texto, *, tope_usd, reanudar=None):
        corrida = await falso(n, texto, tope_usd=tope_usd, reanudar=reanudar)
        if n == nombre:
            corrida.fin = fin
        return corrida
    return correr


def test_paso_incompleto_con_salida_valida_se_usa_como_parcial(tmp_path):
    falso = Falso()
    inv = _investigar_con(_con_fin(falso, "tickets", "error_max_turns"), tmp_path)
    paso = next(p for p in inv.pasos if p.clave == "tickets")
    assert paso.estado == "incompleto" and paso.parcial and paso.valida
    assert '"parcial": true' in falso.de("sintesis")[0]["texto"]
    assert any("tickets: terminó por un tope (error_max_turns); se usa su salida como parcial" in c
               for c in inv.cobertura)


def test_paso_incompleto_sin_salida_valida_no_se_reintenta_y_se_anota(tmp_path):
    falso = Falso(respuestas={"tickets": [("no es JSON", {})]})
    inv = _investigar_con(_con_fin(falso, "tickets", "error_max_budget_usd"), tmp_path)
    paso = next(p for p in inv.pasos if p.clave == "tickets")
    assert paso.estado == "incompleto" and not paso.parcial and not paso.valida
    assert len(falso.de("tickets")) == 1  # Un tope no se arregla reintentando
    assert any("sin una salida válida" in c for c in inv.cobertura)


def _con_errores_de_herramienta(falso: Falso, menciona_en_el_primero: bool):
    """datos·entregas recibe dos no_disponible de entregas_tarde en su primera corrida."""
    con_mencion = json.dumps({"hallazgos": _investigador(F_ENTREGAS)["hallazgos"],
                              "no_cubierto": [{"texto": "entregas_tarde no respondió: no se midieron.", "fuentes": []}]})

    async def correr(nombre, texto, *, tope_usd, reanudar=None):
        corrida = await falso(nombre, texto, tope_usd=tope_usd, reanudar=reanudar)
        if nombre == "datos" and "entregas tarde (qué transportadora" in texto:
            corrida.errores_por_herramienta = {"entregas_tarde": {"no_disponible": 2}}
            if menciona_en_el_primero:
                corrida.texto_final = con_mencion
        elif nombre == "datos" and "dilo en no_cubierto" in texto:  # El reintento corrige
            corrida.texto_final = con_mencion
        return corrida
    return correr


def test_herramienta_con_error_no_reportada_se_reintenta_con_el_mensaje(tmp_path):
    falso = Falso()
    inv = _investigar_con(_con_errores_de_herramienta(falso, False), tmp_path)
    paso = next(p for p in inv.pasos if p.clave == "datos·entregas")
    assert paso.valida and paso.intentos == 2 and paso.errores_herramienta == {"entregas_tarde": {"no_disponible": 2}}
    reintento = next(l for l in falso.de("datos") if l["reanudar"])
    assert "la herramienta entregas_tarde falló 2 veces (no_disponible); dilo en no_cubierto" in reintento["texto"]
    assert inv.reintentos_por_tipo()[1]["cobertura"] == 1
    assert any("datos·entregas: la herramienta entregas_tarde devolvió error 2 veces" in c for c in inv.cobertura)
    assert inv.informe == INFORME_CON_ALCANCE


def test_herramienta_con_error_reportada_pasa_a_la_primera(tmp_path):
    inv = _investigar_con(_con_errores_de_herramienta(Falso(), True), tmp_path)
    paso = next(p for p in inv.pasos if p.clave == "datos·entregas")
    assert paso.valida and paso.intentos == 1


def test_redaccion_sin_alcance_con_cobertura_se_reintenta(tmp_path):
    falso = Falso(respuestas={"redaccion": [(INFORME, {})]})  # Primero sin la sección de alcance
    inv = _investigar_con(_con_excepciones(falso, {"tickets": [_api(401)]}), tmp_path)
    redaccion = falso.de("redaccion")
    assert len(redaccion) == 2 and "Alcance de esta investigación" in redaccion[1]["texto"]
    assert inv.informe == INFORME_CON_ALCANCE


def test_gather_no_pierde_los_pasos_que_terminaron(tmp_path, monkeypatch):
    """Un paso que se rompe por un error del código (no de la API) no se lleva a los otros dos."""
    original = coord.validar

    def roto(subagente, texto, **kw):
        if subagente == "tickets":
            raise RuntimeError("un error del código")
        return original(subagente, texto, **kw)

    monkeypatch.setattr(coord, "validar", roto)
    inv = _investigar_con(Falso(), tmp_path)
    tickets = next(p for p in inv.pasos if p.clave == "tickets")
    assert tickets.estado == "fallo" and tickets.falla["tipo"] == "interno" and "RuntimeError" in tickets.falla["mensaje"]
    for clave, carpeta in (("datos·que_cambio", "01-datos-que_cambio"), ("datos·entregas", "02-datos-entregas")):
        assert next(p for p in inv.pasos if p.clave == clave).valida
        assert (tmp_path / carpeta / "salida.json").exists()
    assert any("tickets: error interno del coordinador (RuntimeError)" in c for c in inv.cobertura)
    assert inv.informe == INFORME_CON_ALCANCE
