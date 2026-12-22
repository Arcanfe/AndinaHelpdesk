"""Genera los documentos de prueba del pipeline de extracción (etapa 4.4, bitácora #61).

Uso: python -m extraccion.generar_documentos   (escribe en extraccion/docs/)

Cada documento se arma en dos pasos: primero se deciden sus datos (la respuesta correcta) y después se escriben en un
formato. Así la respuesta es exacta por construcción: nunca se lee de vuelta del texto. Con la semilla fija, el
resultado es siempre el mismo, byte a byte (lo revisa tests/test_documentos_extraccion.py contra lo que está en git).

Todo es inventado: proveedores con nombres de ejemplo, NIT con el prefijo 000 (no existe) y correos @example.com.
Las devoluciones usan clientes y pedidos del seed (scripts/seed.py). No llama a la API.
"""

import json
import random
from collections.abc import Callable
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from pedidos import EstadoPedido, Pedido
from scripts.seed import PEDIDOS_DIFICILES, PEDIDOS_EN_MEMORIA

SEMILLA = 4404
DESTINO = Path(__file__).resolve().parent / "docs"
ARCHIVO_INDICE = "indice.json"
TASA_IVA = Decimal("0.19")

TIPOS = ("factura", "devolucion")
DOCUMENTOS_POR_TIPO_Y_FORMATO = 5
FORMATOS = ("tabla", "texto_corrido", "correo", "ocr", "columnas_desalineadas")
FORMATOS_FECHA = ("iso", "dd/mm/aaaa", "texto_largo", "dd-mmm-aaaa", "mmm. d de aaaa")
FORMATOS_MONTO = ("puntos", "entero", "cop_centavos", "pesos")

CATEGORIAS_FACTURA = ("tecnologia", "muebles_oficina", "papeleria", "transporte", "otro")
MOTIVOS_DEVOLUCION = ("defectuoso", "llego_danado", "no_es_lo_pedido", "llego_tarde", "ya_no_lo_quiere", "otro")

# Casos difíciles: uno por documento, 2 por formato, 10 en total. (formato, tipo) -> caso; el primer documento de ese
# tipo en ese formato lo lleva. Para campo_faltante, también qué campo falta.
CAMPO_FALTANTE = "campo_faltante"
TOTAL_NO_COINCIDE = "total_no_coincide"
OTRO = "otro"
CASOS_DIFICILES: dict[tuple[str, str], list[tuple[str, str | None]]] = {
    ("tabla", "factura"): [(TOTAL_NO_COINCIDE, None)],
    ("tabla", "devolucion"): [(OTRO, None)],
    ("texto_corrido", "factura"): [(OTRO, None)],
    ("texto_corrido", "devolucion"): [(CAMPO_FALTANTE, "email")],
    ("correo", "factura"): [(TOTAL_NO_COINCIDE, None)],
    ("correo", "devolucion"): [(OTRO, None)],
    ("ocr", "factura"): [(CAMPO_FALTANTE, "fecha_vencimiento")],
    ("ocr", "devolucion"): [(CAMPO_FALTANTE, "numero_pedido")],
    ("columnas_desalineadas", "factura"): [(CAMPO_FALTANTE, "nit_proveedor"), (TOTAL_NO_COINCIDE, None)],
}

# Proveedores inventados. El NIT empieza por 000, un prefijo que no existe: ninguno coincide con uno real.
# (nombre, NIT, correo, prefijo de la factura, categoría)
PROVEEDORES = (
    ("Tecnología Ejemplo del Valle S.A.S.", "000.481.263-5", "facturacion.tecnoejemplo@example.com", "TEV", "tecnologia"),
    ("Distribuidora Ficticia de Cómputo Ltda.", "000.907.115-2", "cartera.dficticia@example.com", "DFC", "tecnologia"),
    ("Mobiliario Imaginario S.A.S.", "000.352.640-8", "ventas.mobimaginario@example.com", "MIM", "muebles_oficina"),
    ("Papelería La Inventada", "000.218.774-1", "facturas.lainventada@example.com", "PLI", "papeleria"),
    ("Transportes Ficticios del Norte S.A.S.", "000.663.029-4", "despachos.tfnorte@example.com", "TFN", "transporte"),
)
# Solo para la factura con categoría "otro": un servicio que no es de ninguna categoría de la lista.
PROVEEDOR_OTRO = ("Servicios Generales Ejemplo Ltda.", "000.590.388-6", "admin.sgejemplo@example.com", "SGE", "otro")
CONCEPTOS_OTRO = (("Fumigación de bodega", 380000), ("Mantenimiento de jardines", 210000))

