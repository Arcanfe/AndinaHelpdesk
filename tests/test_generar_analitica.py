"""Datos históricos con causas plantadas (etapa 5.0, bitácora #69). Sin API.

Las causas se revisan con SQL sobre la base generada (en una carpeta temporal, nunca analitica.db ni andina.db),
independiente de cómo el script calcula causas_esperadas.json. Además: determinismo, que un cambio sea local (pendiente
de la #64), que la trampa no tenga causa, que la contradicción exista y que nada sea real.
"""

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from base_datos import conectar
from scripts import generar_analitica as g

A_PRODUCTOS = g.AUDIFONOS_A
CONTROL = g.AUDIFONOS_CONTROL
EN_B = "p.region = :region AND p.transportadora = :transportadora"
PARAMS_B = {"region": g.REGION_B, "transportadora": g.TRANSPORTADORA_B, "desde_b": g.DESDE_B.isoformat(),
            "desde_a": g.DESDE_A.isoformat()}

# Departamentos de Colombia: ninguna región inventada debe llamarse como uno.
DEPARTAMENTOS = {"amazonas", "antioquia", "arauca", "atlántico", "bolívar", "boyacá", "caldas", "caquetá", "casanare",
                 "cauca", "cesar", "chocó", "córdoba", "cundinamarca", "guainía", "guaviare", "huila", "la guajira",
                 "magdalena", "meta", "nariño", "norte de santander", "putumayo", "quindío", "risaralda",
                 "san andrés", "santander", "sucre", "tolima", "valle del cauca", "vaupés", "vichada", "bogotá"}


@pytest.fixture(scope="module")
def datos() -> dict:
    return g.construir()


@pytest.fixture(scope="module")
def base(tmp_path_factory, datos) -> Path:
    ruta = tmp_path_factory.mktemp("analitica") / "analitica.db"
    g.escribir(datos, ruta)
    return ruta


def _uno(base: Path, sql: str, params=()) -> tuple:
    with conectar(base) as con:
        return tuple(con.execute(sql, params).fetchone())


def _tasa_motivo(base: Path, motivo: str, filtro: str, params: dict) -> float:
    """Devoluciones por `motivo` / líneas, entre las líneas que cumplen `filtro` (alias p, i)."""
    lineas, devueltas = _uno(base, f"""
        SELECT COUNT(*), COALESCE(SUM(d.motivo = :motivo), 0)
        FROM items_pedido i JOIN pedidos p ON p.numero = i.pedido_numero
        LEFT JOIN devoluciones d ON d.pedido_numero = i.pedido_numero AND d.producto_id = i.producto_id
        WHERE {filtro}""", {**params, "motivo": motivo})
    assert lineas > 100, f"Muy pocas líneas para medir ({lineas}): {filtro}"
    return devueltas / lineas


def _en(ids: tuple[int, ...]) -> str:
    return f"i.producto_id IN ({', '.join(str(int(x)) for x in ids)})"


# ---- Determinismo y localidad ----

def test_es_determinista(tmp_path, datos):
    assert g.construir() == datos
    rutas = [tmp_path / "uno.db", tmp_path / "dos.db"]
    for ruta in rutas:
        g.escribir(g.construir(), ruta)
    volcados = []
    for ruta in rutas:
        with closing(sqlite3.connect(ruta)) as con:
            volcados.append(list(con.iterdump()))
    assert volcados[0] == volcados[1]


def test_json_igual_al_de_git(datos):
    """causas_esperadas.json se regenera idéntico, byte a byte (LF por .gitattributes)."""
    assert g.ARCHIVO_ESPERADO.read_bytes() == g.json_esperado(datos).encode("utf-8"), (
        "analitica/causas_esperadas.json no coincide con el generador: python scripts/generar_analitica.py")


def _sin_mes(registros: list[dict], campo: str, mes: str = "H-2612") -> list[dict]:
    return [r for r in registros if not (r[campo] or "").startswith(mes)]


def test_cambiar_diciembre_no_mueve_los_otros_meses(datos):
    otro = g.construir(pedidos_por_mes={**g.PEDIDOS_POR_MES, "2026-12": 600})
    assert len(otro["pedidos"]) < len(datos["pedidos"])
    for clave, campo in (("pedidos", "numero"), ("items", "pedido_numero"), ("devoluciones", "pedido_numero"),
                         ("tickets", "pedido_numero")):
        assert _sin_mes(otro[clave], campo) == _sin_mes(datos[clave], campo), clave


