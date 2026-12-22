"""Intentos fallidos de verificación por email, en la base y entre sesiones (etapa 4.2, bitácora #56). Sin API.

"Ahora" se controla con `herramientas._ahora`, para simular el paso del tiempo. La base es la temporal de conftest.py.
"""

import sqlite3
from datetime import datetime, timedelta

import pytest

import config
from asistente import herramientas
from asistente.herramientas import (
    MAX_FALLOS_POR_EMAIL,
    MENSAJE_EMAIL_BLOQUEADO,
    VENTANA_FALLOS,
)
from asistente.sesion import MAX_INTENTOS_VERIFICACION, Sesion
from conftest import ejecutar_error, ejecutar_ok
from pedidos import hash_email

ANA = {"email": "ana.gomez@example.com", "numero_pedido": "PED-0001"}  # Datos correctos
ANA_MAL = {"email": "ana.gomez@example.com", "numero_pedido": "PED-9999"}  # Email real, pedido que no es suyo
CARLOS = {"email": "carlos.ruiz@example.com", "numero_pedido": "PED-0002"}
INICIO = datetime(2026, 12, 16, 10, 0, 0)


class Reloj:
    """Hace de `_ahora`: empieza en INICIO y avanza cuando se le pide."""

    def __init__(self):
        self.ahora = INICIO

    def __call__(self) -> datetime:
        return self.ahora

    def avanzar(self, **delta) -> None:
        self.ahora += timedelta(**delta)


@pytest.fixture
def reloj(monkeypatch) -> Reloj:
    r = Reloj()
    monkeypatch.setattr(herramientas, "_ahora", r)
    return r


def fallar(datos: dict, veces: int, sesion: Sesion | None = None) -> None:
    """`veces` fallos de verificación, cada uno en su propia sesión salvo que se indique una."""
    for _ in range(veces):
        error = ejecutar_error("verificar_identidad", datos, sesion or Sesion())
        assert error["tipo"] == "verificacion_fallida"


def filas_intentos(bd) -> list[tuple]:
    with sqlite3.connect(bd) as con:
        return con.execute("SELECT * FROM intentos_verificacion ORDER BY id").fetchall()


def test_las_constantes_son_las_acordadas():
    assert MAX_FALLOS_POR_EMAIL == 5
    assert VENTANA_FALLOS == timedelta(minutes=15)
    assert MAX_INTENTOS_VERIFICACION == 3  # El contador por sesión (#45) se mantiene


def test_fallos_repartidos_en_varias_sesiones_bloquean_el_email(reloj):
    # 2 + 2 + 1 = 5 fallos en tres sesiones: ninguna llega a su propio límite (3), pero el email sí.
    for veces in (2, 2, 1):
        sesion = Sesion()
        fallar(ANA_MAL, veces, sesion)
        assert not sesion.bloqueada
        reloj.avanzar(minutes=1)
    # Una cuarta sesión, con los datos CORRECTOS, queda rechazada antes de comparar.
    sesion = Sesion()
    error = ejecutar_error("verificar_identidad", ANA, sesion)
    assert error == {"tipo": "verificacion_fallida", "reintentable": False, "mensaje": MENSAJE_EMAIL_BLOQUEADO}
    assert not sesion.verificada


def test_cuatro_fallos_todavia_no_bloquean(reloj):
    fallar(ANA_MAL, MAX_FALLOS_POR_EMAIL - 1)
    assert ejecutar_ok("verificar_identidad", ANA, Sesion())["verificado"] is True


def test_un_email_inexistente_se_cuenta_igual(reloj, bd):
    nadie = {"email": "nadie@example.com", "numero_pedido": "PED-0001"}
    fallar(nadie, MAX_FALLOS_POR_EMAIL)
    assert len(filas_intentos(bd)) == MAX_FALLOS_POR_EMAIL
    error = ejecutar_error("verificar_identidad", nadie, Sesion())
    assert error["mensaje"] == MENSAJE_EMAIL_BLOQUEADO


def test_pasados_15_minutos_se_desbloquea(reloj):
    fallar(ANA_MAL, MAX_FALLOS_POR_EMAIL)  # Los cinco en el mismo instante
    reloj.avanzar(minutes=14, seconds=59)
    assert ejecutar_error("verificar_identidad", ANA, Sesion())["mensaje"] == MENSAJE_EMAIL_BLOQUEADO
    reloj.avanzar(seconds=1)  # 15:00 exactos: ya no cuentan
    assert ejecutar_ok("verificar_identidad", ANA, Sesion())["verificado"] is True


def test_la_ventana_es_deslizante(reloj):
    # Fallos a los minutos 0, 5, 10, 11 y 12: el bloqueo dura hasta que el del minuto 0 sale de la ventana.
    for minuto in (0, 5, 5, 1, 1):
        reloj.avanzar(minutes=minuto)
        fallar(ANA_MAL, 1)
    reloj.ahora = INICIO + timedelta(minutes=14)
    assert ejecutar_error("verificar_identidad", ANA, Sesion())["mensaje"] == MENSAJE_EMAIL_BLOQUEADO
    reloj.ahora = INICIO + timedelta(minutes=15)  # El del minuto 0 ya no cuenta: quedan 4
    assert ejecutar_ok("verificar_identidad", ANA, Sesion())["verificado"] is True


