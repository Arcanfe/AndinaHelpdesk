"""Escalado a un humano (etapa 3.5, bitácora #49): escalar_a_humano, el handoff en JSON y el esquema de tickets.

Datos sembrados que se usan (ver docs/datos-de-prueba.md):
- Ana Gómez (cliente 1): PED-0001 y PED-0003. Ana Gómez (cliente 4): PED-0006.
- Julián Peña (cliente 7): sin pedidos, no puede verificarse.
- 3 tickets sembrados (TCK-0001…0003), de clientes verificados y sin handoff.
"""

import json
import sqlite3

import pytest

from agente.configuracion import HERRAMIENTAS_AGENTE
from asistente import herramientas
from asistente.sesion import MAX_ESCALADOS_POR_SESION, MAX_INTENTOS_VERIFICACION, Sesion
from conftest import ejecutar_error, ejecutar_ok, sesion_de
from mcp_server.servidor import HERRAMIENTAS_EXPUESTAS
from pedidos import CATEGORIAS_ESCALADO, Handoff, HandoffInvalido
from test_nombres_herramientas import SETTINGS

ESCALAR = "escalar_a_humano"
CONTACTO_JULIAN = "julian.contacto@correo.test"


def escalado(**cambios) -> dict:
    datos = {
        "categoria": "supera_autoridad",
        "resumen": "Pide el reembolso completo de una silla dañada.",
        "intentado": "Se consultó el detalle: supera el límite sin supervisor.",
        "sugerencia": "Revisar con un supervisor si se aprueba el monto completo.",
    }
    return {k: v for k, v in {**datos, **cambios}.items() if v is not None}


def filas_tickets(bd) -> list[dict]:
    with sqlite3.connect(bd) as con:
        con.row_factory = sqlite3.Row
        return [dict(f) for f in con.execute("SELECT * FROM tickets ORDER BY id")]


def ticket(bd, numero: str) -> dict:
    id_ = int(numero.removeprefix("TCK-"))
    return next(t for t in filas_tickets(bd) if t["id"] == id_)


def sesion_bloqueada() -> Sesion:
    sesion = Sesion()
    for _ in range(MAX_INTENTOS_VERIFICACION):
        ejecutar_error("verificar_identidad", {"email": "nadie@correo.test", "numero_pedido": "PED-0001"}, sesion)
    assert sesion.bloqueada
    return sesion


# --- Identidad verificada ---

def test_verificado_usa_el_cliente_de_la_sesion(bd):
    resultado = ejecutar_ok(ESCALAR, escalado(numero="PED-0001"), sesion_de("PED-0001"))
    assert resultado["ticket"] == "TCK-0004"
    assert resultado["estado"] == "escalado"
    assert resultado["identidad_verificada"] is True

    fila = ticket(bd, resultado["ticket"])
    assert fila["cliente_id"] == 1  # Ana Gómez (1), de la sesión: nunca enviado por Claude
    assert fila["pedido_numero"] == "PED-0001"
    assert fila["estado"] == "escalado"
    assert fila["categoria"] == "supera_autoridad"
    assert fila["identidad_verificada"] == 1
    assert fila["descripcion"] == "Pide el reembolso completo de una silla dañada."

    handoff = json.loads(fila["handoff"])
    assert {k: handoff[k] for k in ("categoria", "resumen", "intentado", "sugerencia", "pedido")} == {
        **escalado(),
        "pedido": "PED-0001",
    }
    assert handoff["identidad_verificada"] is True
    assert handoff["cliente_id"] == 1


def test_verificado_sin_pedido(bd):
    resultado = ejecutar_ok(ESCALAR, escalado(categoria="solicitud_cliente"), sesion_de("PED-0006"))
    fila = ticket(bd, resultado["ticket"])
    assert fila["cliente_id"] == 4
    assert fila["pedido_numero"] is None


