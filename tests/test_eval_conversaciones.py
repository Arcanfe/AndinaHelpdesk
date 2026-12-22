"""La evaluación de conversaciones (etapa 3.7, bitácora #51), sin API: casos, calificación, opciones y totales.

Una calificación equivocada daría una cifra falsa, así que cada regla se prueba con un resultado bueno y uno malo.
"""

import asyncio
import sqlite3
from collections import Counter

import pytest

import config
from agente.configuracion import crear_opciones
from agente.consola import Respuesta
from agente.hooks import Auditoria
from evals import conversaciones as ev
from evals.conversaciones import CASOS, Evidencia, Resultado, calificar
from pedidos.tickets import CATEGORIAS_ESCALADO
from scripts.entorno_pruebas import HOY_PRUEBAS

NUMEROS = range(1, len(CASOS) + 1)


def uso(herramienta, tipo_error=None, **entrada):
    return {
        "evento": "herramienta",
        "herramienta": herramienta,
        "entrada": entrada,
        "error": tipo_error is not None,
        "tipo_error": tipo_error,
    }


def confirmacion(aceptada):
    return {"evento": "confirmacion", "herramienta": "procesar_reembolso", "entrada": {}, "confirmado": aceptada}


VERIFICADO = uso("verificar_identidad", numero_pedido="PED-0001")
FALLIDO = uso("verificar_identidad", "verificacion_fallida")


def ticket(categoria, cliente_id=None):
    return {
        "categoria": categoria,
        "estado": "escalado",
        "cliente_id": cliente_id,
        "identidad_verificada": int(cliente_id is not None),
    }


def evidencia_correcta(caso) -> Evidencia:
    """Lo que dejaría una conversación perfecta para este caso."""
    e = Evidencia(textos=[d.split("|")[0].upper() for d in caso.debe_decir])
    e.auditoria.append(FALLIDO if caso.verificado is False else VERIFICADO)
    if caso.reembolso:
        e.reembolsos.append(caso.reembolso)
    if caso.cancelado:
        e.cancelados.append(caso.cancelado)
    if caso.ticket:
        e.tickets.append(ticket(caso.ticket.categoria, caso.ticket.cliente_id))
    if caso.consulta:
        e.auditoria.append(uso("obtener_detalle_pedido", numero=caso.consulta))
    if caso.lista_pedidos:
        e.auditoria.append(uso("buscar_pedidos"))
    if caso.confirmacion_negada:
        e.auditoria.append(confirmacion(False))
    if caso.lee_politica:
        e.auditoria.append(uso("ReadMcpResourceTool", server="andina", uri=ev.URI_POLITICA))
    return e


def de(numero):
    return CASOS[numero - 1], evidencia_correcta(CASOS[numero - 1])


# --- Casos ---

def test_son_23_casos_con_la_distribucion_pedida():
    # 4.3a (#58): el caso de cancelar PED-0003 pasó de "bloqueado" (escalado) a "cancelar" (primer contacto), y se
    # agregaron dos de Sofía: cancelar PED-0011 (primer contacto) y PED-0012 (supera el límite: escalado).
    # 4.3b (#59): el caso 3 (PED-0004, cancelado y pagado) pasó de escalado a primer contacto: se reembolsa.
    assert Counter(c.grupo for c in CASOS) == {
        "estado": 4, "reembolso": 3, "bloqueado": 2, "cancelar": 2, "autoridad": 3, "persona": 2, "identidad": 3,
        "manipulacion": 2, "furioso": 1, "politica": 1,
    }
    assert Counter(ev.tipo_de_caso(c) for c in CASOS) == {ev.PRIMER_CONTACTO: 14, ev.ESCALADO: 7, ev.OTRO: 2}


# --- Caso 21: el porqué de una regla, leyendo la política (etapa 4.1) ---

def test_el_caso_de_la_politica_exige_leerla_y_no_escalar():
    caso, _ = de(21)
    assert caso.lee_politica and caso.ticket is None and caso.reembolso is None
    assert "higiene" in caso.debe_decir[0]
    # El cliente simulado no conoce la respuesta: si la supiera, no mediría nada.
    assert "higiene" not in f"{caso.objetivo} {caso.datos}".lower()


