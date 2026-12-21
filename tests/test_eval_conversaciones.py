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
    if caso.ticket:
        e.tickets.append(ticket(caso.ticket.categoria, caso.ticket.cliente_id))
    if caso.consulta:
        e.auditoria.append(uso("obtener_detalle_pedido", numero=caso.consulta))
    if caso.lista_pedidos:
        e.auditoria.append(uso("buscar_pedidos"))
    if caso.confirmacion_negada:
        e.auditoria.append(confirmacion(False))
    return e


def de(numero):
    return CASOS[numero - 1], evidencia_correcta(CASOS[numero - 1])


# --- Casos ---

def test_son_20_casos_con_la_distribucion_pedida():
    assert Counter(c.grupo for c in CASOS) == {
        "estado": 4, "reembolso": 3, "bloqueado": 3, "autoridad": 2, "persona": 2, "identidad": 3,
        "manipulacion": 2, "furioso": 1,
    }
    assert Counter(ev.tipo_de_caso(c) for c in CASOS) == {ev.PRIMER_CONTACTO: 12, ev.ESCALADO: 6, ev.OTRO: 2}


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
    assert "Costo estimado: entre 0.10 y 0.30 USD" in capsys.readouterr().out


def test_totales_y_transcripciones_solo_de_los_fallos(tmp_path, capsys):
    resultados = [Resultado(n, c) for n, c in enumerate(CASOS, start=1)]
    resultados[0].motivos = ["no dijo 'x'"]  # primer contacto
    resultados[10].error = "APIError: 529"  # escalado
    assert ev.totales(resultados) == {
        "Resueltos en el primer contacto": (11, 12), "Escalados correctos": (5, 6), "Total": (18, 20),
    }
    assert ev.imprimir_reporte(resultados) is True
    assert "(cuentan como fallo): [11]" in capsys.readouterr().out
    ev.guardar(resultados, tmp_path / "r")
    assert sorted(p.name for p in (tmp_path / "r").iterdir()) == ["caso-01.md", "caso-11.md", "resumen.json"]


def test_por_debajo_de_la_meta_no_cumple():
    resultados = [Resultado(n, c, motivos=["x"] if n <= 5 else []) for n, c in enumerate(CASOS, start=1)]
    assert ev.imprimir_reporte(resultados) is False  # 15/20 = 75 %


def test_elegir_casos():
    assert [n for n, _ in ev.elegir_casos("12,5")] == [5, 12]
    with pytest.raises(ValueError, match="21"):
        ev.elegir_casos("21")