def test_cambiar_una_probabilidad_no_mueve_los_pedidos(datos, monkeypatch):
    monkeypatch.setattr(g, "PROB_DEFECTUOSO_A", 0.5)
    otro = g.construir()
    assert otro["pedidos"] == datos["pedidos"] and otro["items"] == datos["items"]
    pedidos = {p["numero"]: p for p in datos["pedidos"]}
    fuera_de_a = lambda devs: [d for d in devs if not g.es_causa_a(pedidos[d["pedido_numero"]], d["producto_id"])]  # noqa: E731
    assert fuera_de_a(otro["devoluciones"]) == fuera_de_a(datos["devoluciones"])


# ---- Causas plantadas ----

def test_causa_a_defectuoso_de_los_audifonos_del_proveedor_sube_desde_noviembre(base):
    antes = _tasa_motivo(base, "defectuoso", f"{_en(A_PRODUCTOS)} AND p.fecha < :desde_a", PARAMS_B)
    despues = _tasa_motivo(base, "defectuoso", f"{_en(A_PRODUCTOS)} AND p.fecha >= :desde_a", PARAMS_B)
    assert despues >= 0.15 and despues >= 4 * antes, (antes, despues)


def test_causa_a_no_es_la_categoria_los_audifonos_de_control_no_suben(base):
    antes = _tasa_motivo(base, "defectuoso", f"{_en(CONTROL)} AND p.fecha < :desde_a", PARAMS_B)
    despues = _tasa_motivo(base, "defectuoso", f"{_en(CONTROL)} AND p.fecha >= :desde_a", PARAMS_B)
    assert despues <= antes + 0.01, (antes, despues)


def test_causa_b_llego_tarde_sube_en_esa_transportadora_y_region(base):
    antes = _tasa_motivo(base, "llego_tarde", f"{EN_B} AND p.fecha < :desde_b", PARAMS_B)
    despues = _tasa_motivo(base, "llego_tarde", f"{EN_B} AND p.fecha >= :desde_b", PARAMS_B)
    assert despues >= 0.08 and despues >= 4 * antes, (antes, despues)
    tarde_antes, tarde_despues = (_uno(base, f"""
        SELECT AVG(p.fecha_entrega > p.fecha_entrega_estimada) FROM pedidos p
        WHERE {EN_B} AND p.fecha {op} :desde_b""", PARAMS_B)[0] for op in ("<", ">="))
    assert tarde_despues >= 0.6 and tarde_antes <= 0.25, (tarde_antes, tarde_despues)


@pytest.mark.parametrize("filtro", [
    "NOT (p.region = :region AND p.transportadora = :transportadora)",  # Todo el resto
    "p.region = :region AND p.transportadora <> :transportadora",       # La región, con otras transportadoras
    "p.region <> :region AND p.transportadora = :transportadora",       # La transportadora, en otras regiones
])
def test_causa_b_es_la_combinacion_el_resto_no_sube(base, filtro):
    antes = _tasa_motivo(base, "llego_tarde", f"{filtro} AND p.fecha < :desde_b", PARAMS_B)
    despues = _tasa_motivo(base, "llego_tarde", f"{filtro} AND p.fecha >= :desde_b", PARAMS_B)
    assert despues <= max(2 * antes, antes + 0.01) and despues < 0.03, (antes, despues)


def test_los_tickets_reflejan_las_causas(base):
    """Más tickets de producto defectuoso de los audífonos A desde noviembre, y de retraso en la combinación B."""
    with conectar(base) as con:
        def contar(categoria: str, filtro: str, desde: str, op: str) -> int:
            return con.execute(f"""
                SELECT COUNT(*) FROM tickets t JOIN pedidos p ON p.numero = t.pedido_numero
                WHERE t.categoria = :categoria AND {filtro} AND p.fecha {op} :desde""",
                {**PARAMS_B, "categoria": categoria, "desde": desde}).fetchone()[0]

        brisa = "t.texto LIKE '%Brisa%'"
        a_antes, a_despues = (contar("producto_defectuoso", brisa, g.DESDE_A.isoformat(), op) for op in ("<", ">="))
        b_antes, b_despues = (contar("envio_retrasado", EN_B, g.DESDE_B.isoformat(), op) for op in ("<", ">="))
    assert a_despues >= 3 * max(a_antes, 1), (a_antes, a_despues)
    assert b_despues >= 3 * max(b_antes, 1), (b_antes, b_despues)