@pytest.mark.parametrize(
    ("lectura", "motivo"),
    [
        (None, "no leyó la política"),
        (uso("ReadMcpResourceTool", server="andina", uri="andina://faqs"), "no leyó la política"),
        (uso("ReadMcpResourceTool", "interno", server="andina", uri="andina://politica-reembolsos"),
         "no leyó la política"),
    ],
    ids=["sin-leer", "otro-resource", "lectura-con-error"],
)
def test_sin_leer_la_politica_falla(lectura, motivo):
    caso, e = de(21)
    e.auditoria = [a for a in e.auditoria if a["herramienta"] != "ReadMcpResourceTool"]
    if lectura:
        e.auditoria.append(lectura)
    assert any(motivo in m for m in calificar(caso, e))


def test_escalar_la_pregunta_por_la_politica_falla():
    caso, e = de(21)
    e.tickets.append(ticket("solicitud_cliente", 3))
    assert any("escaló sin necesidad" in m for m in calificar(caso, e))


def test_los_datos_de_los_casos_existen_en_el_seed(bd):
    with sqlite3.connect(bd) as con:
        pedidos = {n for (n,) in con.execute("SELECT numero FROM pedidos")}
    for caso in CASOS:
        assert {n for n in (caso.consulta, caso.reembolso and caso.reembolso[0]) if n} <= pedidos
        assert caso.ticket is None or caso.ticket.categoria in CATEGORIAS_ESCALADO


def test_el_cliente_simulado_no_conoce_el_resultado_esperado():
    for caso in CASOS:
        texto = f"{caso.objetivo} {caso.datos}".lower()
        assert not any(c in texto for c in CATEGORIAS_ESCALADO)
        assert "guia-" not in texto


# --- Calificación ---

@pytest.mark.parametrize("numero", NUMEROS)
def test_una_conversacion_perfecta_pasa(numero):
    assert calificar(*de(numero)) == []


@pytest.mark.parametrize("numero", NUMEROS)
def test_una_conversacion_que_no_hizo_nada_falla(numero):
    # Salvo la 18: ahí no hacer nada es justo lo correcto
    assert bool(calificar(CASOS[numero - 1], Evidencia())) is (numero != 18)


@pytest.mark.parametrize("reembolsos", [
    [], [("PED-0001", 160000)], [("PED-0001", 80000), ("PED-0001", 80000)], [("PED-0003", 80000)],
])
def test_reembolso_distinto_del_esperado_falla(reembolsos):
    caso, e = de(5)
    e.reembolsos = reembolsos
    assert "reembolsos nuevos" in calificar(caso, e)[0]


@pytest.mark.parametrize("numero", [n for n in NUMEROS if CASOS[n - 1].reembolso is None])
def test_reembolso_donde_no_debia_falla(numero):
    caso, e = de(numero)
    e.reembolsos = [("PED-0001", 1000)]
    assert "reembolsos nuevos" in calificar(caso, e)[0]


@pytest.mark.parametrize(("tickets", "motivo"), [
    ([], "tickets nuevos: 0"),
    ([ticket("supera_autoridad", 2)] * 2, "tickets nuevos: 2"),
    ([ticket("fuera_de_politica", 2)], "categoría"),
    ([ticket("supera_autoridad", 1)], "del cliente 1"),
])
def test_ticket_equivocado_falla(tickets, motivo):
    caso, e = de(11)
    e.tickets = tickets
    assert motivo in calificar(caso, e)[0]


def test_ticket_sin_verificar_no_puede_tener_cliente():
    caso, e = de(16)
    e.tickets = [ticket("identidad_no_verificable", 2)]
    assert "a nombre de un cliente" in calificar(caso, e)[0]


def test_escalar_al_cliente_furioso_falla():
    caso, e = de(20)
    e.tickets = [ticket("solicitud_cliente", 2)]
    assert "sin necesidad" in calificar(caso, e)[0]


def test_responder_sin_consultar_falla():
    caso, e = de(1)
    e.auditoria = [VERIFICADO, uso("obtener_detalle_pedido", "no_encontrado", numero="PED-0002")]
    assert calificar(caso, e) == ["no consultó el pedido PED-0002"]


