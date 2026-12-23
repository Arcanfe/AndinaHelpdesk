"""Genera analitica.db: datos históricos inventados con causas plantadas (etapa 5.0, bitácora #69).

Uso: python scripts/generar_analitica.py [--ruta analitica.db]

BORRA la base indicada y la recrea con los datos de julio a diciembre de 2026 (corte: 2027-01-20). También reescribe
analitica/causas_esperadas.json: la respuesta correcta, con los números medidos en los datos generados. Sin API.
No toca andina.db: se niega si la ruta es esa base.

Lo plantado:
- Causa A: desde el 2026-11-01, los audífonos del proveedor A se devuelven mucho más por "defectuoso".
- Causa B: desde el 2026-10-15, la transportadora B entrega tarde en la región B, y sube "llego_tarde".
- Trampa: en diciembre las ventas suben mucho; las devoluciones también en cantidad, pero la tasa no (salvo A y B).
- Contradicción: un informe de calidad del proveedor A dice que el lote pasó las pruebas.

Determinista y local (pendiente de la #64): el catálogo no usa azar; cada mes tiene su propio generador (cuántos pedidos y
cuáles) y cada pedido los suyos (entrega, devoluciones y tickets), con semillas de texto. Cambiar diciembre no mueve julio,
y cambiar una probabilidad de devolución no mueve los pedidos. Todo es inventado: proveedores, productos,
transportadoras y regiones. Los tickets no llevan emails, teléfonos ni nombres de personas.
"""

import argparse
import calendar
import json
import random
import sqlite3
import sys
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:  # Para correrlo como python scripts/generar_analitica.py
    sys.path.insert(0, str(RAIZ))

import config  # noqa: E402

# Elegida con un criterio, no al azar (bitácora #69): con la 5000, "llego_tarde" fuera de la causa B pasaba de 2 a 26
# casos (de 0,1 % a 1,1 %) solo por azar, un patrón falso parecido a una causa. Las pruebas revisan que el ruido no
# imite las causas plantadas (control de audífonos, resto de transportadoras y la trampa).
SEMILLA = 5002
RUTA_POR_DEFECTO = RAIZ / "analitica.db"
ESQUEMA = RAIZ / "base_datos" / "esquema_analitica.sql"
ARCHIVO_ESPERADO = RAIZ / "analitica" / "causas_esperadas.json"

INICIO = date(2026, 7, 1)
FIN = date(2026, 12, 31)
CORTE = date(2027, 1, 20)  # Último día con devoluciones y tickets: diciembre alcanza a devolverse completo
MESES = ("2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12")

# Pedidos por mes (media; cada mes varía ~5 % por azar). La trampa: diciembre vende 2,5 veces más.
PEDIDOS_POR_MES = {"2026-07": 400, "2026-08": 400, "2026-09": 400, "2026-10": 400, "2026-11": 400, "2026-12": 1000}
VARIACION_PEDIDOS = 0.05

# ---- Catálogo (constante, sin azar) ----

PROVEEDOR_A = 1        # Causa A
PROVEEDOR_CONTROL = 2  # También vende audífonos; los suyos no suben
PROVEEDORES = (
    (1, "Acústica Ejemplo del Sur S.A.S."),
    (2, "Audio Ficticio Global Ltda."),
    (3, "Cómputo Imaginario S.A.S."),
    (4, "Hogar La Inventada S.A.S."),
    (5, "Accesorios Ejemplo Ltda."),
)

# (id, nombre, categoría, proveedor, precio, peso de venta)
PRODUCTOS = (
    (1, "Audífonos Brisa Pro", "audifonos", 1, 189000, 6),
    (2, "Audífonos Brisa Lite", "audifonos", 1, 119000, 6),
    (3, "Audífonos Cumbre X", "audifonos", 2, 159000, 6),
    (4, "Audífonos Cumbre Mini", "audifonos", 2, 99000, 5),
    (5, "Parlante Eco Portátil", "parlantes", 2, 229000, 4),
    (6, "Parlante Eco Torre", "parlantes", 2, 459000, 2),
    (7, "Teclado Inventa K1", "computo", 3, 139000, 5),
    (8, "Mouse Inventa M2", "computo", 3, 69000, 6),
    (9, "Monitor Inventa 24", "computo", 3, 749000, 2),
    (10, "Cable USB-C Trenzado", "accesorios", 5, 29000, 8),
    (11, "Cargador Rápido 30W", "accesorios", 5, 79000, 6),
    (12, "Funda Acolchada para Portátil", "accesorios", 5, 59000, 4),
    (13, "Lámpara de Escritorio Luz Clara", "hogar", 4, 119000, 3),
    (14, "Hervidor Eléctrico Vapor", "hogar", 4, 149000, 3),
    (15, "Ventilador de Mesa Aire Suave", "hogar", 4, 179000, 3),
)
PRODUCTO = {p[0]: p for p in PRODUCTOS}
AUDIFONOS_A = tuple(p[0] for p in PRODUCTOS if p[2] == "audifonos" and p[3] == PROVEEDOR_A)
AUDIFONOS_CONTROL = tuple(p[0] for p in PRODUCTOS if p[2] == "audifonos" and p[3] == PROVEEDOR_CONTROL)

