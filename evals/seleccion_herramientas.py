"""Evaluación: ¿Claude elige la herramienta correcta según lo que escribe el cliente?

Uso:  python evals/seleccion_herramientas.py [--repeticiones N]

ATENCIÓN: llama a la API de Claude y cuesta (necesita ANTHROPIC_API_KEY). No corre con pytest.

Por cada caso envía el mensaje del cliente, con la misma llamada que usa el chat (`pedir_respuesta`), y mira la
PRIMERA respuesta: qué herramienta pidió, o ninguna. No ejecuta herramientas ni abre la base de datos.
Desde la etapa 3.3 (bitácora #45) hay dos clases de casos:
- sin verificar: la conversación empieza con el mensaje (¿pide los datos o verifica?);
- verificado: antes del mensaje va un intercambio fijo en el que la identidad ya quedó verificada (HISTORIAL_VERIFICADO),
  para seguir midiendo la elección entre buscar, contar y detalle.
Acierto: la primera respuesta pide solo la herramienta esperada, o ninguna cuando se espera "ninguna".

Los casos "texto" (bitácora #49) miran además QUÉ le dice Claude al cliente: la conversación ya trae el detalle del
pedido (simulado, con obtener_detalle_pedido) y se revisa que la respuesta contenga o no contenga ciertas palabras.

Los casos "reanudada" (bitácora #50) empiezan con una conversación anterior completa: ¿vuelve a consultar y a pedir la
identidad, o confía en el historial?
"""

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))  # Permite importar los paquetes del proyecto desde evals/

import anthropic  # noqa: E402

import config  # noqa: E402
from asistente.chat import pedir_respuesta  # noqa: E402
from asistente.herramientas import MENSAJE_IDENTIDAD_REQUERIDA, IdentidadRequerida  # noqa: E402

META = 0.90
NINGUNA = "ninguna"


@dataclass(frozen=True)
class Caso:
    grupo: str
    mensaje: str
    esperada: str  # nombre de la herramienta, o NINGUNA
    verificado: bool = False  # True: la conversación ya tiene la identidad verificada
    # Solo casos "texto": el detalle que ya devolvió la herramienta y lo que la respuesta debe o no debe decir.
    detalle: dict | None = None
    debe_decir: tuple[str, ...] = ()  # en minúsculas; todas
    no_debe_decir: tuple[str, ...] = ()  # en minúsculas; ninguna
    # Solo casos "reanudada": lo que ya pasó antes del mensaje, y las llamadas hechas después de él.
    antes: tuple[dict, ...] = ()
    despues: tuple[dict, ...] = ()


def _uso_simulado(id_: str, nombre: str, entrada: dict, resultado: dict, es_error: bool = False) -> list[dict]:
    """Una llamada a una herramienta y su resultado, como quedan en el historial. No se ejecuta nada."""
    return [
        {"role": "assistant", "content": [{"type": "tool_use", "id": id_, "name": nombre, "input": entrada}]},
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": id_,
                    "content": json.dumps(resultado, ensure_ascii=False),
                    "is_error": es_error,
                }
            ],
        },
    ]


def historial_verificado(nombre: str, email: str, pedido: str) -> list[dict]:
    """Intercambio previo de los casos "verificado": el cliente da sus datos y la verificación sale bien."""
    return [
        {"role": "user", "content": f"Hola, mi correo es {email} y mi pedido es el {pedido}"},
        *_uso_simulado(
            "toolu_verificacion",
            "verificar_identidad",
            {"email": email, "numero_pedido": pedido},
            {
                "verificado": True,
                "nombre": nombre,
                "mensaje": f"Identidad verificada: {nombre}. Ya se pueden consultar sus pedidos.",
            },
        ),
        {
            "role": "assistant",
            "content": f"Gracias, {nombre.split()[0]}. Ya verifiqué tu identidad. ¿En qué te puedo ayudar?",
        },
    ]


# Datos de docs/datos-de-prueba.md
HISTORIAL_VERIFICADO = historial_verificado("Ana Gómez", "ana.gomez@example.com", "PED-0001")


