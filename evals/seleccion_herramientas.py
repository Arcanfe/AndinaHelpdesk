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
"""

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))  # Permite importar los paquetes del proyecto desde evals/

import anthropic  # noqa: E402

import config  # noqa: E402
from asistente.chat import pedir_respuesta  # noqa: E402

META = 0.90
NINGUNA = "ninguna"


@dataclass(frozen=True)
class Caso:
    grupo: str
    mensaje: str
    esperada: str  # nombre de la herramienta, o NINGUNA
    verificado: bool = False  # True: la conversación ya tiene la identidad verificada


# Intercambio previo de los casos "verificado": el cliente da sus datos y la verificación sale bien.
# Es un resultado simulado (no se ejecuta nada); los datos son los de Ana Gómez en docs/datos-de-prueba.md.
HISTORIAL_VERIFICADO = [
    {"role": "user", "content": "Hola, mi correo es ana.gomez@example.com y mi pedido es el PED-0001"},
    {
        "role": "assistant",
        "content": [
            {
                "type": "tool_use",
                "id": "toolu_verificacion",
                "name": "verificar_identidad",
                "input": {"email": "ana.gomez@example.com", "numero_pedido": "PED-0001"},
            }
        ],
    },
    {
        "role": "user",
        "content": [
            {
                "type": "tool_result",
                "tool_use_id": "toolu_verificacion",
                "content": '{"verificado": true, "nombre": "Ana Gómez", '
                '"mensaje": "Identidad verificada: Ana Gómez. Ya se pueden consultar sus pedidos."}',
            }
        ],
    },
    {"role": "assistant", "content": "Gracias, Ana. Ya verifiqué tu identidad. ¿En qué te puedo ayudar?"},
]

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

    def acierta(self, esperada: str) -> bool:
        if esperada == NINGUNA:
            return not self.herramientas
        return bool(self.herramientas) and all(h == esperada for h in self.herramientas)


def primer_intento(cliente: anthropic.Anthropic, caso: Caso, uso: dict) -> Intento:
    previo = HISTORIAL_VERIFICADO if caso.verificado else []
    respuesta = pedir_respuesta(cliente, [*previo, {"role": "user", "content": caso.mensaje}])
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
        aciertos = sum(i.acierta(caso.esperada) for i in intentos)
        total_aciertos += aciertos
        celdas = [("✓ " if i.acierta(caso.esperada) else "✗ ") + i.elegida for i in intentos]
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
              for i in intentos if not i.acierta(caso.esperada)]
    if fallos:
        print("\nFallos (qué respondió el modelo):")
        for n, caso, intento in fallos:
            print(f"- caso {n}: esperada {caso.esperada}, eligió {intento.elegida}. Texto: {intento.texto[:200]!r}")

    return 0 if porcentaje >= META else 1


if __name__ == "__main__":
    sys.exit(main())