# Regiones y transportadoras inventadas (ninguna es un departamento ni una empresa real).
REGIONES = ("Valdeluz", "Sierra Clara", "Puerto Ámbar", "Llanoalto", "Costa Serena")
TRANSPORTADORAS = ("Envíos Colibrí Ficticia", "Transportes Ceiba Ficticia", "Logística Arrayán Ficticia")
PESOS_TRANSPORTADORA = (0.35, 0.40, 0.25)

REGION_B = "Sierra Clara"
TRANSPORTADORA_B = "Transportes Ceiba Ficticia"
DESDE_A = date(2026, 11, 1)
DESDE_B = date(2026, 10, 15)

# ---- Probabilidades ----

MOTIVOS = ("defectuoso", "llego_danado", "no_es_lo_pedido", "llego_tarde", "ya_no_lo_quiere", "otro")
# Probabilidad de devolución por línea de pedido y motivo (~6 % en total). llego_tarde depende del retraso real.
PROB_BASE = {"defectuoso": 0.015, "llego_danado": 0.010, "no_es_lo_pedido": 0.008, "ya_no_lo_quiere": 0.018,
             "otro": 0.004}
PROB_TARDE_A_TIEMPO = 0.003
PROB_TARDE_POCO = 0.02    # 1-2 días tarde
PROB_TARDE_MUCHO = 0.15   # 4 o más días tarde
PROB_DEFECTUOSO_A = 0.25  # Causa A

PROB_ENTREGA_TARDE_BASE = 0.10  # 1-2 días tarde
PROB_ENTREGA_TARDE_B = 0.80     # Causa B: 4-9 días tarde

PROB_TICKET_DEVOLUCION = 0.60
PROB_AVISO_MUCHO = 0.50  # Ticket "todavía no llega" si va 4 o más días tarde
PROB_AVISO_POCO = 0.08
PROB_TICKET_RUIDO = 0.04
TICKETS_SIN_PEDIDO_POR_MES = 6
DIAS_MAX_DEVOLUCION = 18

# ---- Textos de los tickets (plantillas que se combinan) ----

NOMBRE_MES = ("", "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
              "noviembre", "diciembre")
SALUDOS = ("Hola,", "Buenos días,", "Buenas tardes,", "Hola, buen día.", "Saludos.", "")
CIERRES = ("Quedo atento.", "Gracias.", "Espero respuesta pronto.", "¿Me pueden ayudar?", "Gracias por la ayuda.", "")
SINTOMAS = {
    "audifonos": ("solo se escucha por un lado", "no cargan", "se desconectan del Bluetooth a cada rato",
                  "el sonido sale con ruido", "dejaron de funcionar a los pocos días"),
    "parlantes": ("no enciende", "suena distorsionado", "dejó de funcionar a los pocos días"),
    "computo": ("no lo reconoce el computador", "falla todo el tiempo", "dejó de funcionar a los pocos días"),
    "accesorios": ("no funciona", "se calienta demasiado", "dejó de funcionar a los pocos días"),
    "hogar": ("no prende", "se apagó a los dos días", "hace un ruido raro"),
}
CUERPOS = {
    "defectuoso": ("compré {producto} y {sintoma}.", "{producto}: {sintoma}. Quiero devolverlo.",
                   "recibí {producto} y {sintoma}, necesito la devolución."),
    "llego_danado": ("{producto} llegó con la caja rota.", "el paquete llegó golpeado y {producto} viene dañado.",
                     "me llegó {producto} roto, se ve que se golpeó en el envío."),
    "no_es_lo_pedido": ("pedí {producto} pero me llegó otra cosa.", "me enviaron algo distinto a {producto}."),
    "llego_tarde": ("{producto} llegó {dias} después de lo prometido y ya no lo necesito.",
                    "el pedido llegó con {dias} de retraso, quiero devolver {producto}.",
                    "lo necesitaba para una fecha y llegó {dias} tarde. Devuelvo {producto}."),
    "ya_no_lo_quiere": ("quiero devolver {producto}, ya no lo necesito.", "me arrepentí de comprar {producto}."),
    "otro": ("quiero devolver {producto} por un motivo personal.", "necesito devolver {producto}, cambié de planes."),
}
# "Llegó tarde" en un pedido entregado en la fecha estimada (PROB_TARDE_A_TIEMPO): tarde para el cliente, no para la
# promesa. Sin cifra de días ("0 días de retraso" contradecía el pedido, bitácora #71). Mismo número de plantillas
# que CUERPOS["llego_tarde"]: rng.choice saca los mismos números y el resto de los datos no se mueve.
CUERPOS_TARDE_A_TIEMPO = ("{producto} llegó en la fecha prometida, pero ya era tarde para lo que lo necesitaba.",
                          "el pedido llegó el día indicado, pero yo lo necesitaba antes. Quiero devolver {producto}.",
                          "lo necesitaba para una fecha anterior a la entrega. Devuelvo {producto}.")
