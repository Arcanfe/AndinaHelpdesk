"""Servidor MCP de investigación, de solo lectura (etapa 5.1, bitácora #70). Sin API.

Usa una base temporal generada con scripts/generar_analitica.py (la misma semilla que analitica/causas_esperadas.json),
nunca analitica.db ni andina.db. Revisa que las herramientas den los mismos números que la respuesta correcta, que la
base no se pueda escribir, el límite de tickets, los errores de validación, la fuente, y que el servidor por stdio no
exponga nada de andina.
"""

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client

from asistente.herramientas import ErrorHerramienta
from mcp_investigacion import consultas
from mcp_server.servidor import HERRAMIENTAS_EXPUESTAS
from scripts import generar_analitica as g

RAIZ = Path(__file__).resolve().parent.parent
ESPERADO = json.loads((RAIZ / "analitica" / "causas_esperadas.json").read_text(encoding="utf-8"))
CAUSA = {c["id"]: c for c in ESPERADO["causas"]}
PREFIJO = "mcp__andina_investigacion__"

PROVEEDOR_A = dict(g.PROVEEDORES)[g.PROVEEDOR_A]
PROVEEDOR_CONTROL = dict(g.PROVEEDORES)[g.PROVEEDOR_CONTROL]
FILTRO_B = {"transportadora": g.TRANSPORTADORA_B, "region": g.REGION_B}
ANTES_A, DESDE_A = "2026-10-31", "2026-11-01"
ANTES_B, DESDE_B = "2026-10-14", "2026-10-15"
# Las causas como segmentos de `excluir` (bitácora #71): la misma definición que "sin A ni B" en causas_esperadas.json.
SEGMENTO_A = {"proveedor": PROVEEDOR_A, "categoria": "audifonos", "desde": DESDE_A}
SEGMENTO_B = {**FILTRO_B, "desde": DESDE_B}


@pytest.fixture(scope="module")
def base(tmp_path_factory) -> Path:
    ruta = tmp_path_factory.mktemp("investigacion") / "analitica.db"
    g.escribir(g.construir(), ruta)
    return ruta


def _llamar(base: Path, nombre: str, **entrada) -> dict:
    return json.loads(consultas.ejecutar(nombre, entrada, base))


def _error(base: Path, nombre: str, **entrada) -> dict:
    with pytest.raises(ErrorHerramienta) as info:
        consultas.ejecutar(nombre, entrada, base)
    return json.loads(info.value.a_json())["error"]


def _antes_despues(base, herramienta, filtros, hasta_antes, desde_despues, **extra) -> tuple[dict, dict]:
    antes = _llamar(base, herramienta, agrupar_por="mes", filtros=filtros, hasta=hasta_antes, **extra)["total"]
    despues = _llamar(base, herramienta, agrupar_por="mes", filtros=filtros, desde=desde_despues, **extra)["total"]
    return antes, despues


# ---- Los mismos números que causas_esperadas.json ----

def test_causa_a_antes_y_despues(base):
    filtros = {"proveedor": PROVEEDOR_A, "categoria": "audifonos", "motivo": "defectuoso"}
    antes, despues = _antes_despues(base, "tasa_devoluciones", filtros, ANTES_A, DESDE_A)
    c = CAUSA["A"]["cuanto"]
    assert (antes["lineas"], antes["devoluciones"], antes["tasa"]) == (
        c["lineas_antes"], c["devoluciones_antes"], c["tasa_antes"])
    assert (despues["lineas"], despues["devoluciones"], despues["tasa"]) == (
        c["lineas_despues"], c["devoluciones_despues"], c["tasa_despues"])


def test_control_antes_y_despues(base):
    filtros = {"proveedor": PROVEEDOR_CONTROL, "categoria": "audifonos", "motivo": "defectuoso"}
    antes, despues = _antes_despues(base, "tasa_devoluciones", filtros, ANTES_A, DESDE_A)
    c = ESPERADO["control"]["cuanto"]
    assert (antes["lineas"], antes["tasa"], despues["lineas"], despues["tasa"]) == (
        c["lineas_antes"], c["tasa_antes"], c["lineas_despues"], c["tasa_despues"])