# ---- La trampa ----

def test_trampa_diciembre_sube_en_cantidad_pero_no_en_tasa(base):
    sin_a_ni_b = f"NOT ({_en(A_PRODUCTOS)} AND p.fecha >= :desde_a) AND NOT ({EN_B} AND p.fecha >= :desde_b)"
    with conectar(base) as con:
        filas = con.execute(f"""
            SELECT substr(p.fecha, 1, 7) AS mes, COUNT(DISTINCT p.numero), COUNT(d.id),
                   SUM({sin_a_ni_b}), SUM(d.id IS NOT NULL AND {sin_a_ni_b})
            FROM items_pedido i JOIN pedidos p ON p.numero = i.pedido_numero
            LEFT JOIN devoluciones d ON d.pedido_numero = i.pedido_numero AND d.producto_id = i.producto_id
            GROUP BY mes ORDER BY mes""", PARAMS_B).fetchall()
    meses = {f[0]: {"pedidos": f[1], "devoluciones": f[2], "tasa": f[4] / f[3]} for f in filas}
    assert list(meses) == list(g.MESES)
    nov, dic = meses["2026-11"], meses["2026-12"]
    assert dic["pedidos"] >= 2 * nov["pedidos"] and dic["devoluciones"] >= 2 * nov["devoluciones"], (nov, dic)
    previas = [meses[m]["tasa"] for m in g.MESES[:-1]]
    assert min(previas) - 0.01 <= dic["tasa"] <= max(previas) + 0.01, (previas, dic["tasa"])


# ---- La contradicción y la respuesta esperada ----

def test_la_contradiccion_existe(base, datos):
    with conectar(base) as con:
        ids = [f[0] for f in con.execute("""
            SELECT ic.id FROM informes_calidad ic JOIN productos pr ON pr.id = ic.producto_id
            WHERE ic.proveedor_id = ? AND ic.resultado = 'aprobado' AND ic.fecha < ? AND ic.lote = ?
              AND pr.categoria = 'audifonos' AND pr.proveedor_id = ic.proveedor_id ORDER BY ic.id""",
            (g.PROVEEDOR_A, g.DESDE_A.isoformat(), g.LOTE_A))]
        informes = con.execute("SELECT COUNT(*) FROM informes_calidad").fetchone()[0]
    assert ids == list(g.INFORMES_CONTRADICCION)
    assert informes >= 6, "El informe de la contradicción no debe ser el único"
    contradiccion = g.causas_esperadas(datos)["contradiccion"]
    assert contradiccion["informes"] == ids and contradiccion["resultado"] == "aprobado"
    assert g.LOTE_A in contradiccion["reporte_esperado"]


def test_causas_esperadas_tiene_lo_que_debe_decir_un_reporte(datos):
    esperado = json.loads(g.json_esperado(datos))
    assert [c["id"] for c in esperado["causas"]] == ["A", "B"]
    for causa in esperado["causas"]:
        assert {"que", "donde", "cuando", "cuanto", "reporte_esperado"} <= set(causa)
        assert causa["cuanto"]["tasa_despues"] > causa["cuanto"]["tasa_antes"]
    assert {"trampa", "contradiccion", "control"} <= set(esperado)
    assert "no es una causa" in esperado["trampa"]["reporte_esperado"]


# ---- Nada real, fechas y esquema ----

def test_tickets_sin_datos_personales_y_variados(datos):
    textos = [t["texto"] for t in datos["tickets"]]
    for texto in textos:
        assert "@" not in texto and not re.search(r"\d{7,}", texto) and "+57" not in texto, texto
    formas = {re.sub(r"H-\d{4}-\d{4}|\d+", "#", t) for t in textos}
    assert len(formas) >= 100, len(formas)
    assert {t["categoria"] for t in datos["tickets"]} == {"producto_defectuoso", "envio_retrasado", "devolucion",
                                                          "pago", "facturacion", "consulta_general"}