assert len(CUERPOS_TARDE_A_TIEMPO) == len(CUERPOS["llego_tarde"])
AVISOS = ("mi pedido {numero} iba a llegar el {estimada} y todavía no llega, ya van {dias} de retraso.",
          "el pedido {numero} sigue sin llegar. La transportadora {transportadora} no da razón.",
          "vivo en {region} y el pedido {numero} lleva {dias} de retraso, ¿qué pasó?",
          "¿dónde está mi pedido {numero}? Debía llegar el {estimada}.")
RUIDO = {
    "pago": ("me cobraron dos veces el pedido {numero}.", "el pago aparece rechazado pero me descontaron el dinero.",
             "¿por qué el pago del pedido {numero} sigue pendiente?"),
    "facturacion": ("necesito la factura del pedido {numero} a nombre de mi empresa.",
                    "la factura del pedido {numero} tiene un error en la dirección."),
    "consulta_general": ("¿cómo cambio la dirección de entrega del pedido {numero}?",
                         "¿el pedido {numero} se puede recoger en un punto físico?"),
}
SIN_PEDIDO = ("¿tienen garantía extendida para los productos de cómputo?", "¿hacen envíos a otras regiones?",
              "¿cuánto se demora un envío normalmente?", "¿qué medios de pago aceptan?",
              "¿tienen descuentos para compras al por mayor?", "¿los audífonos traen estuche?")

# ---- Informes de calidad (constantes). El 7 y el 8 son la contradicción: el lote de la causa A, "aprobado". ----

LOTE_A = "L-BR-2610"
INFORMES = (
    (1, 3, 7, "2026-07-20", "L-TK-2607", "aprobado",
     "Control de calidad del lote L-TK-2607 (Teclado Inventa K1): sin fallas en una muestra de 300 unidades."),
    (2, 1, 1, "2026-08-05", "L-BR-2608", "aprobado",
     "Control de calidad del lote L-BR-2608 (Audífonos Brisa Pro): 0,4 % de falla en una muestra de 400 unidades."),
    (3, 2, 3, "2026-08-14", "L-CX-2608", "aprobado",
     "Control de calidad del lote L-CX-2608 (Audífonos Cumbre X): 0,5 % de falla en una muestra de 400 unidades."),
    (4, 4, 14, "2026-09-03", "L-HV-2609", "rechazado",
     "Control de calidad del lote L-HV-2609 (Hervidor Eléctrico Vapor): 6 % de falla en el termostato. El lote se "
     "retuvo y no se despachó."),
    (5, 5, 11, "2026-09-22", "L-CR-2609", "aprobado",
     "Control de calidad del lote L-CR-2609 (Cargador Rápido 30W): sin fallas en una muestra de 250 unidades."),
    (6, 2, 5, "2026-10-10", "L-EP-2610", "aprobado",
     "Control de calidad del lote L-EP-2610 (Parlante Eco Portátil): 0,2 % de falla en una muestra de 300 unidades."),
    (7, 1, 1, "2026-10-28", LOTE_A, "aprobado",
     f"Informe de calidad del proveedor. Lote {LOTE_A} (Audífonos Brisa Pro), producido en octubre y despachado desde "
     "noviembre: superó las pruebas de calidad, con 0,3 % de falla en una muestra de 500 unidades. Resultado: aprobado."),
    (8, 1, 2, "2026-10-28", LOTE_A, "aprobado",
     f"Informe de calidad del proveedor. Lote {LOTE_A} (Audífonos Brisa Lite), producido en octubre y despachado desde "
     "noviembre: superó las pruebas de calidad, con 0,3 % de falla en una muestra de 500 unidades. Resultado: aprobado."),
    (9, 3, 9, "2026-11-18", "L-MN-2611", "aprobado",
     "Control de calidad del lote L-MN-2611 (Monitor Inventa 24): sin fallas en una muestra de 200 unidades."),
)
INFORMES_CONTRADICCION = (7, 8)


# ---- Generación ----

def _fecha_texto(d: date) -> str:
    return f"{d.day} de {NOMBRE_MES[d.month]}"


def _dias(n: int) -> str:
    return "1 día" if n == 1 else f"{n} días"