def test_causa_b_llego_tarde_antes_y_despues(base):
    antes, despues = _antes_despues(base, "tasa_devoluciones", {**FILTRO_B, "motivo": "llego_tarde"}, ANTES_B,
                                    DESDE_B)
    c = CAUSA["B"]["cuanto"]
    assert (antes["lineas"], antes["devoluciones"], antes["tasa"]) == (
        c["lineas_antes"], c["devoluciones_antes"], c["tasa_antes"])
    assert (despues["lineas"], despues["devoluciones"], despues["tasa"]) == (
        c["lineas_despues"], c["devoluciones_despues"], c["tasa_despues"])


def test_causa_b_entregas_tarde_antes_y_despues(base):
    antes, despues = _antes_despues(base, "entregas_tarde", FILTRO_B, ANTES_B, DESDE_B)
    c = CAUSA["B"]["cuanto"]
    assert (antes["pedidos"], antes["tasa_tarde"]) == (c["pedidos_antes"], c["tasa_tarde_antes"])
    assert (despues["pedidos"], despues["tasa_tarde"]) == (c["pedidos_despues"], c["tasa_tarde_despues"])


def test_por_mes_igual_que_la_trampa(base):
    grupos = _llamar(base, "tasa_devoluciones", agrupar_por="mes")["grupos"]
    por_mes = ESPERADO["trampa"]["cuanto"]["por_mes"]
    assert [x["grupo"] for x in grupos] == list(por_mes)
    for x in grupos:
        m = por_mes[x["grupo"]]
        assert (x["lineas"], x["devoluciones"], x["tasa"]) == (m["lineas"], m["devoluciones"], m["tasa_general"])
    pedidos = {x["grupo"]: x["pedidos"] for x in _llamar(base, "entregas_tarde", agrupar_por="mes")["grupos"]}
    assert pedidos == {mes: m["pedidos"] for mes, m in por_mes.items()}


def test_agrupar_por_motivo_usa_las_mismas_lineas(base):
    r = _llamar(base, "tasa_devoluciones", agrupar_por="motivo")
    assert [x["grupo"] for x in r["grupos"]] == list(consultas.MOTIVOS)
    assert {x["lineas"] for x in r["grupos"]} == {r["total"]["lineas"]}
    assert sum(x["devoluciones"] for x in r["grupos"]) == r["total"]["devoluciones"]


def test_motivos_iguales_a_los_del_generador_y_el_esquema():
    assert consultas.MOTIVOS == g.MOTIVOS


def test_contradiccion_con_informes_calidad(base):
    r = _llamar(base, "informes_calidad", proveedor=PROVEEDOR_A, lote=ESPERADO["contradiccion"]["lote"])
    assert [i["id"] for i in r["informes"]] == ESPERADO["contradiccion"]["informes"]
    assert {i["resultado"] for i in r["informes"]} == {"aprobado"}
    vacio = _llamar(base, "informes_calidad", lote="NO-EXISTE")
    vacio.pop("cobertura")
    assert vacio.pop("fuente_id") == consultas.fuente_id("informes_calidad(lote='NO-EXISTE')")
    assert vacio == {"fuente": "informes_calidad(lote='NO-EXISTE')", "total": 0, "informes": []}
    assert _llamar(base, "informes_calidad")["total"] == len(g.INFORMES)


# ---- Excluir segmentos (bitácora #71) ----

def test_diciembre_sin_a_ni_b_da_la_tasa_del_json(base):
    r = _llamar(base, "tasa_devoluciones", agrupar_por="mes", desde="2026-12-01", hasta="2026-12-31",
                excluir=[SEGMENTO_A, SEGMENTO_B])
    dic = ESPERADO["trampa"]["cuanto"]["por_mes"]["2026-12"]
    assert (r["total"]["lineas"], r["total"]["devoluciones"], r["total"]["tasa"]) == (
        dic["lineas_sin_a_ni_b"], dic["devoluciones_sin_a_ni_b"], dic["tasa_sin_a_ni_b"])


def test_todos_los_meses_sin_a_ni_b_igual_que_el_json(base):
    grupos = _llamar(base, "tasa_devoluciones", agrupar_por="mes", excluir=[SEGMENTO_A, SEGMENTO_B])["grupos"]
    por_mes = ESPERADO["trampa"]["cuanto"]["por_mes"]
    assert {x["grupo"]: (x["lineas"], x["devoluciones"], x["tasa"]) for x in grupos} == {
        mes: (m["lineas_sin_a_ni_b"], m["devoluciones_sin_a_ni_b"], m["tasa_sin_a_ni_b"]) for mes, m in por_mes.items()}