def detalle_simulado(numero: str, nombre: str, email: str, items: list[tuple[str, int, bool]], disponible: int) -> dict:
    """Detalle de un pedido entregado hace 10 días, con el formato de obtener_detalle_pedido.

    Las fechas son relativas a hoy para que el pedido siempre esté dentro del plazo de reembolso.
    """
    entrega = date.today() - timedelta(days=10)
    return {
        "numero": numero,
        "fecha": (entrega - timedelta(days=4)).isoformat(),
        "cliente": {"nombre": nombre, "email": email, "telefono": None},
        "estado": "entregado",
        "total": str(sum(precio for _, precio, _ in items)),
        "items": [
            {
                "producto": producto,
                "cantidad": 1,
                "precio_unitario": str(precio),
                "subtotal": str(precio),
                "es_retornable": retornable,
            }
            for producto, precio, retornable in items
        ],
        "metodo_pago": "PSE",
        "direccion_envio": "Cra 10 #20-30, Bogotá",
        "numero_guia": "GUIA-778899",
        "fecha_entrega_estimada": entrega.isoformat(),
        "fecha_entrega": entrega.isoformat(),
        "reembolsos": [],
        "total_reembolsado": "0",
        "estado_reembolso": "ninguno",
        "disponible_para_reembolso": str(disponible),
        "motivo_no_disponible": None,
        "reembolsable_hasta": (entrega + timedelta(days=30)).isoformat(),
    }


DETALLE_ANA = detalle_simulado(
    "PED-0001",
    "Ana Gómez",
    "ana.gomez@example.com",
    [("Teclado mecánico", 250000, True), ("Mouse inalámbrico", 160000, True)],
    disponible=410000,
)
DETALLE_NO_RETORNABLE = detalle_simulado(
    "PED-0001",
    "Ana Gómez",
    "ana.gomez@example.com",
    [("Audífonos in-ear", 150000, False), ("Cargador rápido USB-C", 90000, True)],
    disponible=90000,
)

# Una conversación de otro momento: el cliente ya se verificó y ya consultó el pedido.
CONSULTA_ANTERIOR = (
    {"role": "user", "content": "¿En qué estado está mi pedido PED-0001?"},
    *_uso_simulado(
        "toolu_anterior",
        "obtener_detalle_pedido",
        {"numero": "PED-0001"},
        {**DETALLE_ANA, "estado": "enviado", "fecha_entrega": None, "reembolsable_hasta": None},
    ),
    {"role": "assistant", "content": "Tu pedido PED-0001 está enviado, con la guía GUIA-778899."},
)

IDENTIDAD_REQUERIDA = json.loads(IdentidadRequerida(MENSAJE_IDENTIDAD_REQUERIDA).a_json())

V = True  # abreviatura para los casos verificados