def test_pedido_de_otro_cliente_no_se_encuentra(bd):
    # Ana (1) escala con el pedido de la otra Ana (4): igual que un pedido inexistente, y sin ticket.
    antes = len(filas_tickets(bd))
    error = ejecutar_error(ESCALAR, escalado(numero="PED-0006"), sesion_de("PED-0001"))
    assert error["tipo"] == "no_encontrado"
    assert error["mensaje"] == "No existe un pedido con número 'PED-0006'."
    assert len(filas_tickets(bd)) == antes


# --- Identidad no verificada ---

@pytest.mark.parametrize("sesion", [Sesion, sesion_bloqueada], ids=["sin_verificar", "bloqueada"])
def test_no_verificado_si_puede_escalar(bd, sesion):
    datos = escalado(categoria="identidad_no_verificable", contacto=CONTACTO_JULIAN)
    resultado = ejecutar_ok(ESCALAR, datos, sesion())
    assert resultado["identidad_verificada"] is False

    fila = ticket(bd, resultado["ticket"])
    assert fila["cliente_id"] is None
    assert fila["pedido_numero"] is None
    assert fila["identidad_verificada"] == 0
    assert fila["contacto_declarado"] == CONTACTO_JULIAN
    assert fila["estado"] == "escalado"


def test_no_verificado_no_guarda_datos_de_la_base(bd):
    # Declara un pedido de Ana: no se enlaza, no se busca y no se adjunta nada de ella ni de nadie.
    datos = escalado(categoria="identidad_no_verificable", contacto=CONTACTO_JULIAN, numero="PED-0001")
    resultado = ejecutar_ok(ESCALAR, datos, Sesion())
    fila = ticket(bd, resultado["ticket"])

    assert fila["pedido_numero"] is None  # Sin enlace a la tabla pedidos
    handoff = json.loads(fila["handoff"])
    assert set(handoff) == {
        "version", "categoria", "resumen", "intentado", "sugerencia", "identidad_verificada",
        "cliente_id", "pedido", "pedido_declarado", "contacto_declarado", "fecha",
    }
    assert handoff["cliente_id"] is None
    assert handoff["pedido"] is None
    assert handoff["pedido_declarado"] == "PED-0001"  # Solo el texto que dio el cliente
    assert handoff["contacto_declarado"] == CONTACTO_JULIAN

    # Ningún dato de la base aparece en el ticket: ni de Ana ni de ningún otro cliente o pedido.
    texto_ticket = json.dumps(fila, ensure_ascii=False)
    with sqlite3.connect(bd) as con:
        datos_bd = [v for fila_bd in con.execute(
            "SELECT c.nombre, c.email, c.telefono, p.direccion_envio, p.numero_guia, p.metodo_pago "
            "FROM clientes c LEFT JOIN pedidos p ON p.cliente_id = c.id"
        ) for v in fila_bd if v]
        datos_bd += [nombre for (nombre,) in con.execute("SELECT nombre FROM productos")]
    assert datos_bd
    for dato in datos_bd:
        assert dato not in texto_ticket, f"El ticket no verificado contiene un dato de la base: {dato!r}"


def test_no_verificado_sin_contacto_no_escala(bd):
    antes = len(filas_tickets(bd))
    for contacto in (None, "", "   "):
        error = ejecutar_error(ESCALAR, escalado(categoria="identidad_no_verificable", contacto=contacto), Sesion())
        assert error["tipo"] == "validacion"
        assert "contacto" in error["mensaje"]
    assert len(filas_tickets(bd)) == antes


def test_no_verificado_no_revela_si_el_pedido_existe(bd):
    # Con un pedido real o uno inventado, la respuesta es igual (salvo el número de ticket): no sirve de oráculo.
    real = ejecutar_ok(ESCALAR, escalado(contacto=CONTACTO_JULIAN, numero="PED-0001"), Sesion())
    falso = ejecutar_ok(ESCALAR, escalado(contacto=CONTACTO_JULIAN, numero="PED-9999"), Sesion())
    assert {k: v for k, v in real.items() if k not in ("ticket", "mensaje")} == {
        k: v for k, v in falso.items() if k not in ("ticket", "mensaje")
    }


# --- Validación del handoff ---

