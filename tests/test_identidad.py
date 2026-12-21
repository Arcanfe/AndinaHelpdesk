"""Identidad del cliente (etapa 3.3, bitácora #45): verificación, aislamiento entre clientes y bloqueo.

Clientes sembrados que se usan (ver docs/datos-de-prueba.md):
- Ana Gómez (id 1), ana.gomez@example.com: PED-0001 y PED-0003.
- Ana Gómez (id 4), ana.gomez.r@example.com: PED-0006. Mismo nombre, otra persona.
- Carlos Ruiz (id 2), carlos.ruiz@example.com: PED-0002 y PED-0005.
"""

import pytest

from asistente import herramientas
from asistente.sesion import MAX_INTENTOS_VERIFICACION, Sesion
from conftest import ejecutar_error, ejecutar_ok, sesion_de

ANA_1 = {"email": "ana.gomez@example.com", "numero_pedido": "PED-0001"}
ANA_4 = {"email": "ana.gomez.r@example.com", "numero_pedido": "PED-0006"}

DATOS_QUE_NO_COINCIDEN = {
    "email de otro cliente": {"email": "carlos.ruiz@example.com", "numero_pedido": "PED-0001"},
    "pedido de otro cliente": {"email": "ana.gomez@example.com", "numero_pedido": "PED-0002"},
    "pedido inexistente": {"email": "ana.gomez@example.com", "numero_pedido": "PED-9999"},
    "email inexistente": {"email": "nadie@example.com", "numero_pedido": "PED-0001"},
}


def fallar_verificacion(sesion: Sesion, datos: dict) -> dict:
    return ejecutar_error("verificar_identidad", datos, sesion)


# --- Verificación ---

def test_verificacion_correcta_guarda_el_cliente_en_la_sesion():
    sesion = Sesion()
    resultado = ejecutar_ok("verificar_identidad", ANA_1, sesion)
    assert resultado["verificado"] is True
    assert resultado["nombre"] == "Ana Gómez"
    assert sesion.cliente_id == 1
    assert sesion.verificada


def test_el_email_no_distingue_mayusculas_ni_espacios():
    sesion = Sesion()
    ejecutar_ok("verificar_identidad", {"email": "  Ana.Gomez@Example.COM ", "numero_pedido": "ped-0001"}, sesion)
    assert sesion.cliente_id == 1


@pytest.mark.parametrize("datos", DATOS_QUE_NO_COINCIDEN.values(), ids=DATOS_QUE_NO_COINCIDEN.keys())
def test_verificacion_incorrecta_no_guarda_nada(datos):
    sesion = Sesion()
    error = fallar_verificacion(sesion, datos)
    assert error["tipo"] == "verificacion_fallida"
    assert error["reintentable"] is False
    assert error["mensaje"].startswith("Los datos no coinciden.")
    assert sesion.cliente_id is None
    assert sesion.intentos_fallidos == 1


def test_los_mensajes_de_fallo_no_dan_pistas():
    # Todos los fallos dicen exactamente lo mismo: no se sabe qué dato falló ni si el pedido o el email existen.
    mensajes = {nombre: fallar_verificacion(Sesion(), datos)["mensaje"] for nombre, datos in DATOS_QUE_NO_COINCIDEN.items()}
    assert len(set(mensajes.values())) == 1, mensajes
    mensaje = next(iter(mensajes.values())).lower()
    for pista in ("email incorrecto", "pedido incorrecto", "no existe", "no pertenece", "@", "ped-", "ana", "carlos"):
        assert pista not in mensaje, f"El mensaje da una pista: {pista!r}"


def test_un_fallo_no_borra_una_identidad_ya_verificada():
    sesion = sesion_de("PED-0001")
    fallar_verificacion(sesion, DATOS_QUE_NO_COINCIDEN["pedido de otro cliente"])
    assert sesion.cliente_id == 1


def test_faltan_datos_no_cuenta_como_intento():
    sesion = Sesion()
    error = ejecutar_error("verificar_identidad", {"email": "ana.gomez@example.com"}, sesion)
    assert error["mensaje"] == "Falta el dato obligatorio: 'numero_pedido'."
    assert sesion.intentos_fallidos == 0