PAPELERIA = (("Resma de papel carta", 18000), ("Caja de bolígrafos x12", 9500), ("Cinta de embalaje", 4500),
             ("Cajas de cartón medianas", 3200))
TRANSPORTE = (("Flete Bogotá - Cali", 650000), ("Flete Bogotá - Medellín", 480000), ("Seguro de carga", 45000),
              ("Cargue y descargue", 120000))
MUEBLES_EXTRA = (("Escritorio en L", 690000), ("Archivador metálico", 340000))

# Cómo dice el cliente cada motivo de la lista (varias formas, para que no sea una palabra clave). Cada frase debe
# poder leerse como un solo motivo: "llegó 10 días después de lo prometido" también sonaba a ya_no_lo_quiere y
# el modelo la registraba como "otro" en unas corridas sí y en otras no (#63); se cambió en la #64. Ojo: ruido_ocr saca
# un número aleatorio por cada palabra de 4 letras o más, así que cambiar cuántas tiene una frase corre la secuencia y
# cambia todos los documentos que se generan después. La frase nueva tiene las mismas 4 que la vieja.
FRASES_MOTIVO = {
    "defectuoso": ("no enciende desde el primer día", "viene defectuoso y falla todo el tiempo"),
    "llego_danado": ("llegó con la caja rota y el producto golpeado", "vino dañado en el envío"),
    "no_es_lo_pedido": ("me enviaron un modelo distinto al que pedí", "no es el producto que compré"),
    "llego_tarde": ("llegó una semana después de la fecha prometida", "llegó 10 días después de lo prometido"),
    "ya_no_lo_quiere": ("me arrepentí de la compra", "ya no lo necesito"),
}
# Motivos fuera de la lista: van a "otro", con este detalle tal como aparece en el texto.
DETALLES_OTRO = ("el color no combina con mi escritorio", "me lo regalaron repetido en Navidad")

MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre")
TIENDA = "Tienda Andina (ficticia)"
CORREO_SOPORTE = "soporte.andina@example.com"
CORREO_CUENTAS = "cuentasporpagar.andina@example.com"


# --- Formatos de fecha y de monto ----------------------------------------------------------------------------------


def texto_fecha(d: date, formato: str) -> str:
    abreviado = MESES[d.month - 1][:3]
    return {
        "iso": d.isoformat(),
        "dd/mm/aaaa": f"{d.day:02d}/{d.month:02d}/{d.year}",
        "texto_largo": f"{d.day} de {MESES[d.month - 1]} de {d.year}",
        "dd-mmm-aaaa": f"{d.day:02d}-{abreviado}-{d.year}",
        "mmm. d de aaaa": f"{abreviado}. {d.day} de {d.year}",
    }[formato]


def _miles(valor: int) -> str:
    return f"{valor:,}".replace(",", ".")


def texto_monto(valor: int, formato: str) -> str:
    return {
        "puntos": f"${_miles(valor)}",
        "entero": str(valor),
        "cop_centavos": f"COP {_miles(valor)},00",
        "pesos": f"{_miles(valor)} pesos",
    }[formato]


# --- Ruido de OCR ---------------------------------------------------------------------------------------------------

_SIN_TILDE = str.maketrans("áéíóúÁÉÍÓÚ", "aeiouAEIOU")


def ruido_ocr(texto: str, rng: random.Random) -> str:
    """Ruido de letras como el de un escaneo: o→0, l→1, m→rn, e→c y tildes perdidas.

    Solo en palabras de letras (nunca en códigos, montos, NIT ni correos: ahí el ruido sería irrecuperable). Los montos
    reciben su propio ruido recuperable en `_monto_ocr`.
    """
    salida = []
    for palabra in texto.split(" "):
        limpia = palabra.strip(".,:;()|")
        if len(limpia) >= 4 and limpia.isalpha() and rng.random() < 0.35:
            cambio = rng.choice(("o0", "l1", "mrn", "ec", "tilde"))
            if cambio == "tilde":
                palabra = palabra.translate(_SIN_TILDE)
            else:
                origen, destino = cambio[0], cambio[1:]
                palabra = palabra.replace(origen, destino, 1)
        salida.append(palabra)
    return " ".join(salida)