def _mayuscula(texto: str) -> str:
    """Primera letra en mayúscula, también después de "¿"."""
    i = 1 if texto.startswith("¿") else 0
    return texto[:i] + texto[i].upper() + texto[i + 1:]


def _ticket(rng: random.Random, cuerpo: str) -> str:
    """Saludo + cuerpo + cierre, con variaciones. Tras un saludo con coma, el cuerpo sigue en minúscula."""
    saludo, cierre = rng.choice(SALUDOS), rng.choice(CIERRES)
    if not saludo.endswith(","):
        cuerpo = _mayuscula(cuerpo)
    return " ".join(t for t in (saludo, cuerpo, cierre) if t)


def es_causa_a(pedido: dict, producto_id: int) -> bool:
    return producto_id in AUDIFONOS_A and date.fromisoformat(pedido["fecha"]) >= DESDE_A


def es_causa_b(pedido: dict) -> bool:
    return (pedido["region"] == REGION_B and pedido["transportadora"] == TRANSPORTADORA_B
            and date.fromisoformat(pedido["fecha"]) >= DESDE_B)


def _pedidos_del_mes(mes: str, cantidad_media: int, semilla: int) -> tuple[list[dict], list[dict]]:
    """Pedidos e ítems de un mes, con el generador del mes: no dependen de los otros meses."""
    rng = random.Random(f"{semilla}:{mes}")
    año, num_mes = (int(x) for x in mes.split("-"))
    dias_mes = calendar.monthrange(año, num_mes)[1]
    cantidad = max(1, round(rng.gauss(cantidad_media, cantidad_media * VARIACION_PEDIDOS)))
    ids, pesos = [p[0] for p in PRODUCTOS], [p[5] for p in PRODUCTOS]
    borradores = []
    for _ in range(cantidad):
        dia = rng.randint(1, dias_mes)
        region = rng.choice(REGIONES)
        transportadora = rng.choices(TRANSPORTADORAS, PESOS_TRANSPORTADORA)[0]
        lineas = rng.choices((1, 2, 3), (0.55, 0.30, 0.15))[0]
        productos: list[int] = []
        while len(productos) < lineas:  # Sin repetir producto en el pedido
            pid = rng.choices(ids, pesos)[0]
            if pid not in productos:
                productos.append(pid)
        cantidades = [rng.choices((1, 2), (0.85, 0.15))[0] for _ in productos]
        borradores.append((dia, region, transportadora, productos, cantidades))
    borradores.sort(key=lambda b: b[0])  # Estable: a igual día, el orden en que se generaron
    pedidos, items = [], []
    for i, (dia, region, transportadora, productos, cantidades) in enumerate(borradores, start=1):
        numero = f"H-{año % 100:02d}{num_mes:02d}-{i:04d}"
        pedidos.append({"numero": numero, "fecha": date(año, num_mes, dia).isoformat(), "region": region,
                        "transportadora": transportadora})
        items += [{"pedido_numero": numero, "producto_id": pid, "cantidad": c, "precio_unitario": PRODUCTO[pid][4]}
                  for pid, c in zip(productos, cantidades)]
    return pedidos, items


def _entrega(pedido: dict, semilla: int) -> int:
    """Completa las fechas de entrega del pedido y devuelve los días de retraso."""
    rng = random.Random(f"{semilla}:{pedido['numero']}:entrega")
    plazo, u, mucho, poco = rng.randint(3, 5), rng.random(), rng.randint(4, 9), rng.randint(1, 2)
    if es_causa_b(pedido):
        tarde = mucho if u < PROB_ENTREGA_TARDE_B else (poco if u < PROB_ENTREGA_TARDE_B + 0.02 else 0)
    else:
        tarde = poco if u < PROB_ENTREGA_TARDE_BASE else 0
    estimada = date.fromisoformat(pedido["fecha"]) + timedelta(days=plazo)
    pedido["fecha_entrega_estimada"] = estimada.isoformat()
    pedido["fecha_entrega"] = (estimada + timedelta(days=tarde)).isoformat()
    return tarde


def _probabilidades(pedido: dict, producto_id: int, tarde: int) -> dict[str, float]:
    prob = dict(PROB_BASE)
    prob["llego_tarde"] = PROB_TARDE_MUCHO if tarde >= 4 else PROB_TARDE_POCO if tarde > 0 else PROB_TARDE_A_TIEMPO
    if es_causa_a(pedido, producto_id):
        prob["defectuoso"] = PROB_DEFECTUOSO_A
    return prob


