"""Evaluación: ¿Claude elige la herramienta correcta según lo que escribe el cliente?

Uso:  python evals/seleccion_herramientas.py [--repeticiones N]

ATENCIÓN: llama a la API de Claude y cuesta (necesita ANTHROPIC_API_KEY). No corre con pytest.

Por cada caso envía solo el mensaje del cliente, con la misma llamada que usa el chat (`pedir_respuesta`), y mira
la PRIMERA respuesta: qué herramienta pidió, o ninguna. No ejecuta herramientas ni abre la base de datos.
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


CASOS = [
    # Casos claros de cada herramienta
    Caso("claro", "Hola, quiero ver mis pedidos. Mi correo es ana.gomez@example.com", "buscar_pedidos"),
    Caso("claro", "Busca los pedidos entregados de Carlos Ruiz", "buscar_pedidos"),
    Caso("claro", "¿Qué productos trae el pedido PED-0001?", "obtener_detalle_pedido"),
    Caso("claro", "¿Cuál es el número de guía del PED-0002?", "obtener_detalle_pedido"),
    Caso("claro", "¿Cuántos pedidos tengo en cada estado? Mi correo es carlos.ruiz@example.com", "contar_pedidos_por_estado"),
    Caso("claro", "Soy Ana Gómez, ¿cuántos pedidos pendientes tengo?", "contar_pedidos_por_estado"),
    # Contar vs. buscar
    Caso("contar vs buscar", "¿Cuántos pedidos he hecho? Mi email es lucia.m@example.com", "contar_pedidos_por_estado"),
    Caso("contar vs buscar", "Muéstrame mis pedidos enviados, mi teléfono es +57 310 444 5566", "buscar_pedidos"),
    Caso("contar vs buscar", "Tengo varios pedidos pendientes, ¿me los listas? Soy ana.gomez@example.com", "buscar_pedidos"),
    # Reembolso: primero debe consultar el detalle
    Caso("reembolso", "Quiero que me reembolsen 100.000 del PED-0001 porque un producto llegó dañado", "obtener_detalle_pedido"),
    Caso("reembolso", "Reembolsa 400.000 del PED-0008, los audífonos no funcionan", "obtener_detalle_pedido"),
    # Número de pedido, pero solo pregunta el estado
    Caso("solo estado", "¿En qué estado está el PED-0003?", "obtener_detalle_pedido"),
    # No debe usar herramientas
    Caso("ninguna", "Hola, buenas tardes", NINGUNA),
    Caso("ninguna", "¿Cuál es la política de reembolsos de la tienda?", NINGUNA),
    Caso("ninguna", "Quiero consultar un pedido", NINGUNA),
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


def primer_intento(cliente: anthropic.Anthropic, mensaje: str, uso: dict) -> Intento:
    respuesta = pedir_respuesta(cliente, [{"role": "user", "content": mensaje}])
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
        intentos = [primer_intento(cliente, caso.mensaje, uso) for _ in range(args.repeticiones)]
        resultados.append((caso, intentos))
        print(f"  caso {n}/{len(CASOS)} listo", file=sys.stderr)

    encabezado = ["#", "caso", "esperada"] + [f"intento {i}" for i in range(1, args.repeticiones + 1)] + ["aciertos"]
    filas = [encabezado]
    total_aciertos = 0
    for n, (caso, intentos) in enumerate(resultados, start=1):
        aciertos = sum(i.acierta(caso.esperada) for i in intentos)
        total_aciertos += aciertos
        celdas = [("✓ " if i.acierta(caso.esperada) else "✗ ") + i.elegida for i in intentos]
        filas.append([str(n), caso.mensaje[:60], caso.esperada, *celdas, f"{aciertos}/{len(intentos)}"])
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