def _monto_ocr(texto: str, rng: random.Random) -> str:
    """Confusión recuperable en un monto escaneado: algún 0 se lee como O."""
    return "".join("O" if c == "0" and rng.random() < 0.3 else c for c in texto)


# --- Datos ----------------------------------------------------------------------------------------------------------


def _catalogo_del_seed() -> dict[str, list[tuple[str, int]]]:
    """Productos del seed que la tienda compra a sus proveedores, al 60 % del precio de venta (redondeado a miles)."""
    todos = {i.producto: i.precio_unitario for p in PEDIDOS_EN_MEMORIA + PEDIDOS_DIFICILES for i in p.items}

    def costo(precio: Decimal) -> int:
        return int((precio * Decimal("0.6") / 1000).quantize(Decimal("1"), ROUND_HALF_UP)) * 1000

    muebles = ("Silla ergonómica", "Lámpara de escritorio")
    excluidos = ("Funda de celular personalizada",)  # Personalizado: no se compra a un proveedor
    return {
        "tecnologia": [(n, costo(p)) for n, p in sorted(todos.items()) if n not in muebles + excluidos],
        "muebles_oficina": [(n, costo(todos[n])) for n in muebles] + list(MUEBLES_EXTRA),
        "papeleria": list(PAPELERIA),
        "transporte": list(TRANSPORTE),
    }


def _pedidos_entregados() -> list[Pedido]:
    return [p for p in PEDIDOS_EN_MEMORIA + PEDIDOS_DIFICILES if p.estado == EstadoPedido.ENTREGADO]


def _datos_factura(rng: random.Random, caso: str | None, falta: str | None, catalogo, usados: set[str]) -> dict:
    if caso == OTRO:
        nombre, nit, correo, prefijo, categoria = PROVEEDOR_OTRO
        concepto, precio = rng.choice(CONCEPTOS_OTRO)
        lineas = [{"descripcion": concepto, "cantidad": 1, "precio_unitario": precio, "subtotal": precio}]
        detalle = concepto
    else:
        nombre, nit, correo, prefijo, categoria = rng.choice(PROVEEDORES)
        productos = rng.sample(catalogo[categoria], rng.randint(1, min(3 if categoria == "transporte" else 4,
                                                                     len(catalogo[categoria]))))
        lineas = []
        for descripcion, precio in productos:
            cantidad = 1 if categoria == "transporte" else rng.randint(1, 10)
            lineas.append({"descripcion": descripcion, "cantidad": cantidad, "precio_unitario": precio,
                           "subtotal": precio * cantidad})
        detalle = None
    while (numero := f"{prefijo}-{rng.randint(1000, 9999)}") in usados:
        pass
    usados.add(numero)
    emision = date(2026, 11, 1) + timedelta(days=rng.randint(0, 44))
    vencimiento = emision + timedelta(days=rng.choice((15, 30, 60)))
    subtotal = sum(linea["subtotal"] for linea in lineas)
    iva = int((Decimal(subtotal) * TASA_IVA).quantize(Decimal("1"), ROUND_HALF_UP))
    total = subtotal + iva
    if caso == TOTAL_NO_COINCIDE:
        total += rng.choice((10000, -5000, 100000, 1000))  # El documento trae un total mal sumado
    esperado = {
        "proveedor": nombre,
        "nit_proveedor": nit,
        "numero_factura": numero,
        "fecha_emision": emision.isoformat(),
        "fecha_vencimiento": vencimiento.isoformat(),
        "lineas": lineas,
        "subtotal": subtotal,
        "iva": iva,
        "total": total,
        "categoria": categoria,
        "categoria_detalle": detalle,
    }
    if falta:
        esperado[falta] = None
    return {"esperado": esperado, "correo": correo}