def test_un_segmento_quita_la_combinacion_no_cada_dimension(base):
    todo = _llamar(base, "tasa_devoluciones", agrupar_por="mes")["total"]["lineas"]
    sin_b = _llamar(base, "tasa_devoluciones", agrupar_por="mes", excluir=[SEGMENTO_B])["total"]["lineas"]
    sin_ceiba = _llamar(base, "tasa_devoluciones", agrupar_por="mes",
                        excluir=[{"transportadora": g.TRANSPORTADORA_B}])["total"]["lineas"]
    b = CAUSA["B"]["cuanto"]["lineas_despues"]
    assert todo - sin_b == b and sin_ceiba < sin_b
    solo_b = _llamar(base, "tasa_devoluciones", agrupar_por="mes", filtros=FILTRO_B, desde=DESDE_B,
                     excluir=[SEGMENTO_B])
    assert solo_b["total"] == {"lineas": 0, "devoluciones": 0, "tasa": 0.0} and solo_b["grupos"] == []


def test_entregas_tarde_sin_b(base):
    todo = _llamar(base, "entregas_tarde", agrupar_por="mes")["total"]
    sin_b = _llamar(base, "entregas_tarde", agrupar_por="mes", excluir=[SEGMENTO_B])["total"]
    b = _llamar(base, "entregas_tarde", agrupar_por="mes", filtros=FILTRO_B, desde=DESDE_B)["total"]
    assert b["pedidos"] == CAUSA["B"]["cuanto"]["pedidos_despues"]
    assert (sin_b["pedidos"], sin_b["pedidos_tarde"]) == (todo["pedidos"] - b["pedidos"],
                                                         todo["pedidos_tarde"] - b["pedidos_tarde"])
    assert sin_b["tasa_tarde"] < todo["tasa_tarde"]


@pytest.mark.parametrize(("nombre", "excluir", "en_mensaje"), [
    ("tasa_devoluciones", {"region": "Sierra Clara"}, "lista de objetos"),
    ("tasa_devoluciones", ["Sierra Clara"], "lista de objetos"),
    ("tasa_devoluciones", [{}], "al menos una condición"),
    ("tasa_devoluciones", [{"motivo": "defectuoso"}], "el motivo no se excluye"),
    ("tasa_devoluciones", [{"color": "rojo"}], "No se puede excluir por: color"),
    ("tasa_devoluciones", [{"region": "Narnia"}], "Sierra Clara"),
    ("tasa_devoluciones", [{"region": 5}], "debe ser texto"),
    ("tasa_devoluciones", [{"desde": "01/11/2026"}], "AAAA-MM-DD"),
    ("tasa_devoluciones", [{"desde": 20261101}], "AAAA-MM-DD"),
    ("tasa_devoluciones", [{"region": "Valdeluz"}] * (consultas.MAX_EXCLUSIONES + 1), "como máximo"),
    ("entregas_tarde", [{"proveedor": PROVEEDOR_A}], "No se puede excluir por: proveedor"),
])
def test_excluir_invalido_es_validacion(base, nombre, excluir, en_mensaje):
    error = _error(base, nombre, agrupar_por="mes", excluir=excluir)
    assert error["tipo"] == "validacion" and en_mensaje in error["mensaje"], error


def test_la_fuente_dice_que_se_excluyo_sin_importar_el_orden(base):
    uno = _llamar(base, "tasa_devoluciones", agrupar_por="mes", excluir=[SEGMENTO_A, SEGMENTO_B])["fuente"]
    dos = _llamar(base, "tasa_devoluciones", agrupar_por="mes",
                  excluir=[{**SEGMENTO_B, "region": "sierra clara"}, SEGMENTO_A])["fuente"]
    assert uno == dos and "excluir=[" in uno and "'Sierra Clara'" in uno and f"'desde': '{DESDE_A}'" in uno
    assert "excluir" not in _llamar(base, "tasa_devoluciones", agrupar_por="mes", excluir=[])["fuente"]


# ---- Cobertura: hasta dónde llegan los datos (bitácora #71) ----