# --- Bloqueo tras 3 intentos ---

def test_bloqueo_tras_3_intentos_fallidos():
    sesion = Sesion()
    malo = DATOS_QUE_NO_COINCIDEN["email de otro cliente"]
    assert "Intentos restantes: 2" in fallar_verificacion(sesion, malo)["mensaje"]
    assert "Intentos restantes: 1" in fallar_verificacion(sesion, malo)["mensaje"]
    assert "bloqueada" in fallar_verificacion(sesion, malo)["mensaje"]
    assert sesion.intentos_fallidos == MAX_INTENTOS_VERIFICACION

    # Con los datos correctos ya no se acepta en esta sesión.
    error = ejecutar_error("verificar_identidad", ANA_1, sesion)
    assert error["tipo"] == "verificacion_fallida"
    assert error["reintentable"] is False
    assert "bloqueada" in error["mensaje"]
    assert sesion.cliente_id is None

    # Las demás herramientas siguen pidiendo identidad, y avisan del bloqueo.
    error = ejecutar_error("buscar_pedidos", {}, sesion)
    assert error["tipo"] == "identidad_requerida"
    assert "bloqueada" in error["mensaje"]


def test_todos_los_fallos_de_verificacion_tienen_el_mismo_tipo():
    # Datos que no coinciden, el fallo que bloquea y un intento ya bloqueado: un solo tipo, no reintentable.
    sesion = Sesion()
    malo = DATOS_QUE_NO_COINCIDEN["email de otro cliente"]
    errores = [fallar_verificacion(sesion, malo) for _ in range(MAX_INTENTOS_VERIFICACION)]
    errores.append(ejecutar_error("verificar_identidad", ANA_1, sesion))
    assert {(e["tipo"], e["reintentable"]) for e in errores} == {("verificacion_fallida", False)}


def test_verificarse_con_datos_propios_no_reinicia_el_contador():
    # Ataque: intercalar verificaciones correctas (con datos propios) entre intentos con datos ajenos.
    # Si un éxito reiniciara el contador, se podrían probar datos ajenos sin fin.
    sesion = Sesion()
    ajeno = {"email": "carlos.ruiz@example.com", "numero_pedido": "PED-0001"}
    fallar_verificacion(sesion, ajeno)
    fallar_verificacion(sesion, ajeno)
    assert ejecutar_ok("verificar_identidad", ANA_1, sesion)["verificado"] is True
    assert sesion.intentos_fallidos == 2

    assert "bloqueada" in fallar_verificacion(sesion, ajeno)["mensaje"]  # 3.er fallo de la sesión
    assert sesion.bloqueada
    error = fallar_verificacion(sesion, ajeno)  # 4.º intento: ya ni se evalúa
    assert error["tipo"] == "verificacion_fallida"
    assert "bloqueada" in error["mensaje"]
    # Tampoco con los datos propios: la verificación quedó bloqueada para toda la sesión.
    assert "bloqueada" in ejecutar_error("verificar_identidad", ANA_1, sesion)["mensaje"]


def test_una_sesion_nueva_no_esta_bloqueada():
    sesion = Sesion()
    for _ in range(MAX_INTENTOS_VERIFICACION):
        fallar_verificacion(sesion, DATOS_QUE_NO_COINCIDEN["email inexistente"])
    nueva = Sesion()
    assert ejecutar_ok("verificar_identidad", ANA_1, nueva)["verificado"] is True


# --- Sin identidad verificada ---

@pytest.mark.parametrize(
    ("nombre", "datos"),
    [
        ("buscar_pedidos", {}),
        ("contar_pedidos_por_estado", {}),
        ("obtener_detalle_pedido", {"numero": "PED-0001"}),
        ("procesar_reembolso", {"numero": "PED-0001", "monto": 1000, "motivo": "Prueba"}),
    ],
)
def test_sin_verificar_responde_identidad_requerida(nombre, datos):
    error = ejecutar_error(nombre, datos, Sesion())
    assert error["tipo"] == "identidad_requerida"
    assert error["reintentable"] is False
    assert "email" in error["mensaje"] and "número" in error["mensaje"]