def _datos_devolucion(rng: random.Random, caso: str | None, falta: str | None, pedidos: list[Pedido],
                      detalles_otro: list[str]) -> dict:
    pedido = rng.choice(pedidos)
    items = rng.sample(list(pedido.items), rng.randint(1, len(pedido.items)))
    productos = [{"producto": i.producto, "cantidad": rng.randint(1, i.cantidad)} for i in items]
    precios = {i.producto: int(i.precio_unitario) for i in pedido.items}
    monto = sum(precios[p["producto"]] * p["cantidad"] for p in productos)
    solicitud = pedido.fecha_entrega + timedelta(days=rng.randint(1, 12))
    if caso == OTRO:
        motivo, detalle = "otro", detalles_otro.pop(0)
        frase = detalle
    else:
        motivo = rng.choice(MOTIVOS_DEVOLUCION[:-1])
        detalle = None
        frase = rng.choice(FRASES_MOTIVO[motivo])
    esperado = {
        "cliente_nombre": pedido.cliente.nombre,
        "email": pedido.cliente.email,
        "numero_pedido": pedido.numero,
        "fecha_solicitud": solicitud.isoformat(),
        "productos": productos,
        "motivo": motivo,
        "motivo_detalle": detalle,
        "monto_solicitado": monto,
    }
    if falta:
        esperado[falta] = None
    return {"esperado": esperado, "frase_motivo": frase, "precios": precios}


# --- Escritura de las facturas ----------------------------------------------------------------------------------------


def _escribir_factura(formato: str, datos: dict, fecha: Callable[[str], str], monto: Callable[[int], str],
                      rng: random.Random) -> str:
    e = datos["esperado"]
    emision = fecha(e["fecha_emision"])
    vence = fecha(e["fecha_vencimiento"]) if e["fecha_vencimiento"] else None
    nit = e["nit_proveedor"]

    if formato in ("tabla", "ocr"):
        lineas = [f"FACTURA ELECTRÓNICA DE VENTA N.º {e['numero_factura']}", f"Proveedor: {e['proveedor']}"]
        if nit:
            lineas.append(f"NIT: {nit}")
        lineas.append(f"Fecha de emisión: {emision}")
        if vence:
            lineas.append(f"Fecha de vencimiento: {vence}")
        lineas += [f"Cliente: {TIENDA}", ""]
        if formato == "tabla":
            lineas += ["| Descripción | Cant. | Precio unitario | Subtotal |", "|---|---|---|---|"]
            lineas += [f"| {l['descripcion']} | {l['cantidad']} | {monto(l['precio_unitario'])} | {monto(l['subtotal'])} |"
                       for l in e["lineas"]]
        else:
            lineas += ["Descripción  Cant.  Precio unitario  Subtotal"]
            lineas += [f"{l['descripcion']}  {l['cantidad']}  {monto(l['precio_unitario'])}  {monto(l['subtotal'])}"
                       for l in e["lineas"]]
        lineas += ["", f"Subtotal: {monto(e['subtotal'])}", f"IVA (19 %): {monto(e['iva'])}",
                   f"Total a pagar: {monto(e['total'])}"]
        texto = "\n".join(lineas)
        return "\n".join(ruido_ocr(l, rng) for l in texto.split("\n")) if formato == "ocr" else texto

    if formato == "texto_corrido":
        nit_texto = f", identificada con NIT {nit}," if nit else ""
        conceptos = "; ".join(
            f"{l['descripcion']}, {l['cantidad']} a {monto(l['precio_unitario'])} c/u ({monto(l['subtotal'])})"
            for l in e["lineas"]
        )
        texto = (
            f"{e['proveedor']}{nit_texto} emite el {emision} la factura {e['numero_factura']} a nombre de {TIENDA} "
            f"por los siguientes conceptos: {conceptos}. El subtotal es de {monto(e['subtotal'])}, el IVA del 19 % "
            f"es de {monto(e['iva'])} y el total a pagar es de {monto(e['total'])}."
        )
        if vence:
            texto += f" La fecha de vencimiento es el {vence}."
        return texto

    if formato == "correo":
        nit_texto = f" (NIT {nit})" if nit else ""
        lineas = [
            f"De: {datos['correo']}",
            f"Para: {CORREO_CUENTAS}",
            f"Asunto: Factura {e['numero_factura']} - {e['proveedor']}",
            f"Fecha: {emision}",
            "",
            "Buenos días:",
            "",
            f"Adjuntamos la factura {e['numero_factura']} de {e['proveedor']}{nit_texto}, emitida el {emision}.",
            "Detalle:",
        ]
        lineas += [f"- {l['cantidad']} x {l['descripcion']} @ {monto(l['precio_unitario'])} = {monto(l['subtotal'])}"
                   for l in e["lineas"]]
        lineas += ["", f"Subtotal {monto(e['subtotal'])}, IVA {monto(e['iva'])}, total {monto(e['total'])}."]
        if vence:
            lineas.append(f"Por favor pagar antes del vencimiento: {vence}.")
        lineas += ["", "Cordialmente,", "Área de facturación", e["proveedor"]]
        return "\n".join(lineas)

    # columnas_desalineadas: etiquetas y valores en renglones y columnas que no coinciden.
    def esp() -> str:
        return " " * rng.randint(2, 14)

    lineas = [f"FACTURA{esp()}{e['numero_factura']}", f"PROVEEDOR {e['proveedor']}{esp()}" + ("NIT" if nit else "")]
    if nit:
        lineas.append(f"{esp()}{nit}")
    lineas.append(f"FECHA{esp()}" + ("VENCE" if vence else ""))
    lineas.append(f"{emision}{esp()}{vence or ''}".rstrip())
    lineas.append(f"DESCRIPCION{esp()}CANT{esp()}VR UNIT{esp()}VR TOTAL")
    lineas += [f"{l['descripcion']}{esp()}{l['cantidad']}{esp()}{monto(l['precio_unitario'])}{esp()}"
               f"{monto(l['subtotal'])}" for l in e["lineas"]]
    lineas += [f"{esp()}SUBTOTAL {monto(e['subtotal'])}", f"IVA{esp()}{esp()}{monto(e['iva'])}",
               f"{esp()}TOTAL{esp()}{monto(e['total'])}"]
    return "\n".join(lineas)