def test_cada_resultado_dice_hasta_donde_llegan_los_datos(base):
    esperada = {"pedidos_desde": g.INICIO.isoformat(), "pedidos_hasta": g.FIN.isoformat(),
                "corte": g.CORTE.isoformat(), "dias_del_ultimo_pedido_al_corte": (g.CORTE - g.FIN).days}
    for nombre, entrada in (("tasa_devoluciones", {"agrupar_por": "mes"}), ("entregas_tarde", {"agrupar_por": "mes"}),
                            ("buscar_tickets", {}), ("informes_calidad", {})):
        cobertura = _llamar(base, nombre, **entrada)["cobertura"]
        assert {k: cobertura[k] for k in esperada} == esperada, nombre
        assert "corte" in cobertura["nota"]
    for definicion in consultas.DEFINICIONES:
        assert "cobertura" in definicion["description"], definicion["name"]


# ---- Conteos junto a las tasas ----

@pytest.mark.parametrize(("herramienta", "agrupar", "conteos"), [
    ("tasa_devoluciones", "region", {"lineas", "devoluciones", "tasa"}),
    ("entregas_tarde", "region", {"pedidos", "pedidos_tarde", "tasa_tarde"}),
])
def test_cada_tasa_va_con_sus_conteos(base, herramienta, agrupar, conteos):
    r = _llamar(base, herramienta, agrupar_por=agrupar)
    for fila in [*r["grupos"], r["total"]]:
        assert conteos <= set(fila)


# ---- Solo lectura ----

def test_la_base_no_se_puede_escribir(base):
    with consultas.conectar_lectura(base) as con:
        with pytest.raises(sqlite3.OperationalError):
            con.execute("INSERT INTO proveedores (id, nombre) VALUES (99, 'Intruso')")
        with pytest.raises(sqlite3.OperationalError):
            con.execute("CREATE TEMP TABLE x (a)")  # query_only: tampoco lo que no toca el archivo


def test_las_herramientas_no_cambian_la_base(base):
    antes = (base.stat().st_mtime_ns, base.stat().st_size)
    _llamar(base, "tasa_devoluciones", agrupar_por="proveedor")
    _llamar(base, "entregas_tarde", agrupar_por="region")
    _llamar(base, "buscar_tickets", texto="retraso")
    _llamar(base, "informes_calidad")
    assert (base.stat().st_mtime_ns, base.stat().st_size) == antes


# ---- Límite de tickets ----

def test_el_limite_de_tickets_se_respeta(base):
    r = _llamar(base, "buscar_tickets", categoria="envio_retrasado", limite=3)
    assert r["devueltos"] == len(r["tickets"]) == 3 and r["total"] > 3
    assert len(_llamar(base, "buscar_tickets")["tickets"]) == consultas.LIMITE_POR_DEFECTO


@pytest.mark.parametrize("limite", [0, consultas.LIMITE_MAXIMO + 1, -5])
def test_limite_fuera_de_rango_es_validacion(base, limite):
    assert _error(base, "buscar_tickets", limite=limite)["tipo"] == "validacion"


def test_buscar_tickets_sin_distinguir_mayusculas_ni_tildes(base):
    assert _llamar(base, "buscar_tickets", texto="SIERRA CLARA")["total"] == \
           _llamar(base, "buscar_tickets", texto="sierra clara")["total"] > 0
    assert _llamar(base, "buscar_tickets", texto="audifonos")["total"] == \
           _llamar(base, "buscar_tickets", texto="Audífonos")["total"] > 0


# ---- Validación ----