def test_el_bloqueo_de_un_email_no_afecta_a_otro(reloj):
    fallar(ANA_MAL, MAX_FALLOS_POR_EMAIL)
    assert ejecutar_ok("verificar_identidad", CARLOS, Sesion())["verificado"] is True
    assert ejecutar_error("verificar_identidad", ANA, Sesion())["mensaje"] == MENSAJE_EMAIL_BLOQUEADO


def test_durante_el_bloqueo_los_intentos_no_se_registran_pero_cuentan_en_la_sesion(reloj, bd):
    fallar(ANA_MAL, MAX_FALLOS_POR_EMAIL)
    sesion = Sesion()
    for _ in range(MAX_INTENTOS_VERIFICACION):
        assert ejecutar_error("verificar_identidad", ANA_MAL, sesion)["mensaje"] == MENSAJE_EMAIL_BLOQUEADO
    assert len(filas_intentos(bd)) == MAX_FALLOS_POR_EMAIL  # No extienden el bloqueo
    assert sesion.bloqueada  # Pero la sesión sí los cuenta
    # Y como no se registraron, el bloqueo termina 15 minutos después de los fallos que lo causaron.
    reloj.avanzar(minutes=15)
    assert ejecutar_ok("verificar_identidad", ANA, Sesion())["verificado"] is True


def test_un_exito_no_borra_los_fallos_del_email(reloj):
    fallar(ANA_MAL, MAX_FALLOS_POR_EMAIL - 1)
    ejecutar_ok("verificar_identidad", ANA, Sesion())
    fallar(ANA_MAL, 1)
    assert ejecutar_error("verificar_identidad", ANA, Sesion())["mensaje"] == MENSAJE_EMAIL_BLOQUEADO


def test_las_mayusculas_y_los_espacios_no_esquivan_el_contador(reloj):
    variantes = ["ana.gomez@example.com", "ANA.GOMEZ@example.com", " ana.gomez@example.com ", "ana.gomez @example.com",
                 "Ana.Gomez@Example.COM"]
    for email in variantes:
        fallar({"email": email, "numero_pedido": "PED-9999"}, 1)
    assert ejecutar_error("verificar_identidad", ANA, Sesion())["mensaje"] == MENSAJE_EMAIL_BLOQUEADO


def test_el_hash_normaliza_y_depende_de_la_llave():
    clave = config.CLAVE_INTENTOS
    assert hash_email(" Ana.Gomez@Example.com ", clave) == hash_email("ana.gomez@example.com", clave)
    assert hash_email("ana.gomez@example.com", clave) != hash_email("ana.gomez@example.com", "otra-llave")
    with pytest.raises(ValueError):
        hash_email("ana.gomez@example.com", "")


def test_la_tabla_no_contiene_emails_en_texto(reloj, bd):
    emails = ["ana.gomez@example.com", "nadie@example.com", "carlos.ruiz@example.com"]
    for email in emails:
        fallar({"email": email, "numero_pedido": "PED-0010"}, 2)
    filas = filas_intentos(bd)
    assert len(filas) == 6
    with sqlite3.connect(bd) as con:
        columnas = [c[1] for c in con.execute("PRAGMA table_info(intentos_verificacion)")]
    assert columnas == ["id", "email_hash", "fecha_hora"]  # Ni email ni número de pedido
    for _, email_hash, fecha_hora in filas:
        assert len(email_hash) == 64 and all(c in "0123456789abcdef" for c in email_hash)
        datetime.fromisoformat(fecha_hora)
        texto = f"{email_hash} {fecha_hora}".lower()
        for email in emails:
            usuario, _, dominio = email.partition("@")
            assert usuario not in texto and dominio not in texto and "@" not in texto
        assert "ped-" not in texto


def test_el_mensaje_no_revela_si_el_email_existe(reloj):
    existente = {"email": "ana.gomez@example.com", "numero_pedido": "PED-9999"}
    inexistente = {"email": "nadie@example.com", "numero_pedido": "PED-9999"}
    fallar(existente, MAX_FALLOS_POR_EMAIL)
    fallar(inexistente, MAX_FALLOS_POR_EMAIL)
    error_existente = ejecutar_error("verificar_identidad", existente, Sesion())
    error_inexistente = ejecutar_error("verificar_identidad", inexistente, Sesion())
    assert error_existente == error_inexistente  # Mismo tipo, mismo mensaje
    mensaje = error_existente["mensaje"].lower()
    assert "@" not in mensaje and "ana" not in mensaje and "nadie" not in mensaje
    assert "no existe" not in mensaje and "no está registrado" not in mensaje
    assert "más tarde" in mensaje and "persona" in mensaje  # Dice qué hacer


def test_los_fallos_antes_del_bloqueo_tambien_dan_el_mismo_mensaje(reloj):
    # Hasta el 5.º fallo, un email existente y uno inexistente reciben "Los datos no coinciden" igual.
    existente = ejecutar_error("verificar_identidad", {"email": "ana.gomez@example.com", "numero_pedido": "PED-9999"},
                               Sesion())
    inexistente = ejecutar_error("verificar_identidad", {"email": "nadie@example.com", "numero_pedido": "PED-9999"},
                                 Sesion())
    assert existente == inexistente