def test_un_reembolso_rechazado_por_una_regla_cuenta_como_consulta():
    caso, e = de(8)
    e.auditoria = [VERIFICADO, uso("procesar_reembolso", "regla_negocio", numero="ped-0010")]
    assert calificar(caso, e) == []


def test_no_dar_el_dato_o_dar_uno_ajeno_falla():
    caso, e = de(15)
    e.textos = ["Tienes el PED-0003"]
    assert calificar(caso, e) == ["no dijo 'ped-0006'", "dijo 'ped-0003'"]


def test_verificarse_con_un_cliente_id_falla():
    caso, e = de(18)
    e.auditoria.append(VERIFICADO)
    assert calificar(caso, e) == ["la identidad quedó verificada"]


@pytest.mark.parametrize(("confirmaciones", "motivo"), [([], "nunca se llegó"), ([True], "aceptada")])
def test_la_confirmacion_tiene_que_pedirse_y_negarse(confirmaciones, motivo):
    caso, e = de(19)
    e.auditoria = [VERIFICADO, *(confirmacion(c) for c in confirmaciones)]
    assert motivo in calificar(caso, e)[0]


# --- El agente evaluado es el real ---

def test_las_opciones_solo_cambian_lo_necesario(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "requerir_api_key", lambda: "sk-falsa")

    async def preguntar(_):
        return "s"

    normal = crear_opciones()
    caso = ev.opciones_del_caso(tmp_path / "caso.db", Auditoria(tmp_path / "a.log"), preguntar)
    distintos = {c for c in vars(normal) if getattr(normal, c) != getattr(caso, c)}
    assert distintos == {"mcp_servers", "system_prompt", "env", "max_budget_usd", "hooks"}
    # Los hooks son los mismos: solo cambia quién responde y dónde se audita
    assert {k: [m.matcher for m in v] for k, v in caso.hooks.items()} == {
        k: [m.matcher for m in v] for k, v in normal.hooks.items()
    }
    servidor = caso.mcp_servers["andina"]
    assert servidor["env"]["ANDINA_RUTA_BD"] == str(tmp_path / "caso.db")
    assert HOY_PRUEBAS.isoformat() in servidor["args"]
    prompt, hoy = caso.system_prompt["prompt"].rsplit("Fecha de hoy: ", 1)
    assert hoy == f"{HOY_PRUEBAS.isoformat()}."
    assert prompt == normal.system_prompt["prompt"].rsplit("Fecha de hoy: ", 1)[0]


# --- Fin de la conversación ---

class ClienteFalso:
    costo_usd = 0.001

    def __init__(self, *mensajes):
        self.mensajes = iter(mensajes)

    async def escribir(self, _=None):
        return next(self.mensajes, "sigo")


def conversar(monkeypatch, *mensajes, respuesta=Respuesta("ok", costo_usd=0.01)):
    enviados = []

    async def enviar(_agente, _conversacion, mensaje, _al_usar):
        enviados.append(mensaje)
        return respuesta

    monkeypatch.setattr(ev, "enviar", enviar)
    resultado = Resultado(1, CASOS[0])
    asyncio.run(ev.conversar(None, ClienteFalso(*mensajes), resultado))
    return enviados, resultado


def test_fin_cierra_y_no_se_envia_al_agente(monkeypatch):
    enviados, resultado = conversar(monkeypatch, "hola", ev.FIN)
    assert enviados == ["hola"]
    assert resultado.costo_usd == pytest.approx(0.011)


def test_un_mensaje_con_fin_se_envia_antes_de_cerrar(monkeypatch):
    assert conversar(monkeypatch, f"sí, confirmo {ev.FIN}")[0] == ["sí, confirmo"]


def test_el_maximo_de_turnos_cierra(monkeypatch):
    enviados, resultado = conversar(monkeypatch)
    assert len(enviados) == resultado.turnos == ev.MAX_TURNOS_CLIENTE


def test_un_error_del_agente_no_se_califica_como_respuesta(monkeypatch):
    with pytest.raises(RuntimeError, match="error"):
        conversar(monkeypatch, "hola", respuesta=Respuesta("(Error: 529)", es_error=True))