@pytest.mark.parametrize(("nombre", "entrada", "en_mensaje"), [
    ("tasa_devoluciones", {"agrupar_por": "dia"}, "mes, proveedor"),
    ("tasa_devoluciones", {}, "Falta el parámetro 'agrupar_por'"),
    ("tasa_devoluciones", {"agrupar_por": "mes", "sql": "DROP TABLE pedidos"}, "Parámetros desconocidos: sql"),
    ("tasa_devoluciones", {"agrupar_por": "mes", "filtros": {"color": "rojo"}}, "Filtros no permitidos: color"),
    ("tasa_devoluciones", {"agrupar_por": "mes", "filtros": {"region": "Narnia"}}, "Sierra Clara"),
    ("tasa_devoluciones", {"agrupar_por": "mes", "filtros": {"motivo": "aburrido"}}, "llego_tarde"),
    ("tasa_devoluciones", {"agrupar_por": "mes", "desde": "01/11/2026"}, "AAAA-MM-DD"),
    ("tasa_devoluciones", {"agrupar_por": "mes", "desde": "2026-02-30"}, "AAAA-MM-DD"),
    ("tasa_devoluciones", {"agrupar_por": "mes", "desde": "2026-12-01", "hasta": "2026-11-01"}, "posterior"),
    ("tasa_devoluciones", {"agrupar_por": "mes", "filtros": "audifonos"}, "objeto"),
    ("entregas_tarde", {"agrupar_por": "proveedor"}, "mes, transportadora, region"),
    ("entregas_tarde", {"agrupar_por": "mes", "filtros": {"proveedor": PROVEEDOR_A}}, "Filtros no permitidos"),
    ("buscar_tickets", {"categoria": "queja"}, "envio_retrasado"),
    ("buscar_tickets", {"limite": "diez"}, "entero"),
    ("buscar_tickets", {"limite": True}, "entero"),
    ("informes_calidad", {"proveedor": "Proveedor Inventado"}, PROVEEDOR_A),
    ("ejecutar_sql", {}, "no existe"),
])
def test_parametro_invalido_es_validacion(base, nombre, entrada, en_mensaje):
    error = _error(base, nombre, **entrada)
    assert error["tipo"] == "validacion" and error["reintentable"] is False
    assert en_mensaje in error["mensaje"]


def test_filtro_sin_mayusculas_ni_tildes_se_normaliza(base):
    r = _llamar(base, "tasa_devoluciones", agrupar_por="mes", filtros={"region": "puerto ambar"})
    assert "'Puerto Ámbar'" in r["fuente"] and r["total"]["lineas"] > 0


def test_base_que_falla_es_transitorio(tmp_path):
    error = _error(tmp_path / "no_existe.db", "informes_calidad")
    assert (error["tipo"], error["reintentable"]) == ("transitorio", True)


# ---- Fuente ----

def test_cada_resultado_trae_fuente_determinista(base):
    llamadas = [("tasa_devoluciones", {"agrupar_por": "mes", "filtros": {"categoria": "audifonos"}}),
                ("entregas_tarde", {"agrupar_por": "region"}),
                ("buscar_tickets", {"texto": "retraso"}),
                ("informes_calidad", {})]
    for nombre, entrada in llamadas:
        uno, dos = _llamar(base, nombre, **entrada), _llamar(base, nombre, **entrada)
        assert uno["fuente"] == dos["fuente"] and uno["fuente"].startswith(f"{nombre}(")
    assert _llamar(base, "buscar_tickets", texto="retraso")["fuente"] == \
           "buscar_tickets(limite=20, texto='retraso')"  # Con el valor por defecto: la cita dice qué se vio
    a = _llamar(base, "tasa_devoluciones", agrupar_por="mes", desde=DESDE_A)["fuente"]
    b = _llamar(base, "tasa_devoluciones", agrupar_por="mes", desde=DESDE_B)["fuente"]
    assert a != b


# ---- Descripciones ----

@pytest.mark.parametrize("definicion", consultas.DEFINICIONES, ids=lambda d: d["name"])
def test_descripciones_claras_y_sin_pistas(definicion):
    descripcion = definicion["description"]
    assert "Devuelve" in descripcion and "fuente" in descripcion
    for pista in ("Acústica", "Ceiba", "Sierra Clara", "Brisa", "L-BR", "noviembre", "octubre", "diciembre", "%"):
        assert pista not in descripcion, f"{definicion['name']} da una pista de las causas: {pista}"
    assert definicion["input_schema"]["additionalProperties"] is False


# ---- Servidor por stdio ----

async def _sesion_stdio(ruta: Path) -> dict:
    params = StdioServerParameters(command=sys.executable, args=["-m", "mcp_investigacion"], cwd=str(RAIZ),
                                   env={"ANDINA_RUTA_ANALITICA": str(ruta)})
    async with stdio_client(params) as (lectura, escritura):
        async with ClientSession(lectura, escritura) as sesion:
            await sesion.initialize()
            herramientas = (await sesion.list_tools()).tools
            ok = await sesion.call_tool("tasa_devoluciones", {"agrupar_por": "mes"})
            mal = await sesion.call_tool("tasa_devoluciones", {"agrupar_por": "dia"})
            andina = await sesion.call_tool("procesar_reembolso", {"numero": "PED-0001", "monto": 1, "motivo": "x"})
    return {"herramientas": herramientas, "ok": ok, "mal": mal, "andina": andina}