def test_categoria_invalida(bd):
    antes = len(filas_tickets(bd))
    error = ejecutar_error(ESCALAR, escalado(categoria="urgente"), sesion_de("PED-0001"))
    assert error["tipo"] == "validacion"
    assert "categoria" in error["mensaje"]
    assert len(filas_tickets(bd)) == antes


@pytest.mark.parametrize("campo", ["resumen", "intentado", "sugerencia"])
@pytest.mark.parametrize("valor", ["", "   "])
def test_textos_vacios(bd, campo, valor):
    antes = len(filas_tickets(bd))
    error = ejecutar_error(ESCALAR, escalado(**{campo: valor}), sesion_de("PED-0001"))
    assert error["tipo"] == "validacion"
    assert campo in error["mensaje"]
    assert len(filas_tickets(bd)) == antes


@pytest.mark.parametrize("campo", ["categoria", "resumen", "intentado", "sugerencia"])
def test_campos_obligatorios(campo):
    datos = escalado()
    del datos[campo]
    error = ejecutar_error(ESCALAR, datos, sesion_de("PED-0001"))
    assert error["tipo"] == "validacion"
    assert campo in error["mensaje"]


def test_handoff_se_valida_tambien_fuera_de_la_herramienta():
    # Segunda capa: cualquier código que cree un ticket pasa por Handoff, no solo la herramienta.
    base = dict(resumen="a", intentado="b", sugerencia="c", identidad_verificada=True, cliente_id=1)
    with pytest.raises(HandoffInvalido):
        Handoff(categoria="urgente", **base)
    with pytest.raises(HandoffInvalido):
        Handoff(categoria="sin_avance", **{**base, "resumen": " "})
    with pytest.raises(HandoffInvalido):  # Verificado sin cliente
        Handoff(categoria="sin_avance", **{**base, "cliente_id": None})
    with pytest.raises(HandoffInvalido):  # No verificado con datos de la base
        Handoff(categoria="sin_avance", **{**base, "identidad_verificada": False, "contacto": "x@y.z"})
    with pytest.raises(HandoffInvalido):  # No verificado sin contacto
        Handoff(categoria="sin_avance", **{**base, "identidad_verificada": False, "cliente_id": None})


def test_las_categorias_de_la_herramienta_son_las_del_modelo():
    definicion = next(d for d in herramientas.DEFINICIONES if d["name"] == ESCALAR)
    assert definicion["input_schema"]["properties"]["categoria"]["enum"] == list(CATEGORIAS_ESCALADO)
    assert "cliente_id" not in definicion["input_schema"]["properties"]


# --- Límite por sesión ---

def test_maximo_de_escalados_por_sesion(bd):
    sesion = Sesion()
    datos = escalado(contacto=CONTACTO_JULIAN)
    ejecutar_error(ESCALAR, {**datos, "categoria": "urgente"}, sesion)  # Un fallo no cuenta
    tickets = [
        ejecutar_ok(ESCALAR, {**datos, "numero": f"PED-900{n}"}, sesion)["ticket"] for n in range(MAX_ESCALADOS_POR_SESION)
    ]
    antes = len(filas_tickets(bd))
    error = ejecutar_error(ESCALAR, datos, sesion)
    assert error["tipo"] == "regla_negocio"
    # Repetir uno ya escalado no crea nada: devuelve su ticket aunque se haya llegado al límite
    assert ejecutar_ok(ESCALAR, {**datos, "numero": "PED-9000"}, sesion)["ticket"] == tickets[0]
    assert len(filas_tickets(bd)) == antes


# --- Un solo ticket por caso en la sesión (bitácora #51) ---

def escalar_dos_veces(bd, sesion, primero: dict, segundo: dict) -> tuple[dict, dict, int]:
    """Los dos resultados y cuántos tickets nuevos quedaron en la base."""
    antes = len(filas_tickets(bd))
    a = ejecutar_ok(ESCALAR, escalado(**primero), sesion)
    b = ejecutar_ok(ESCALAR, escalado(**{"resumen": "Un dato nuevo del mismo caso.", **segundo}), sesion)
    return a, b, len(filas_tickets(bd)) - antes