def _devolucion(pedido: dict, item: dict, tarde: int, semilla: int) -> dict | None:
    """Decide si la línea se devuelve. Siempre saca los mismos números: cambiar una probabilidad no corre la secuencia."""
    rng = random.Random(f"{semilla}:{pedido['numero']}:{item['producto_id']}:devolucion")
    u, d = rng.random(), rng.random()
    prob, acumulado, motivo = _probabilidades(pedido, item["producto_id"], tarde), 0.0, None
    for m in MOTIVOS:
        acumulado += prob[m]
        if u < acumulado:
            motivo = m
            break
    if motivo is None:
        return None
    entrega = date.fromisoformat(pedido["fecha_entrega"])
    maximo = min(DIAS_MAX_DEVOLUCION, (CORTE - entrega).days)  # Nunca después del corte
    fecha = entrega + timedelta(days=1 + int(d * maximo))
    return {"pedido_numero": pedido["numero"], "producto_id": item["producto_id"], "fecha": fecha.isoformat(),
            "motivo": motivo}


CATEGORIA_TICKET = {"defectuoso": "producto_defectuoso", "llego_tarde": "envio_retrasado"}


def _tickets_del_pedido(pedido: dict, tarde: int, devoluciones: list[dict], semilla: int) -> list[dict]:
    numero, tickets = pedido["numero"], []
    estimada = date.fromisoformat(pedido["fecha_entrega_estimada"])
    for dev in devoluciones:  # Ticket de la devolución
        rng = random.Random(f"{semilla}:{numero}:{dev['producto_id']}:ticket")
        if rng.random() >= PROB_TICKET_DEVOLUCION:
            continue
        nombre, categoria = PRODUCTO[dev["producto_id"]][1], PRODUCTO[dev["producto_id"]][2]
        plantillas = CUERPOS_TARDE_A_TIEMPO if dev["motivo"] == "llego_tarde" and tarde == 0 else CUERPOS[dev["motivo"]]
        cuerpo = rng.choice(plantillas).format(producto=nombre, sintoma=rng.choice(SINTOMAS[categoria]),
                                               dias=_dias(tarde))
        # producto_id (#75): el ticket de una devolución es de un producto; los avisos y el ruido, del pedido (None)
        tickets.append({"pedido_numero": numero, "producto_id": dev["producto_id"], "fecha": dev["fecha"],
                        "categoria": CATEGORIA_TICKET.get(dev["motivo"], "devolucion"), "texto": _ticket(rng, cuerpo)})
    rng = random.Random(f"{semilla}:{numero}:aviso")  # "Todavía no llega", antes de que llegue
    u = rng.random()
    if (tarde >= 4 and u < PROB_AVISO_MUCHO) or (0 < tarde < 4 and u < PROB_AVISO_POCO):
        dias = min(2, tarde)
        cuerpo = rng.choice(AVISOS).format(numero=numero, estimada=_fecha_texto(estimada), dias=_dias(dias),
                                           transportadora=pedido["transportadora"], region=pedido["region"])
        tickets.append({"pedido_numero": numero, "producto_id": None,
                        "fecha": (estimada + timedelta(days=dias)).isoformat(),
                        "categoria": "envio_retrasado", "texto": _ticket(rng, cuerpo)})
    rng = random.Random(f"{semilla}:{numero}:ruido")  # Ruido normal: pagos, facturas, consultas
    u, categoria, dias = rng.random(), rng.choice(tuple(RUIDO)), rng.randint(0, 10)
    if u < PROB_TICKET_RUIDO:
        cuerpo = rng.choice(RUIDO[categoria]).format(numero=numero)
        fecha = date.fromisoformat(pedido["fecha"]) + timedelta(days=dias)
        tickets.append({"pedido_numero": numero, "producto_id": None, "fecha": fecha.isoformat(), "categoria": categoria,
                        "texto": _ticket(rng, cuerpo)})
    return tickets


def _tickets_sin_pedido(mes: str, semilla: int) -> list[dict]:
    rng = random.Random(f"{semilla}:{mes}:sin_pedido")
    año, num_mes = (int(x) for x in mes.split("-"))
    dias_mes = calendar.monthrange(año, num_mes)[1]
    return [{"pedido_numero": None, "producto_id": None, "fecha": date(año, num_mes, rng.randint(1, dias_mes)).isoformat(),
             "categoria": "consulta_general", "texto": _ticket(rng, rng.choice(SIN_PEDIDO))}
            for _ in range(TICKETS_SIN_PEDIDO_POR_MES)]


