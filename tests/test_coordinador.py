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
        return INFORME, {}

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
    assert (tmp_path / "informe.md").read_text(encoding="utf-8") == INFORME
    for numero, carpeta in enumerate(["datos-que_cambio", "datos-entregas", "tickets", "revision",
                                      "datos-verificacion-1", "sintesis", "redaccion"], start=1):
        assert (tmp_path / f"{numero:02d}-{carpeta}" / "encargo.md").exists(), carpeta


def test_el_plan_dice_las_vueltas_y_el_tope():
    plan = coord._plan(PREGUNTA, PERIODO, HOY)
    assert "datos·que_cambio" in plan and "datos·entregas" in plan and "tickets" in plan
    assert f"{coord.TOPE_INVESTIGACION_USD} USD" in plan and f"máximo de vueltas: {coord.MAX_VUELTAS}" in plan