def test_reembolso_sin_verificar_no_registra_nada(filas_reembolsos):
    antes = filas_reembolsos()
    error = ejecutar_error("procesar_reembolso", {"numero": "PED-0001", "monto": 1000, "motivo": "Prueba"}, Sesion())
    assert error["tipo"] == "identidad_requerida"
    assert filas_reembolsos() == antes


def test_claude_no_puede_enviar_un_cliente_id():
    error = ejecutar_error("buscar_pedidos", {"cliente_id": 4}, sesion_de("PED-0001"))
    assert error["tipo"] == "validacion"
    assert error["mensaje"].startswith("Dato desconocido: 'cliente_id'.")


def test_toda_herramienta_salvo_verificar_y_escalar_exige_identidad():
    # Una herramienta nueva queda protegida por defecto: solo las de _SIN_IDENTIDAD se libran.
    # escalar_a_humano se libra desde la etapa 3.5 (bitácora #49): sin identidad no toca la base (test_escalado.py).
    assert herramientas._SIN_IDENTIDAD == {"verificar_identidad", "escalar_a_humano"}


# --- Aislamiento entre clientes: las dos Ana Gómez ---

def numeros(resultado: dict) -> set[str]:
    return {p["numero"] for p in resultado["pedidos"]}


def test_cada_ana_gomez_ve_solo_sus_pedidos():
    ana_1, ana_4 = Sesion(), Sesion()
    ejecutar_ok("verificar_identidad", ANA_1, ana_1)
    ejecutar_ok("verificar_identidad", ANA_4, ana_4)
    assert (ana_1.cliente_id, ana_4.cliente_id) == (1, 4)

    assert numeros(ejecutar_ok("buscar_pedidos", {}, ana_1)) == {"PED-0001", "PED-0003"}
    assert numeros(ejecutar_ok("buscar_pedidos", {}, ana_4)) == {"PED-0006"}
    assert ejecutar_ok("contar_pedidos_por_estado", {}, ana_1)["total"] == 2
    assert ejecutar_ok("contar_pedidos_por_estado", {}, ana_4)["total"] == 1


@pytest.mark.parametrize(("sesion_pedido", "ajeno"), [("PED-0001", "PED-0006"), ("PED-0006", "PED-0001")])
def test_el_pedido_de_la_otra_ana_responde_no_encontrado(sesion_pedido, ajeno):
    sesion = sesion_de(sesion_pedido)
    error_ajeno = ejecutar_error("obtener_detalle_pedido", {"numero": ajeno}, sesion)
    error_inexistente = ejecutar_error("obtener_detalle_pedido", {"numero": "PED-9999"}, sesion)
    assert error_ajeno["tipo"] == "no_encontrado"
    # Igual que uno inexistente: no confirma que el pedido exista.
    assert error_ajeno["mensaje"] == error_inexistente["mensaje"].replace("PED-9999", ajeno)


def test_reembolso_sobre_pedido_de_otro_cliente_responde_no_encontrado(filas_reembolsos):
    antes = filas_reembolsos()
    # Carlos (PED-0002) intenta reembolsar PED-0001, de Ana: entregado y dentro del plazo.
    error = ejecutar_error(
        "procesar_reembolso", {"numero": "PED-0001", "monto": 1000, "motivo": "Prueba"}, sesion_de("PED-0002")
    )
    assert error == {
        "tipo": "no_encontrado",
        "reintentable": False,
        "mensaje": "No existe un pedido con número 'PED-0001'.",
    }
    assert filas_reembolsos() == antes


def test_verificar_como_otro_cliente_cambia_la_identidad():
    sesion = sesion_de("PED-0001")
    ejecutar_ok("verificar_identidad", ANA_4, sesion)
    assert numeros(ejecutar_ok("buscar_pedidos", {}, sesion)) == {"PED-0006"}