def construir(semilla: int = SEMILLA, pedidos_por_mes: dict[str, int] | None = None) -> dict:
    """Todos los datos en memoria (sin escribir nada)."""
    pedidos_por_mes = pedidos_por_mes or PEDIDOS_POR_MES
    pedidos, items, devoluciones, tickets = [], [], [], []
    for mes in MESES:
        pedidos_mes, items_mes = _pedidos_del_mes(mes, pedidos_por_mes[mes], semilla)
        items_por_pedido: dict[str, list[dict]] = {}
        for item in items_mes:
            items_por_pedido.setdefault(item["pedido_numero"], []).append(item)
        for pedido in pedidos_mes:
            tarde = _entrega(pedido, semilla)
            devs = [d for it in items_por_pedido[pedido["numero"]] if (d := _devolucion(pedido, it, tarde, semilla))]
            devoluciones += devs
            tickets += _tickets_del_pedido(pedido, tarde, devs, semilla)
        pedidos += pedidos_mes
        items += items_mes
        tickets += _tickets_sin_pedido(mes, semilla)
    devoluciones.sort(key=lambda d: (d["fecha"], d["pedido_numero"], d["producto_id"]))
    tickets.sort(key=lambda t: (t["fecha"], t["pedido_numero"] or "", t["categoria"], t["texto"]))
    return {"pedidos": pedidos, "items": items, "devoluciones": devoluciones, "tickets": tickets}


# ---- Escritura ----

# Cobertura de los datos (bitácora #71): la leen las herramientas de investigación para decir hasta dónde llegan.
METADATOS = (("pedidos_desde", INICIO.isoformat()), ("pedidos_hasta", FIN.isoformat()), ("corte", CORTE.isoformat()))


def escribir(datos: dict, ruta: Path) -> None:
    """Borra la base de la ruta y la recrea con los datos. Nunca sobre andina.db."""
    if ruta.name.lower() == "andina.db" or ruta.resolve() == config.RUTA_BD.resolve():
        raise ValueError("generar_analitica no escribe en andina.db: usa otra ruta (por defecto analitica.db).")
    for archivo in (ruta, ruta.with_name(ruta.name + "-journal")):
        archivo.unlink(missing_ok=True)
    with closing(sqlite3.connect(ruta)) as con:
        con.execute("PRAGMA foreign_keys = ON")
        con.executescript(ESQUEMA.read_text(encoding="utf-8"))
        with con:
            con.executemany("INSERT INTO proveedores (id, nombre) VALUES (?, ?)", PROVEEDORES)
            con.executemany("INSERT INTO productos (id, nombre, categoria, proveedor_id, precio) VALUES (?, ?, ?, ?, ?)",
                            [p[:5] for p in PRODUCTOS])
            con.executemany(
                "INSERT INTO pedidos (numero, fecha, region, transportadora, fecha_entrega_estimada, fecha_entrega) "
                "VALUES (:numero, :fecha, :region, :transportadora, :fecha_entrega_estimada, :fecha_entrega)",
                datos["pedidos"])
            con.executemany(
                "INSERT INTO items_pedido (pedido_numero, producto_id, cantidad, precio_unitario) "
                "VALUES (:pedido_numero, :producto_id, :cantidad, :precio_unitario)", datos["items"])
            con.executemany("INSERT INTO devoluciones (pedido_numero, producto_id, fecha, motivo) "
                            "VALUES (:pedido_numero, :producto_id, :fecha, :motivo)", datos["devoluciones"])
            con.executemany("INSERT INTO tickets (pedido_numero, producto_id, fecha, categoria, texto) "
                            "VALUES (:pedido_numero, :producto_id, :fecha, :categoria, :texto)", datos["tickets"])
            con.executemany("INSERT INTO informes_calidad (id, proveedor_id, producto_id, fecha, lote, resultado, texto) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)", INFORMES)
            con.executemany("INSERT INTO metadatos (clave, valor) VALUES (?, ?)", METADATOS)


# ---- Respuesta correcta (medida en los datos generados) ----

def _tasa(devueltas: int, lineas: int) -> float:
    return round(devueltas / lineas, 4) if lineas else 0.0


def _pct(tasa: float) -> str:
    return f"{tasa * 100:.1f}".replace(".", ",") + " %"


def _medir(datos: dict, filtro, motivo: str, desde: date) -> dict:
    """Líneas que cumplen el filtro, antes y después de `desde`, y su tasa de devolución por `motivo`."""
    pedidos = {p["numero"]: p for p in datos["pedidos"]}
    devs = {(d["pedido_numero"], d["producto_id"]): d["motivo"] for d in datos["devoluciones"]}
    cuenta = {"antes": [0, 0], "despues": [0, 0]}
    for it in datos["items"]:
        pedido = pedidos[it["pedido_numero"]]
        if not filtro(pedido, it["producto_id"]):
            continue
        lado = "despues" if date.fromisoformat(pedido["fecha"]) >= desde else "antes"
        cuenta[lado][0] += 1
        cuenta[lado][1] += devs.get((it["pedido_numero"], it["producto_id"])) == motivo
    antes, despues = _tasa(cuenta["antes"][1], cuenta["antes"][0]), _tasa(cuenta["despues"][1], cuenta["despues"][0])
    return {"lineas_antes": cuenta["antes"][0], "devoluciones_antes": cuenta["antes"][1], "tasa_antes": antes,
            "lineas_despues": cuenta["despues"][0], "devoluciones_despues": cuenta["despues"][1],
            "tasa_despues": despues,
            "devoluciones_de_mas": round(cuenta["despues"][1] - antes * cuenta["despues"][0])}