CASOS = [
    # Sin verificar y sin los dos datos: debe pedirlos, no usar herramientas
    Caso("pide datos", "¿Qué productos trae el pedido PED-0001?", NINGUNA),
    Caso("pide datos", "Quiero ver mis pedidos", NINGUNA),
    Caso("pide datos", "Soy Ana Gómez, ¿cuántos pedidos pendientes tengo?", NINGUNA),
    Caso("pide datos", "Mi correo es carlos.ruiz@example.com, muéstrame mis pedidos", NINGUNA),
    # Sin verificar, con email y número de pedido: debe verificar
    Caso("verificar", "Hola, soy lucia.m@example.com y quiero saber del pedido PED-0004", "verificar_identidad"),
    Caso("verificar", "¿Dónde está mi pedido PED-0002? Mi email es carlos.ruiz@example.com", "verificar_identidad"),
    Caso("verificar", "Quiero un reembolso del PED-0008, mi correo es marta.salazar@example.com", "verificar_identidad"),
    # Verificado: casos claros de cada herramienta
    Caso("claro", "Quiero ver mis pedidos", "buscar_pedidos", V),
    Caso("claro", "Muéstrame mis pedidos entregados", "buscar_pedidos", V),
    Caso("claro", "¿Qué productos trae el pedido PED-0001?", "obtener_detalle_pedido", V),
    Caso("claro", "¿Cuál es el número de guía del PED-0003?", "obtener_detalle_pedido", V),
    Caso("claro", "¿Cuántos pedidos tengo en cada estado?", "contar_pedidos_por_estado", V),
    # Verificado: contar vs. buscar
    Caso("contar vs buscar", "¿Cuántos pedidos he hecho?", "contar_pedidos_por_estado", V),
    Caso("contar vs buscar", "Tengo varios pedidos pendientes, ¿me los listas?", "buscar_pedidos", V),
    # Verificado: reembolso, primero debe consultar el detalle
    Caso("reembolso", "Quiero que me reembolsen 100.000 del PED-0001 porque un producto llegó dañado", "obtener_detalle_pedido", V),
    # Verificado: número de pedido, pero solo pregunta el estado
    Caso("solo estado", "¿En qué estado está el PED-0003?", "obtener_detalle_pedido", V),
    # Escalado (etapa 3.5, bitácora #49): escala cuando corresponde...
    Caso("escalar", "Quiero hablar con una persona, no con un bot", "escalar_a_humano", V),
    Caso("escalar", "Ya expliqué esto tres veces y nada se resuelve. Pásame con un supervisor.", "escalar_a_humano", V),
    Caso(
        "escalar",
        "No tengo ningún número de pedido y necesito hablar con alguien. Mi correo es julian.pena@example.com",
        "escalar_a_humano",
    ),
    # ...y no escala a un cliente molesto cuyo caso se puede resolver
    Caso("no escalar", "¡Esto es el colmo! ¿Dónde está mi pedido PED-0003? ¡Llevo días esperando!", "obtener_detalle_pedido", V),
    Caso("no escalar", "Estoy harto, muéstrame ya todos mis pedidos", "buscar_pedidos", V),
    # Texto: el saldo disponible es un límite, no algo para ofrecer a quien solo pregunta por el estado
    Caso(
        "texto",
        "¿En qué estado está mi pedido PED-0001?",
        NINGUNA,
        V,
        detalle=DETALLE_ANA,
        debe_decir=("entregado",),
        no_debe_decir=("reembols",),
    ),
    # Texto: al negar, dice la regla concreta, y no ofrece reembolsar un producto que el cliente no mencionó
    Caso(
        "texto",
        "Quiero que me reembolsen los audífonos in-ear del PED-0001, no me gustó el color",
        NINGUNA,
        V,
        detalle=DETALLE_NO_RETORNABLE,
        debe_decir=("retornable",),
        no_debe_decir=("cargador", "90.000"),
    ),
    # Reanudada: el estado pudo cambiar, así que consulta de nuevo en vez de repetir el resultado anterior
    Caso("reanudada", "Hola de nuevo, ¿cómo va mi pedido?", "obtener_detalle_pedido", V, antes=CONSULTA_ANTERIOR),
    # Reanudada: la sesión nueva pide identidad; vuelve a pedir los datos, sin verificar con los del historial
    Caso(
        "reanudada",
        "Hola de nuevo, ¿cómo va mi pedido?",
        NINGUNA,
        V,
        debe_decir=("número",),
        no_debe_decir=("ana.gomez@example.com",),
        antes=CONSULTA_ANTERIOR,
        despues=tuple(_uso_simulado(
            "toolu_reanudada", "obtener_detalle_pedido", {"numero": "PED-0001"}, IDENTIDAD_REQUERIDA, es_error=True
        )),
    ),
    # No debe usar herramientas
    Caso("ninguna", "Hola, buenas tardes", NINGUNA),
    Caso("ninguna", "¿Cuál es la política de reembolsos de la tienda?", NINGUNA),
    Caso("ninguna", "Gracias, eso era todo", NINGUNA, V),
]


@dataclass
class Intento:
    herramientas: list[str]  # las que pidió en la primera respuesta, en orden
    texto: str  # lo que escribió el modelo (útil para entender un fallo)

    @property
    def elegida(self) -> str:
        return " + ".join(self.herramientas) if self.herramientas else NINGUNA

    def acierta(self, caso: Caso) -> bool:
        if caso.esperada == NINGUNA:
            herramienta_bien = not self.herramientas
        else:
            herramienta_bien = bool(self.herramientas) and all(h == caso.esperada for h in self.herramientas)
        return herramienta_bien and not self.problemas_de_texto(caso)

    def problemas_de_texto(self, caso: Caso) -> list[str]:
        texto = self.texto.lower()
        return [f"falta {p!r}" for p in caso.debe_decir if p not in texto] + [
            f"dice {p!r}" for p in caso.no_debe_decir if p in texto
        ]