# --- Escritura de las devoluciones ----------------------------------------------------------------------------------


def _escribir_devolucion(formato: str, datos: dict, fecha: Callable[[str], str], monto: Callable[[int], str],
                         rng: random.Random) -> str:
    e = datos["esperado"]
    dia = fecha(e["fecha_solicitud"])
    email, pedido, frase = e["email"], e["numero_pedido"], datos["frase_motivo"]
    productos = ", ".join(f"{p['cantidad']} {p['producto']}" for p in e["productos"])

    if formato in ("tabla", "ocr"):
        lineas = ["SOLICITUD DE DEVOLUCIÓN", f"Cliente: {e['cliente_nombre']}"]
        if email:
            lineas.append(f"Correo: {email}")
        if pedido:
            lineas.append(f"Pedido: {pedido}")
        lineas += [f"Fecha de la solicitud: {dia}", ""]
        if formato == "tabla":
            lineas += ["| Producto | Cantidad |", "|---|---|"]
            lineas += [f"| {p['producto']} | {p['cantidad']} |" for p in e["productos"]]
        else:
            lineas += ["Producto  Cantidad"] + [f"{p['producto']}  {p['cantidad']}" for p in e["productos"]]
        lineas += ["", f"Motivo: {frase}", f"Monto solicitado: {monto(e['monto_solicitado'])}"]
        texto = "\n".join(lineas)
        return "\n".join(ruido_ocr(l, rng) for l in texto.split("\n")) if formato == "ocr" else texto

    if formato == "texto_corrido":
        quien = f"Hola, soy {e['cliente_nombre']}" + (f" ({email})" if email else "") + "."
        de_pedido = f" de mi pedido {pedido}" if pedido else ""
        return (
            f"{quien} Hoy, {dia}, quiero devolver {productos}{de_pedido} porque {frase}. Solicito el reembolso de "
            f"{monto(e['monto_solicitado'])}. Gracias."
        )

    if formato == "correo":
        return "\n".join([
            f"De: {e['cliente_nombre']} <{email}>",
            f"Para: {CORREO_SOPORTE}",
            f"Asunto: Devolución del pedido {pedido}",
            f"Fecha: {dia}",
            "",
            "Hola:",
            "",
            f"Quiero devolver {productos} del pedido {pedido}. El motivo: {frase}.",
            f"Les pido el reembolso de {monto(e['monto_solicitado'])}.",
            "",
            "Quedo pendiente de su respuesta,",
            e["cliente_nombre"],
        ])

    def esp() -> str:
        return " " * rng.randint(2, 14)

    lineas = [f"DEVOLUCION{esp()}{dia}", f"CLIENTE{esp()}CORREO{esp()}PEDIDO",
              f"{e['cliente_nombre']}{esp()}{email}{esp()}{pedido}", f"PRODUCTO{esp()}CANT"]
    lineas += [f"{esp()}{p['producto']}{esp()}{p['cantidad']}" for p in e["productos"]]
    lineas += [f"MOTIVO{esp()}{frase}", f"{esp()}VALOR{esp()}{monto(e['monto_solicitado'])}"]
    return "\n".join(lineas)