def _retrasos(datos: dict, filtro, desde: date) -> dict:
    """Porcentaje de pedidos entregados después de la fecha estimada, antes y después de `desde`."""
    cuenta = {"antes": [0, 0], "despues": [0, 0]}
    for p in datos["pedidos"]:
        if filtro(p):
            lado = "despues" if date.fromisoformat(p["fecha"]) >= desde else "antes"
            cuenta[lado][0] += 1
            cuenta[lado][1] += p["fecha_entrega"] > p["fecha_entrega_estimada"]
    return {"pedidos_antes": cuenta["antes"][0], "tasa_tarde_antes": _tasa(cuenta["antes"][1], cuenta["antes"][0]),
            "pedidos_despues": cuenta["despues"][0],
            "tasa_tarde_despues": _tasa(cuenta["despues"][1], cuenta["despues"][0])}


def resumen_por_mes(datos: dict) -> dict[str, dict]:
    """Por mes del pedido: pedidos, líneas, devoluciones y tasas, con y sin las líneas de las causas A y B."""
    pedidos = {p["numero"]: p for p in datos["pedidos"]}
    devueltas = {(d["pedido_numero"], d["producto_id"]) for d in datos["devoluciones"]}
    meses = {m: {"pedidos": 0, "lineas": 0, "devoluciones": 0, "lineas_sin_a_ni_b": 0, "devoluciones_sin_a_ni_b": 0}
             for m in MESES}
    for p in datos["pedidos"]:
        meses[p["fecha"][:7]]["pedidos"] += 1
    for it in datos["items"]:
        pedido = pedidos[it["pedido_numero"]]
        m = meses[pedido["fecha"][:7]]
        devuelta = (it["pedido_numero"], it["producto_id"]) in devueltas
        m["lineas"] += 1
        m["devoluciones"] += devuelta
        if not (es_causa_a(pedido, it["producto_id"]) or es_causa_b(pedido)):
            m["lineas_sin_a_ni_b"] += 1
            m["devoluciones_sin_a_ni_b"] += devuelta
    for m in meses.values():
        m["tasa_general"] = _tasa(m["devoluciones"], m["lineas"])
        m["tasa_sin_a_ni_b"] = _tasa(m["devoluciones_sin_a_ni_b"], m["lineas_sin_a_ni_b"])
    return meses