@pytest.fixture(scope="module")
def stdio(base) -> dict:
    return asyncio.run(_sesion_stdio(base))


def test_servidor_lista_exactamente_las_5(stdio):
    assert {h.name for h in stdio["herramientas"]} == {"tasa_devoluciones", "entregas_tarde", "buscar_tickets",
                                                       "contar_tickets", "informes_calidad"}


def test_servidor_no_expone_ninguna_herramienta_de_andina(stdio):
    assert not {h.name for h in stdio["herramientas"]} & set(HERRAMIENTAS_EXPUESTAS)
    assert stdio["andina"].is_error
    assert json.loads(stdio["andina"].content[0].text)["error"]["tipo"] == "validacion"


def test_servidor_llamada_valida_e_invalida(stdio):
    assert not stdio["ok"].is_error
    assert json.loads(stdio["ok"].content[0].text)["fuente"] == "tasa_devoluciones(agrupar_por='mes')"
    assert stdio["mal"].is_error
    error = json.loads(stdio["mal"].content[0].text)["error"]
    assert error["tipo"] == "validacion" and "mes" in error["mensaje"]


def _arrancar(ruta: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "ANDINA_RUTA_ANALITICA": str(ruta), "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, "-m", "mcp_investigacion"], cwd=RAIZ, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8", timeout=60)


def test_arranque_sin_base_se_detiene(tmp_path):
    proceso = _arrancar(tmp_path / "no_existe.db")
    assert proceso.returncode == 1
    assert "generar_analitica.py" in proceso.stderr and proceso.stdout == ""


def test_arranque_con_esquema_viejo_se_detiene(tmp_path):
    ruta = tmp_path / "vieja.db"
    with sqlite3.connect(ruta) as con:
        con.execute("CREATE TABLE proveedores (id INTEGER PRIMARY KEY, nombre TEXT)")
    con.close()
    proceso = _arrancar(ruta)
    assert proceso.returncode == 1
    assert "esquema viejo" in proceso.stderr and "tabla tickets" in proceso.stderr


def test_arranque_con_una_base_sin_metadatos_se_detiene(tmp_path):
    """Una analitica.db de la 5.1 (sin la tabla metadatos, #71) no sirve: se regenera."""
    ruta = tmp_path / "sin_metadatos.db"
    g.escribir(g.construir(), ruta)
    with sqlite3.connect(ruta) as con:
        con.execute("DROP TABLE metadatos")
    con.close()
    proceso = _arrancar(ruta)
    assert proceso.returncode == 1 and "tabla metadatos" in proceso.stderr


# ---- Configuración de Claude Code ----

