"""Etapa 5.6 (bitácora #88), sin API: el modelo por subagente (el experimento con Sonnet en datos) y la línea base de un
solo agente (`unico`), con el mismo trato que un paso del coordinador.
"""

import asyncio
import dataclasses
import json

import pytest

from investigacion import coordinador as coord
from investigacion import encargos as enc
from investigacion import subagentes as sub
from investigacion.probar import Corrida
from investigacion.salidas import ErrorSalidaSubagente, validar
from investigacion.unico import investigar_unico
from tests.test_coordinador import F_DATOS, HOY, PERIODO, PREGUNTA, SINTESIS, Falso, resultado_de


@pytest.fixture(autouse=True)
def _llave(monkeypatch):
    monkeypatch.setattr("config.ANTHROPIC_API_KEY", "sk-ant-prueba")


# ---- Modelo por subagente ----

def test_por_defecto_todos_con_haiku():
    assert all(sub.definicion(n).model == sub.MODELO for n in sub.SUBAGENTES)
    assert sub.opciones("datos").model == sub.MODELO


def test_opciones_cambian_el_modelo_de_una_corrida_sin_tocar_la_definicion():
    assert sub.opciones("datos", modelo=sub.MODELO_SONNET).model == sub.MODELO_SONNET
    assert sub.definicion("datos").model == sub.MODELO


def test_el_campo_modelo_del_subagente(monkeypatch):
    monkeypatch.setitem(sub.SUBAGENTES, "datos", dataclasses.replace(sub.SUBAGENTES["datos"],
                                                                     modelo=sub.MODELO_SONNET))
    assert sub.definicion("datos").model == sub.MODELO_SONNET == sub.opciones("datos").model


def test_el_coordinador_pasa_el_modelo_solo_a_datos(tmp_path):
    falso, vistos = Falso(verificaciones=[]), []

    async def correr(nombre, texto, *, tope_usd, reanudar=None, **extra):
        vistos.append((nombre, extra.get("modelo")))
        return await falso(nombre, texto, tope_usd=tope_usd, reanudar=reanudar)

    inv = asyncio.run(coord.investigar(PREGUNTA, PERIODO, correr=correr, hoy=HOY, carpeta=tmp_path,
                                       modelos={"datos": sub.MODELO_SONNET}))
    assert {m for n, m in vistos if n == "datos"} == {sub.MODELO_SONNET}
    assert {m for n, m in vistos if n != "datos"} == {None}
    resumen = json.loads((tmp_path / "resumen.json").read_text(encoding="utf-8"))
    assert resumen["modelos"]["datos"] == sub.MODELO_SONNET and resumen["modelos"]["sintesis"] == sub.MODELO
    assert resumen["tipo"] == "coordinador" and isinstance(resumen["duracion_s"], float)
    assert inv.informe


def test_el_coordinador_comprueba_solo_sus_subagentes():
    assert sub.UNICO not in sub.DEL_COORDINADOR and set(sub.DEL_COORDINADOR) | {sub.UNICO} == set(sub.SUBAGENTES)


def test_modelo_datos_en_el_comando(monkeypatch):
    llamadas = {}

    async def falso_investigar(pregunta, periodo, **kw):
        llamadas.update(kw)
        raise SystemExit(0)

    async def sin_problemas():
        return []

    monkeypatch.setattr(coord, "fecha_de_corte", lambda *a, **k: HOY)
    monkeypatch.setattr(coord, "_comprobar_todos", sin_problemas)
    monkeypatch.setattr(coord, "investigar", falso_investigar)
    with pytest.raises(SystemExit):
        coord.main(["--si", "--modelo-datos", sub.MODELO_SONNET])
    assert llamadas["modelos"] == {"datos": sub.MODELO_SONNET}


# ---- El único ----

def test_el_unico_tiene_todas_las_herramientas_y_ninguna_prohibida_del_servidor():
    assert set(sub.definicion(sub.UNICO).tools) == set(sub.HERRAMIENTAS_SERVIDOR)
    assert sub.prohibidas(sub.UNICO) == []
    assert sub.UNICO not in sub.INVESTIGADORES  # La revisión no le pide verificaciones


def test_el_encargo_del_unico_trae_lo_de_datos_tickets_y_sintesis():
    texto = enc.armar_encargo(enc.encargo_de_prueba(sub.UNICO, hoy=HOY))
    assert all(p in texto for p in enc.PRACTICAS["datos"] + enc.PRACTICAS["tickets"])
    assert all(t in texto for t in enc.ENFOQUES["datos"].values())
    assert '"causas"' in texto and '"contradicciones"' in texto and enc.SECCION_HALLAZGOS not in texto
    with pytest.raises(ValueError):
        enc.armar_encargo(dataclasses.replace(enc.encargo_de_prueba(sub.UNICO, hoy=HOY), hallazgos={"x": {}}))