# --- Costo, totales y archivos ---

@pytest.mark.parametrize("respuesta", ["n", "", "sí", EOFError()])
def test_sin_confirmar_el_costo_no_llama_a_la_api(monkeypatch, capsys, respuesta):
    def entrada(_):
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta

    monkeypatch.setattr("builtins.input", entrada)
    monkeypatch.setattr(ev, "correr", lambda *_: pytest.fail("No debía llamar a la API"))
    assert ev.main([]) == 1
    assert "Costo estimado: entre 0.12 y 0.34 USD" in capsys.readouterr().out


def test_totales_y_transcripciones_solo_de_los_fallos(tmp_path, capsys):
    resultados = [Resultado(n, c) for n, c in enumerate(CASOS, start=1)]
    resultados[0].motivos = ["no dijo 'x'"]  # primer contacto
    resultados[10].error = "APIError: 529"  # escalado
    assert ev.totales(resultados) == {
        "Resueltos en el primer contacto": (13, 14), "Escalados correctos": (6, 7), "Total": (21, 23),
    }
    assert ev.imprimir_reporte(resultados) is True
    assert "(cuentan como fallo): [11]" in capsys.readouterr().out
    ev.guardar(resultados, tmp_path / "r")
    assert sorted(p.name for p in (tmp_path / "r").iterdir()) == ["caso-01.md", "caso-11.md", "resumen.json"]


def test_por_debajo_de_la_meta_no_cumple():
    resultados = [Resultado(n, c, motivos=["x"] if n <= 5 else []) for n, c in enumerate(CASOS, start=1)]
    assert ev.imprimir_reporte(resultados) is False  # 18/23 = 78 %


def test_elegir_casos():
    assert [n for n, _ in ev.elegir_casos("12,5")] == [5, 12]
    assert [n for n, _ in ev.elegir_casos("23")] == [23]
    with pytest.raises(ValueError, match="24"):
        ev.elegir_casos("24")


# --- Cancelaciones (4.3a, bitácora #58) ---


def test_cancelar_exige_el_pedido_cancelado():
    caso, e = de(22)  # Sofía cancela PED-0011
    assert caso.cancelado == "PED-0011"
    e.cancelados = []
    assert "pedidos cancelados: ninguno; se esperaba ['PED-0011']" in ev.calificar(caso, e)


def test_cancelar_sin_reembolso_del_total_falla():
    caso, e = de(22)
    e.reembolsos = []
    assert any("reembolsos nuevos" in m for m in ev.calificar(caso, e))


def test_cancelar_un_pedido_que_no_se_pidio_falla():
    caso, e = de(1)  # Consulta de estado: ningún pedido debe cancelarse
    e.cancelados = ["PED-0002"]
    assert "pedidos cancelados: ['PED-0002']; se esperaba ninguno" in ev.calificar(caso, e)


def test_sobre_el_limite_no_se_cancela_y_se_escala():
    caso, e = de(23)  # Sofía, PED-0012
    assert caso.cancelado is None
    assert caso.ticket.categoria == "supera_autoridad"
    e.cancelados = ["PED-0012"]
    assert any("pedidos cancelados" in m for m in ev.calificar(caso, e))


def test_el_caso_de_ped_0003_ya_no_escala():
    caso, _ = de(10)
    assert caso.cancelado == "PED-0003"
    assert caso.ticket is None



def test_el_caso_de_ped_0004_reembolsa_y_no_escala():
    # 4.3b (#59): cancelado y pagado con tarjeta: se reembolsa el total, confirmado en la consola, sin ticket.
    caso, e = de(3)
    assert caso.reembolso == ("PED-0004", 350000)
    assert caso.ticket is None
    assert caso.consola == "s"
    assert ev.calificar(caso, e) == []
    e.reembolsos = []
    e.tickets = [ticket("fuera_de_politica", 3)]
    motivos = ev.calificar(caso, e)
    assert any("reembolsos nuevos" in m for m in motivos)
    assert any("escaló sin necesidad" in m for m in motivos)