# --- Generación -----------------------------------------------------------------------------------------------------


def _json(obj) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def construir_documentos(semilla: int = SEMILLA) -> list[dict]:
    """Los documentos sin escribirlos: [{"entrada", "texto", "respuesta"}], en el orden del índice.

    Con SEMILLA son los 50 documentos de prueba; con otra semilla, documentos distintos con la misma mezcla (la 4.6 saca
    de ahí sus ejemplos few-shot). El texto es exactamente el que se escribe en el .txt.
    """
    rng = random.Random(semilla)
    catalogo = _catalogo_del_seed()
    pedidos = _pedidos_entregados()
    detalles_otro = list(DETALLES_OTRO)
    usados: set[str] = set()
    contador = {"factura": 0, "devolucion": 0}
    documentos = []
    n = 0
    for formato in FORMATOS:
        for tipo in TIPOS:
            casos = list(CASOS_DIFICILES.get((formato, tipo), []))
            for _ in range(DOCUMENTOS_POR_TIPO_Y_FORMATO):
                caso, falta = casos.pop(0) if casos else (None, None)
                # Rota en cada grupo desde otra posición: si no, el primero de cada grupo (el del caso difícil)
                # tendría siempre el mismo formato de fecha.
                grupo = n // DOCUMENTOS_POR_TIPO_Y_FORMATO
                formato_fecha = FORMATOS_FECHA[(n + grupo) % len(FORMATOS_FECHA)]
                formato_monto = FORMATOS_MONTO[(n + grupo) % len(FORMATOS_MONTO)]
                n += 1

                def fecha(iso: str, _f=formato_fecha) -> str:
                    return texto_fecha(date.fromisoformat(iso), _f)

                def monto(valor: int, _f=formato_monto, _ocr=formato == "ocr") -> str:
                    texto = texto_monto(valor, _f)
                    return _monto_ocr(texto, rng) if _ocr else texto

                contador[tipo] += 1
                if tipo == "factura":
                    id_ = f"F-{contador[tipo]:03d}"
                    datos = _datos_factura(rng, caso, falta, catalogo, usados)
                    texto = _escribir_factura(formato, datos, fecha, monto, rng)
                else:
                    id_ = f"D-{contador[tipo]:03d}"
                    datos = _datos_devolucion(rng, caso, falta, pedidos, detalles_otro)
                    texto = _escribir_devolucion(formato, datos, fecha, monto, rng)

                entrada = {
                    "id": id_,
                    "tipo": tipo,
                    "formato": formato,
                    "caso_dificil": caso,
                    "formato_fecha": formato_fecha,
                    "formato_monto": formato_monto,
                }
                respuesta = {**entrada, "campos_faltantes": [falta] if falta else [], "esperado": datos["esperado"]}
                texto = "\n".join(linea.rstrip() for linea in texto.split("\n")) + "\n"
                documentos.append({"entrada": entrada, "texto": texto, "respuesta": respuesta})
    return documentos


def generar(destino: Path = DESTINO) -> list[dict]:
    """Escribe los documentos, sus respuestas y el índice en `destino`, y devuelve el índice.

    Antes borra solo los archivos que genera (F-*, D-* e indice.json): nunca otros.
    """
    destino.mkdir(parents=True, exist_ok=True)
    for viejo in [*destino.glob("F-*.*"), *destino.glob("D-*.*"), destino / ARCHIVO_INDICE]:
        viejo.unlink(missing_ok=True)
    documentos = construir_documentos(SEMILLA)
    for d in documentos:
        id_ = d["entrada"]["id"]
        (destino / f"{id_}.txt").write_text(d["texto"], encoding="utf-8", newline="\n")
        (destino / f"{id_}.json").write_text(_json(d["respuesta"]), encoding="utf-8", newline="\n")
    indice = [d["entrada"] for d in documentos]
    (destino / ARCHIVO_INDICE).write_text(_json(indice), encoding="utf-8", newline="\n")
    return indice


if __name__ == "__main__":
    resultado = generar()
    dificiles = sum(1 for e in resultado if e["caso_dificil"])
    print(f"{len(resultado)} documentos en {DESTINO} ({dificiles} con caso difícil).")