def test_validar_unico_usa_sus_propias_fuentes_y_verifica_los_numeros():
    texto = json.dumps(SINTESIS)
    assert validar(sub.UNICO, texto, fuentes_vistas={F_DATOS}, resultados={F_DATOS: resultado_de(F_DATOS)})
    with pytest.raises(ErrorSalidaSubagente):  # Una fuente que no devolvió ninguna de sus consultas
        validar(sub.UNICO, texto, fuentes_vistas=set(), resultados={})
    with pytest.raises(ErrorSalidaSubagente) as e:  # El número no está en el resultado de su fuente
        validar(sub.UNICO, texto, fuentes_vistas={F_DATOS}, resultados={F_DATOS: resultado_de(F_DATOS, 13, 340)})
    assert any("no coincide" in f for f in e.value.fallas)


def test_validar_unico_exige_decir_la_herramienta_caida():
    with pytest.raises(ErrorSalidaSubagente) as e:
        validar(sub.UNICO, json.dumps(SINTESIS), fuentes_vistas={F_DATOS}, resultados={F_DATOS: resultado_de(F_DATOS)},
                errores_herramienta={"contar_tickets": {"no_disponible": 2}})
    assert any("contar_tickets" in f for f in e.value.fallas)


class FalsoUnico:
    def __init__(self, respuestas: list[str]):
        self.respuestas, self.llamadas = list(respuestas), []

    async def __call__(self, nombre, texto, *, tope_usd, reanudar=None):
        self.llamadas.append({"nombre": nombre, "texto": texto, "tope_usd": tope_usd, "reanudar": reanudar})
        return Corrida(texto_final=self.respuestas.pop(0), fuentes_vistas={F_DATOS: "consulta"}, costo_usd=0.02,
                       fin="success", resultados_vistos={F_DATOS: resultado_de(F_DATOS)},
                       sesion=f"sesion-{len(self.llamadas)}", mensajes_modelo=["m"])


def test_investigar_unico_reintenta_en_la_misma_conversacion_y_guarda(tmp_path):
    falso = FalsoUnico(['{"causas": []}', json.dumps(SINTESIS)])
    inv = asyncio.run(investigar_unico(PREGUNTA, PERIODO, correr=falso, hoy=HOY, carpeta=tmp_path, espera=0))
    assert [l["nombre"] for l in falso.llamadas] == [sub.UNICO, sub.UNICO]
    assert falso.llamadas[1]["reanudar"] == "sesion-1" and falso.llamadas[0]["tope_usd"] == coord.TOPE_INVESTIGACION_USD
    paso = inv.pasos[0]
    assert paso.estado == "valido" and paso.intentos == 2 and inv.costo_total == pytest.approx(0.04)
    assert json.loads((tmp_path / "01-unico-reintento" / "salida.json").read_text(encoding="utf-8")) == SINTESIS
    resumen = json.loads((tmp_path / "resumen.json").read_text(encoding="utf-8"))
    assert resumen["tipo"] == sub.UNICO and resumen["modelos"] == {sub.UNICO: sub.MODELO}
    assert F_DATOS in json.loads((tmp_path / "resultados.json").read_text(encoding="utf-8"))
    assert enc.SECCION_PRACTICAS in (tmp_path / "01-unico" / "encargo.md").read_text(encoding="utf-8")


def test_investigar_unico_que_falla_queda_registrado(tmp_path):
    async def falla(nombre, texto, *, tope_usd, reanudar=None):
        raise ConnectionError("sin red")

    inv = asyncio.run(investigar_unico(PREGUNTA, PERIODO, correr=falla, hoy=HOY, carpeta=tmp_path, espera=0))
    assert inv.pasos[0].estado == "fallo" and len(inv.pasos[0].fallas_api) == 2  # Transitoria: un reintento
    assert any(c.startswith("unico: falló") for c in inv.cobertura)
    assert (tmp_path / "resumen.json").exists()


def test_el_corrector_califica_el_unico_como_la_sintesis(tmp_path):
    """La carpeta que deja investigar_unico la lee el corrector (sin resultados reales: solo la forma)."""
    from evals import investigacion as ev
    falso = FalsoUnico([json.dumps(SINTESIS)])
    carpeta = tmp_path / "2026-12-23_000000-unico"
    asyncio.run(investigar_unico(PREGUNTA, PERIODO, correr=falso, hoy=HOY, carpeta=carpeta, espera=0))
    cal = ev.calificar_corrida(carpeta)
    assert cal.calificable and cal.configuracion == "unico" and cal.criterios
    # Su única causa cita una consulta sin segmento concreto: es la trampa (la tienda entera), no una causa falsa
    assert cal.criterios["trampa"]["estado"] == ev.NO_CUMPLE
    assert cal.criterios["sin_causas_falsas"]["estado"] == ev.CUMPLE