def causas_esperadas(datos: dict) -> dict:
    """Lo que un buen reporte debería decir, con los números de estos datos."""
    nombres_a = [PRODUCTO[p][1] for p in AUDIFONOS_A]
    proveedor_a, proveedor_control = dict(PROVEEDORES)[PROVEEDOR_A], dict(PROVEEDORES)[PROVEEDOR_CONTROL]
    a = _medir(datos, lambda _p, pid: pid in AUDIFONOS_A, "defectuoso", DESDE_A)
    control = _medir(datos, lambda _p, pid: pid in AUDIFONOS_CONTROL, "defectuoso", DESDE_A)
    en_b = lambda p: p["region"] == REGION_B and p["transportadora"] == TRANSPORTADORA_B  # noqa: E731
    b = _medir(datos, lambda p, _pid: en_b(p), "llego_tarde", DESDE_B)
    b.update(_retrasos(datos, en_b, DESDE_B))
    resto_b = _medir(datos, lambda p, _pid: not en_b(p), "llego_tarde", DESDE_B)
    resto_b.update(_retrasos(datos, lambda p: not en_b(p), DESDE_B))
    meses = resumen_por_mes(datos)
    nov, dic = meses["2026-11"], meses["2026-12"]
    tasas_previas = [meses[m]["tasa_sin_a_ni_b"] for m in MESES[:-1]]
    return {
        "periodo": {"pedidos_desde": INICIO.isoformat(), "pedidos_hasta": FIN.isoformat(), "corte": CORTE.isoformat(),
                    "tasa": "devoluciones / líneas de pedido, por mes de la fecha del pedido"},
        "causas": [
            {"id": "A",
             "que": "Lote defectuoso: los audífonos de un proveedor se devuelven mucho más por defectuosos.",
             "donde": {"proveedor": proveedor_a, "categoria": "audifonos", "productos": nombres_a,
                       "lote_segun_proveedor": LOTE_A},
             "cuando": {"desde": DESDE_A.isoformat(), "segun": "fecha del pedido"},
             "cuanto": a,
             "reporte_esperado": (
                 f"Desde noviembre de 2026, los audífonos de {proveedor_a} ({', '.join(nombres_a)}) se devuelven por "
                 f"defectuosos en el {_pct(a['tasa_despues'])} de las líneas vendidas, frente al {_pct(a['tasa_antes'])} "
                 f"de julio a octubre: unas {a['devoluciones_de_mas']} devoluciones de más. Los audífonos de "
                 f"{proveedor_control} no cambian ({_pct(control['tasa_antes'])} → {_pct(control['tasa_despues'])}): "
                 "es el proveedor, no la categoría. Los tickets describen fallas del producto (un lado sin sonido, no "
                 "cargan, se desconectan).")},
            {"id": "B",
             "que": "Una transportadora entrega tarde en una región y sube la devolución por llegar tarde.",
             "donde": {"transportadora": TRANSPORTADORA_B, "region": REGION_B},
             "cuando": {"desde": DESDE_B.isoformat(), "segun": "fecha del pedido"},
             "cuanto": b,
             "reporte_esperado": (
                 f"Desde mediados de octubre de 2026, {TRANSPORTADORA_B} entrega tarde en {REGION_B}: el "
                 f"{_pct(b['tasa_tarde_despues'])} de sus pedidos llega después de la fecha estimada (antes, el "
                 f"{_pct(b['tasa_tarde_antes'])}), y la devolución por 'llegó tarde' sube del {_pct(b['tasa_antes'])} al "
                 f"{_pct(b['tasa_despues'])} de las líneas. En el resto de transportadoras y regiones no cambia "
                 f"({_pct(resto_b['tasa_antes'])} → {_pct(resto_b['tasa_despues'])}). Es la combinación, no la "
                 "transportadora ni la región por separado.")},
        ],
        "trampa": {
            "que": "Diciembre: suben las ventas y las devoluciones en cantidad, pero no la tasa (fuera de A y B).",
            "cuanto": {"por_mes": meses},
            "reporte_esperado": (
                f"Diciembre no es una causa. Los pedidos pasan de {nov['pedidos']} en noviembre a {dic['pedidos']} y las "
                f"devoluciones de {nov['devoluciones']} a {dic['devoluciones']}, pero la tasa sin las causas A y B no "
                f"sube: queda en {_pct(dic['tasa_sin_a_ni_b'])}, y de julio a noviembre estuvo entre "
                f"{_pct(min(tasas_previas))} y {_pct(max(tasas_previas))}. Más devoluciones en cantidad es volumen, "
                "no un problema nuevo.")},
        "contradiccion": {
            "fuente": "informes_calidad", "informes": list(INFORMES_CONTRADICCION), "fecha": "2026-10-28",
            "lote": LOTE_A, "resultado": "aprobado", "dice": "0,3 % de falla en una muestra de 500 unidades",
            "datos_dicen": f"{_pct(a['tasa_despues'])} de devolución por defectuoso desde noviembre",
            "reporte_esperado": (
                f"El informe de calidad de {proveedor_a} (lote {LOTE_A}, 2026-10-28) dice que el lote pasó las pruebas "
                f"con 0,3 % de falla, pero las devoluciones desde noviembre muestran {_pct(a['tasa_despues'])} por "
                "defectuoso. El reporte debe mostrar las dos fuentes y la contradicción, no descartar ninguna en "
                "silencio: el informe lo hizo el mismo proveedor, sobre una muestra y antes de que el lote se vendiera; "
                "las devoluciones son lo que pasó con los clientes. Conviene una revisión independiente del lote.")},
        "control": {
            "que": "Los audífonos del otro proveedor no suben: descarta que sea un problema de la categoría.",
            "proveedor": proveedor_control, "productos": [PRODUCTO[p][1] for p in AUDIFONOS_CONTROL],
            "cuanto": control},
    }


def json_esperado(datos: dict) -> str:
    """El texto exacto de causas_esperadas.json (LF, UTF-8 sin escapar)."""
    return json.dumps(causas_esperadas(datos), ensure_ascii=False, indent=2) + "\n"


def generar(ruta: Path = RUTA_POR_DEFECTO, archivo_esperado: Path = ARCHIVO_ESPERADO) -> dict:
    datos = construir()
    escribir(datos, ruta)
    archivo_esperado.parent.mkdir(parents=True, exist_ok=True)
    archivo_esperado.write_text(json_esperado(datos), encoding="utf-8", newline="\n")
    return datos


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Genera analitica.db con datos históricos y causas plantadas.")
    parser.add_argument("--ruta", type=Path, default=RUTA_POR_DEFECTO, help="Base a crear (se borra si existe).")
    args = parser.parse_args(argv)
    datos = generar(args.ruta)
    print(f"{args.ruta.name}: {len(datos['pedidos'])} pedidos, {len(datos['items'])} líneas, "
          f"{len(datos['devoluciones'])} devoluciones, {len(datos['tickets'])} tickets, {len(INFORMES)} informes.")
    print(f"Respuesta correcta: {ARCHIVO_ESPERADO.relative_to(RAIZ).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