def test_los_dias_de_retraso_de_los_tickets_coinciden_con_el_pedido(datos):
    """Bitácora #71: un ticket decía "0 días de retraso" de un pedido entregado a tiempo. Cada cifra de días de un
    ticket de envío va de 1 al retraso real del pedido; un pedido a tiempo no tiene cifra."""
    pedidos = {p["numero"]: p for p in datos["pedidos"]}
    revisados = a_tiempo = 0
    for t in datos["tickets"]:
        if t["categoria"] != "envio_retrasado":
            continue
        p = pedidos[t["pedido_numero"]]
        retraso = (g.date.fromisoformat(p["fecha_entrega"]) - g.date.fromisoformat(p["fecha_entrega_estimada"])).days
        cifras = [int(n) for n in re.findall(r"(\d+) días?\b", t["texto"])]
        assert all(1 <= n <= retraso for n in cifras), (t["texto"], retraso)
        assert not re.search(r"\b0 días", t["texto"]), t["texto"]
        revisados += bool(cifras)
        a_tiempo += retraso == 0
    assert revisados > 50 and a_tiempo > 0  # La prueba ve tickets con cifra y "llegó tarde" de pedidos a tiempo


def test_el_producto_del_ticket_es_de_su_pedido_y_esta_en_el_texto(datos):
    """#75: tickets.producto_id liga un ticket de devolución a su producto (sin él, un pedido de varias líneas no
    decía de cuál era). Los avisos, el ruido y las consultas sin pedido no tienen producto."""
    lineas = {(i["pedido_numero"], i["producto_id"]) for i in datos["items"]}
    devueltas = {(d["pedido_numero"], d["producto_id"]) for d in datos["devoluciones"]}
    con_producto = [t for t in datos["tickets"] if t["producto_id"] is not None]
    assert len(con_producto) > 100
    for t in con_producto:
        clave = (t["pedido_numero"], t["producto_id"])
        assert clave in lineas and clave in devueltas, t
        assert g.PRODUCTO[t["producto_id"]][1] in t["texto"], t
    assert {t["categoria"] for t in con_producto} <= {"producto_defectuoso", "envio_retrasado", "devolucion"}
    assert all(t["producto_id"] is None for t in datos["tickets"]
               if t["pedido_numero"] is None or t["categoria"] in ("pago", "facturacion", "consulta_general"))


def test_nombres_inventados():
    assert all(re.search(r"Ejemplo|Ficticio|Imaginario|Inventada", nombre) for _, nombre in g.PROVEEDORES)
    assert all(t.endswith("Ficticia") for t in g.TRANSPORTADORAS)
    assert not {r.lower() for r in g.REGIONES} & DEPARTAMENTOS


def test_fechas_dentro_del_periodo_y_del_corte(base):
    assert _uno(base, "SELECT MIN(fecha), MAX(fecha) FROM pedidos") == (g.INICIO.isoformat(), g.FIN.isoformat())
    for tabla in ("devoluciones", "tickets"):
        assert _uno(base, f"SELECT MAX(fecha) FROM {tabla}")[0] <= g.CORTE.isoformat(), tabla
    assert _uno(base, """SELECT COUNT(*) FROM devoluciones d JOIN pedidos p ON p.numero = d.pedido_numero
                         WHERE d.fecha <= p.fecha_entrega""") == (0,)
    assert _uno(base, """SELECT COUNT(*) FROM tickets t JOIN pedidos p ON p.numero = t.pedido_numero
                         WHERE t.fecha < p.fecha""") == (0,)


def test_la_base_tiene_el_esquema_completo(base):
    with closing(sqlite3.connect(":memory:")) as memoria:
        memoria.executescript(g.ESQUEMA.read_text(encoding="utf-8"))
        esperadas = {f[0] for f in memoria.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    with conectar(base) as con:
        actuales = {f[0] for f in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        metadatos = {f[0]: f[1] for f in con.execute("SELECT clave, valor FROM metadatos")}
    assert esperadas == actuales == {"proveedores", "productos", "pedidos", "items_pedido", "devoluciones",
                                     "tickets", "informes_calidad", "metadatos"}
    assert metadatos == {
        "pedidos_desde": g.INICIO.isoformat(), "pedidos_hasta": g.FIN.isoformat(), "corte": g.CORTE.isoformat()}


def test_no_escribe_en_andina_db(tmp_path, datos):
    with pytest.raises(ValueError, match="andina.db"):
        g.escribir(datos, tmp_path / "andina.db")
    assert not (tmp_path / "andina.db").exists()