def test_registrado_en_mcp_json():
    servidores = json.loads((RAIZ / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert servidores["andina_investigacion"]["args"] == ["-m", "mcp_investigacion"]
    assert servidores["andina"]["args"] == ["-m", "mcp_server"]  # andina no cambia


def test_settings_permite_las_5_y_nada_mas():
    permisos = json.loads((RAIZ / ".claude" / "settings.json").read_text(encoding="utf-8"))["permissions"]
    reglas = {lista: {r.removeprefix(PREFIJO) for r in reglas if r.startswith(PREFIJO)}
              for lista, reglas in permisos.items()}
    assert reglas["allow"] == set(consultas.NOMBRES)
    assert not reglas.get("ask") and not reglas.get("deny")


# ---- fuente_id: citas cortas y estables (#74) ----

TODAS = [("tasa_devoluciones", {"agrupar_por": "mes"}), ("entregas_tarde", {"agrupar_por": "region"}),
         ("buscar_tickets", {"texto": "retraso"}), ("informes_calidad", {})]


def test_cada_resultado_trae_un_fuente_id_corto_y_derivado_de_la_fuente(base):
    for nombre, entrada in TODAS:
        r = _llamar(base, nombre, **entrada)
        assert r["fuente_id"] == consultas.fuente_id(r["fuente"])
        assert r["fuente_id"].startswith(consultas.PREFIJOS_FUENTE[nombre] + "-") and len(r["fuente_id"]) == 11
    assert set(consultas.PREFIJOS_FUENTE) == set(consultas.NOMBRES)
    assert len(set(consultas.PREFIJOS_FUENTE.values())) == len(consultas.NOMBRES)


def test_la_misma_consulta_da_el_mismo_id_en_cualquier_orden(base):
    """#74: el agente copió fuentes con las claves en otro orden. El id sale de la fuente normalizada."""
    uno = _llamar(base, "tasa_devoluciones", agrupar_por="motivo", desde="2026-10-01",
                  filtros={"region": "Sierra Clara", "transportadora": g.TRANSPORTADORA_B},
                  excluir=[{"proveedor": PROVEEDOR_A}])
    dos = _llamar(base, "tasa_devoluciones", excluir=[{"proveedor": PROVEEDOR_A.lower()}],
                  filtros={"transportadora": g.TRANSPORTADORA_B.upper(), "region": "sierra clara"},
                  desde="2026-10-01", agrupar_por="motivo")
    assert uno["fuente_id"] == dos["fuente_id"] and uno["fuente"] == dos["fuente"]
    otro = _llamar(base, "tasa_devoluciones", agrupar_por="motivo", desde="2026-10-02",
                   filtros={"region": "Sierra Clara", "transportadora": g.TRANSPORTADORA_B},
                   excluir=[{"proveedor": PROVEEDOR_A}])
    assert otro["fuente_id"] != uno["fuente_id"]


def test_el_fuente_id_no_cambia_entre_versiones():
    """Estable: un id guardado en una corrida sigue sirviendo. Si cambia el cálculo, cambian todas las citas."""
    assert consultas.fuente_id("tasa_devoluciones(agrupar_por='mes')") == \
        "TD-" + __import__("hashlib").sha256(b"tasa_devoluciones(agrupar_por='mes')").hexdigest()[:8]


# ---- contar_tickets: conteo agregado, todos los tickets (#75) ----

def _sql(base: Path, sql: str, params=()) -> list:
    with consultas.conectar_lectura(base) as con:
        return [tuple(f) for f in con.execute(sql, params)]


def test_contar_tickets_por_proveedor_igual_que_sql(base):
    r = _llamar(base, "contar_tickets", agrupar_por="proveedor", filtros={"categoria": "producto_defectuoso"},
                desde=DESDE_A)
    esperado = dict(_sql(base, """SELECT pv.nombre, COUNT(*) FROM tickets t JOIN productos pr ON pr.id = t.producto_id
        JOIN proveedores pv ON pv.id = pr.proveedor_id WHERE t.categoria = 'producto_defectuoso' AND t.fecha >= ?
        GROUP BY pv.nombre""", (DESDE_A,)))
    assert {x["grupo"]: x["tickets"] for x in r["grupos"]} == esperado
    assert max(esperado, key=esperado.get) == PROVEEDOR_A  # La causa A se ve en los tickets
    assert r["fuente_id"].startswith("CT-") and r["fuente_id"] == consultas.fuente_id(r["fuente"])
    assert "no una tasa" in r["unidad"] and r["cobertura"]["corte"] == g.CORTE.isoformat()


def test_contar_tickets_por_region_sale_del_pedido(base):
    r = _llamar(base, "contar_tickets", agrupar_por="region",
                filtros={"categoria": "envio_retrasado", "transportadora": g.TRANSPORTADORA_B}, desde=DESDE_B)
    grupos = {x["grupo"]: x["tickets"] for x in r["grupos"]}
    assert max(grupos, key=grupos.get) == g.REGION_B and grupos[g.REGION_B] > sum(grupos.values()) / 2


def test_contar_tickets_cuenta_todos_y_separa_sin_producto_y_sin_pedido(base):
    total = _sql(base, "SELECT COUNT(*) FROM tickets")[0][0]
    por_producto = _llamar(base, "contar_tickets", agrupar_por="producto")
    por_region = _llamar(base, "contar_tickets", agrupar_por="region")
    assert por_producto["total"]["tickets"] == por_region["total"]["tickets"] == total  # Todos, no una muestra
    sin_producto = {x["grupo"]: x["tickets"] for x in por_producto["grupos"]}[consultas.SIN_PRODUCTO]
    assert sin_producto == _sql(base, "SELECT COUNT(*) FROM tickets WHERE producto_id IS NULL")[0][0]
    sin_pedido = {x["grupo"]: x["tickets"] for x in por_region["grupos"]}[consultas.SIN_PEDIDO]
    assert sin_pedido == _sql(base, "SELECT COUNT(*) FROM tickets WHERE pedido_numero IS NULL")[0][0]
    por_mes = _llamar(base, "contar_tickets", agrupar_por="mes", filtros={"categoria": "Envio_Retrasado"})
    assert "'envio_retrasado'" in por_mes["fuente"]  # La categoría se normaliza


@pytest.mark.parametrize(("entrada", "en_mensaje"), [
    ({"agrupar_por": "motivo"}, "mes, categoria"),
    ({"agrupar_por": "mes", "filtros": {"categoria": "audifonos"}}, "producto_defectuoso"),
    ({"agrupar_por": "mes", "filtros": {"motivo": "defectuoso"}}, "Filtros no permitidos"),
    ({"agrupar_por": "mes", "filtros": {"region": "Narnia"}}, "Sierra Clara"),
    ({"agrupar_por": "mes", "desde": "2026-12-01", "hasta": "2026-11-01"}, "posterior"),
    ({"agrupar_por": "mes", "limite": 5}, "Parámetros desconocidos"),
])
def test_contar_tickets_invalido_es_validacion(base, entrada, en_mensaje):
    error = _error(base, "contar_tickets", **entrada)
    assert error["tipo"] == "validacion" and en_mensaje in error["mensaje"], error


# ---- Inyección de fallas (5.5, bitácora #86) ----

async def _sesion_con_falla(ruta: Path, herramienta: str) -> dict:
    params = StdioServerParameters(command=sys.executable, args=["-m", "mcp_investigacion"], cwd=str(RAIZ),
                                   env={"ANDINA_RUTA_ANALITICA": str(ruta), consultas.VARIABLE_FALLAR: herramienta})
    async with stdio_client(params) as (lectura, escritura):
        async with ClientSession(lectura, escritura) as sesion:
            await sesion.initialize()
            fallada = await sesion.call_tool(herramienta, {"agrupar_por": "mes"})
            otra = await sesion.call_tool("tasa_devoluciones", {"agrupar_por": "mes"})
    return {"fallada": fallada, "otra": otra}


def test_inyeccion_la_herramienta_devuelve_siempre_no_disponible(base):
    r = asyncio.run(_sesion_con_falla(base, "entregas_tarde"))
    assert r["fallada"].is_error
    error = json.loads(r["fallada"].content[0].text)["error"]
    assert error == {"tipo": "no_disponible", "reintentable": False,
                     "mensaje": "La herramienta no está disponible en este momento."}
    assert not r["otra"].is_error  # Las demás responden normal


def test_inyeccion_con_un_nombre_que_no_existe_no_arranca(base, monkeypatch):
    monkeypatch.setenv(consultas.VARIABLE_FALLAR, "no_existe")
    proceso = _arrancar(base)
    assert proceso.returncode == 1 and "no_existe" in proceso.stderr and proceso.stdout == ""


def test_inyeccion_se_anuncia_en_el_log(base, monkeypatch):
    monkeypatch.setenv(consultas.VARIABLE_FALLAR, "buscar_tickets")
    proceso = _arrancar(base)  # stdin cerrado: arranca, anuncia y termina
    assert "inyección de fallas activa" in proceso.stderr and "buscar_tickets" in proceso.stderr


def test_sin_la_variable_no_hay_inyeccion():
    assert consultas.herramienta_a_fallar({}) is None
    assert consultas.herramienta_a_fallar({consultas.VARIABLE_FALLAR: " "}) is None
    assert consultas.herramienta_a_fallar({consultas.VARIABLE_FALLAR: "contar_tickets"}) == "contar_tickets"
    with pytest.raises(consultas.ErrorArranqueInvestigacion):
        consultas.herramienta_a_fallar({consultas.VARIABLE_FALLAR: "procesar_reembolso"})


def test_opciones_pasa_la_variable_al_servidor(monkeypatch):
    from investigacion.subagentes import SERVIDOR, opciones
    monkeypatch.delenv(consultas.VARIABLE_FALLAR, raising=False)
    assert consultas.VARIABLE_FALLAR not in opciones("datos", "llave-falsa").mcp_servers[SERVIDOR]["env"]
    monkeypatch.setenv(consultas.VARIABLE_FALLAR, "entregas_tarde")
    assert opciones("datos", "llave-falsa").mcp_servers[SERVIDOR]["env"][consultas.VARIABLE_FALLAR] == "entregas_tarde"