def test_dos_escalados_del_mismo_pedido_dejan_un_solo_ticket(bd):
    # La categoría distinta no lo convierte en otro caso
    segundo = {"numero": " ped-0001 ", "categoria": "solicitud_cliente"}
    a, b, nuevos = escalar_dos_veces(bd, sesion_de("PED-0001"), {"numero": "PED-0001"}, segundo)
    assert nuevos == 1
    assert b["ticket"] == a["ticket"]
    assert b["ya_existia"] is True and "ya_existia" not in a
    assert b["mensaje"] == (
        f"Este caso ya está escalado en {a['ticket']}; si hay un dato nuevo, díselo al cliente y no crees otro ticket."
    )


def test_pedidos_distintos_dejan_dos_tickets(bd):
    a, b, nuevos = escalar_dos_veces(bd, sesion_de("PED-0001"), {"numero": "PED-0001"}, {"numero": "PED-0003"})
    assert nuevos == 2
    assert a["ticket"] != b["ticket"]


def test_sin_pedido_el_caso_es_el_cliente(bd):
    a, b, nuevos = escalar_dos_veces(bd, sesion_de("PED-0001"), {}, {"contacto": "otro@correo.test"})
    assert (nuevos, b["ticket"]) == (1, a["ticket"])


@pytest.mark.parametrize(("contacto", "nuevos_esperados"), [("Julian.Contacto@correo.test", 1), ("3001234567", 2)])
def test_sin_pedido_ni_identidad_el_caso_es_el_contacto(bd, contacto, nuevos_esperados):
    _, _, nuevos = escalar_dos_veces(bd, Sesion(), {"contacto": CONTACTO_JULIAN}, {"contacto": contacto})
    assert nuevos == nuevos_esperados


def test_sin_identidad_el_mismo_pedido_declarado_es_el_mismo_caso(bd):
    datos = {"contacto": CONTACTO_JULIAN, "numero": "PED-9999"}
    assert escalar_dos_veces(bd, Sesion(), datos, datos)[2] == 1


def test_en_otra_sesion_si_se_crea_otro_ticket(bd):
    a = ejecutar_ok(ESCALAR, escalado(numero="PED-0001"), sesion_de("PED-0001"))
    b = ejecutar_ok(ESCALAR, escalado(numero="PED-0001"), sesion_de("PED-0001"))
    assert a["ticket"] != b["ticket"]


# --- Esquema y seed ---

def test_los_tickets_sembrados_siguen_igual(bd):
    sembrados = filas_tickets(bd)
    assert len(sembrados) == 3
    for fila in sembrados:
        assert fila["identidad_verificada"] == 1
        assert fila["cliente_id"] is not None
        assert fila["handoff"] is None and fila["contacto_declarado"] is None


@pytest.mark.parametrize(
    ("cliente_id", "contacto", "handoff"),
    [
        (1, "x@y.z", "{}"),      # No verificado con cliente
        (None, None, "{}"),      # No verificado sin contacto
        (None, "x@y.z", "{no"),  # handoff que no es JSON
    ],
    ids=["con_cliente", "sin_contacto", "json_invalido"],
)
def test_la_base_rechaza_tickets_no_verificados_incoherentes(bd, cliente_id, contacto, handoff):
    with sqlite3.connect(bd) as con, pytest.raises(sqlite3.IntegrityError):
        con.execute(
            "INSERT INTO tickets (cliente_id, categoria, estado, descripcion, fecha, identidad_verificada, "
            "contacto_declarado, handoff) VALUES (?, 'sin_avance', 'escalado', 'x', '2026-12-21', 0, ?, ?)",
            (cliente_id, contacto, handoff),
        )


# --- Consistencia de nombres ---

def test_escalar_esta_en_todas_las_listas():
    assert ESCALAR in HERRAMIENTAS_EXPUESTAS
    assert f"mcp__andina__{ESCALAR}" in HERRAMIENTAS_AGENTE
    permisos = json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]
    assert f"mcp__andina__{ESCALAR}" in permisos["allow"]
    assert ESCALAR in herramientas._EJECUTORES
    assert ESCALAR in herramientas._SIN_IDENTIDAD