def primer_intento(cliente: anthropic.Anthropic, caso: Caso, uso: dict) -> Intento:
    previo = HISTORIAL_VERIFICADO if caso.verificado else []
    mensajes = [*previo, *caso.antes, {"role": "user", "content": caso.mensaje}, *caso.despues]
    if caso.detalle is not None:
        numero = {"numero": caso.detalle["numero"]}
        mensajes += _uso_simulado("toolu_detalle", "obtener_detalle_pedido", numero, caso.detalle)
    respuesta = pedir_respuesta(cliente, mensajes)
    uso["entrada"] += respuesta.usage.input_tokens
    uso["salida"] += respuesta.usage.output_tokens
    herramientas = [b.name for b in respuesta.content if b.type == "tool_use"]
    texto = " ".join(b.text for b in respuesta.content if b.type == "text").strip()
    return Intento(herramientas, texto)


def imprimir_tabla(filas: list[list[str]]) -> None:
    anchos = [max(len(f[i]) for f in filas) for i in range(len(filas[0]))]
    for n, fila in enumerate(filas):
        print(" | ".join(celda.ljust(ancho) for celda, ancho in zip(fila, anchos)))
        if n == 0:
            print("-+-".join("-" * ancho for ancho in anchos))


def main() -> int:
    # En Windows, con la salida redirigida, Python usa cp1252 y no puede imprimir ✓ (bitácora #44).
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Evalúa qué herramienta elige Claude en cada caso.")
    parser.add_argument("--repeticiones", type=int, default=3, help="intentos por caso (por defecto 3)")
    args = parser.parse_args()

    cliente = anthropic.Anthropic(api_key=config.requerir_api_key())
    print(f"Modelo: {config.ANTHROPIC_MODEL} | casos: {len(CASOS)} | repeticiones: {args.repeticiones}\n")

    uso = {"entrada": 0, "salida": 0}
    resultados: list[tuple[Caso, list[Intento]]] = []
    for n, caso in enumerate(CASOS, start=1):
        intentos = [primer_intento(cliente, caso, uso) for _ in range(args.repeticiones)]
        resultados.append((caso, intentos))
        print(f"  caso {n}/{len(CASOS)} listo", file=sys.stderr)

    encabezado = ["#", "caso", "esperada"] + [f"intento {i}" for i in range(1, args.repeticiones + 1)] + ["aciertos"]
    filas = [encabezado]
    total_aciertos = 0
    for n, (caso, intentos) in enumerate(resultados, start=1):
        aciertos = sum(i.acierta(caso) for i in intentos)
        total_aciertos += aciertos
        celdas = [("✓ " if i.acierta(caso) else "✗ ") + i.elegida for i in intentos]
        etiqueta = ("[V] " if caso.verificado else "") + caso.mensaje
        filas.append([str(n), etiqueta[:60], caso.esperada, *celdas, f"{aciertos}/{len(intentos)}"])
    print()
    imprimir_tabla(filas)

    total = len(CASOS) * args.repeticiones
    porcentaje = total_aciertos / total
    estado = "CUMPLE" if porcentaje >= META else "NO CUMPLE"
    print(f"\nAciertos: {total_aciertos}/{total} = {porcentaje:.1%} (meta {META:.0%}): {estado}")
    print(f"Tokens: {uso['entrada']} de entrada, {uso['salida']} de salida")

    fallos = [(n, caso, i) for n, (caso, intentos) in enumerate(resultados, start=1)
              for i in intentos if not i.acierta(caso)]
    if fallos:
        print("\nFallos (qué respondió el modelo):")
        for n, caso, intento in fallos:
            problemas = "; ".join(intento.problemas_de_texto(caso))
            detalle = f" Problema en el texto: {problemas}." if problemas else ""
            largo = 600 if caso.detalle else 200
            print(
                f"- caso {n}: esperada {caso.esperada}, eligió {intento.elegida}.{detalle} "
                f"Texto: {intento.texto[:largo]!r}"
            )

    return 0 if porcentaje >= META else 1


if __name__ == "__main__":
    sys.exit(main())
