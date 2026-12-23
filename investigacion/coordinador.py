"""Coordinador de la investigación (etapa 5.3, bitácora #81). Usa la API: cuesta (tope de 1 USD por investigación).

Uso: python -m investigacion.coordinador [--si] [--pregunta TEXTO] [--desde AAAA-MM-DD] [--hasta AAAA-MM-DD]

Diseño híbrido (C, decisión del usuario): el FLUJO va en código y un modelo solo decide la segunda vuelta.
  1. Primera vuelta, en paralelo: datos con dos encargos enfocados (qué cambió; entregas) y tickets.
  2. Cada salida se valida en código (salidas.py); si no es válida, un reintento en la MISMA conversación con las fallas
     concretas (como en la 4.7). Si vuelve a fallar, se sigue sin ella y se anota en la cobertura.
  3. Revisión (subagente `revision`, sin herramientas): pide de 0 a 2 verificaciones concretas a los investigadores.
  4. Segunda vuelta, en paralelo, con esas verificaciones. Nunca hay una tercera (MAX_VUELTAS).
  5. Síntesis con los hallazgos de las dos vueltas (los de la segunda, marcados `vuelta: 2`) y después redacción.
Límites en código: tope de costo por investigación (se reparte entre las corridas en paralelo y, si se alcanza, se
detiene y lo dice en la cobertura) y máximo de vueltas. Todo queda en registros/investigacion/<fecha-hora>-coordinador/.
`correr` se inyecta: las pruebas usan subagentes falsos, sin API.
"""

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

from agente.configuracion import inspeccionar
from mcp_investigacion.consultas import ErrorArranqueInvestigacion, fecha_de_corte

from . import probar
from .encargos import (EN_QUE_FIJARSE_ENFOQUE, EN_QUE_FIJARSE_PRUEBA, EN_QUE_FIJARSE_VERIFICACION, PERIODO_PRUEBA,
                       PREGUNTA_PRUEBA, Encargo, armar_encargo)
from .probar import REGISTROS, Corrida
from .salidas import NOMBRE_TIPO, TIPOS_FALLA, ErrorSalidaSubagente, extraer_json, tipo_de_falla, validar
from .subagentes import INVESTIGADORES, SUBAGENTES, TOPE_COSTO_USD, comprobar_herramientas, opciones

TOPE_INVESTIGACION_USD = 1.0  # Toda la investigación; cada corrida además tiene su max_budget_usd
MAX_VUELTAS = 2  # Primera vuelta + una segunda con las verificaciones de la revisión

# Primera vuelta: (clave del paso, subagente, enfoque)
PRIMERA_VUELTA = (("datos·que_cambio", "datos", "que_cambio"), ("datos·entregas", "datos", "entregas"),
                  ("tickets", "tickets", None))

MENSAJE_REINTENTO = (
    "Tu respuesta anterior no cumple el formato del encargo. Estas son las fallas:\n{fallas}\n\n"
    "Relee el encargo y lo que devolvieron tus herramientas, y responde de nuevo SOLO con la salida completa en el "
    "formato pedido. Lo que estaba bien, mantenlo; corrige lo que dicen las fallas."
)

Correr = Callable[..., Awaitable[Corrida]]


@dataclass
class Paso:
    clave: str
    subagente: str
    vuelta: int | None  # 1 o 2 para los investigadores; None para revisión, síntesis y redacción
    enfoque: str | None = None
    verificacion: dict | None = None  # {"motivo", "encargo"} de la revisión (vuelta 2)
    salida: Any = None
    intentos: int = 0
    costo_usd: float = 0.0
    fallas: list[str] = field(default_factory=list)  # Las del último intento
    # #84: un elemento por intento ({"intento", "valida", "fallas"}): las fallas de un intento que se corrigió no se pierden
    historial: list[dict] = field(default_factory=list)
    fuentes_vistas: dict[str, str] = field(default_factory=dict)
    resultados_vistos: dict[str, dict] = field(default_factory=dict)  # 5.4: fuente_id → resultado de la herramienta
    llamadas_modelo: int = 0
    fin: str | None = None

    @property
    def valida(self) -> bool:
        return self.salida is not None

    def resumen(self) -> dict:
        return {"clave": self.clave, "subagente": self.subagente, "vuelta": self.vuelta, "enfoque": self.enfoque,
                "verificacion": self.verificacion, "valida": self.valida, "intentos": self.intentos,
                "costo_usd": round(self.costo_usd, 6), "llamadas_modelo": self.llamadas_modelo, "fin": self.fin,
                "fallas": self.fallas, "historial": self.historial}


@dataclass
class Investigacion:
    pregunta: str
    periodo: tuple[str, str]
    hoy: str
    tope_usd: float
    carpeta: Path
    pasos: list[Paso] = field(default_factory=list)
    verificaciones: list[dict] = field(default_factory=list)  # Las que pidió la revisión, con su motivo
    cobertura: list[str] = field(default_factory=list)
    informe: str | None = None

    @property
    def costo_total(self) -> float:
        return sum(p.costo_usd for p in self.pasos)

    def reintentos_por_tipo(self) -> tuple[int, dict[str, int]]:
        """Cuántos reintentos hubo y, por tipo de falla, en cuántos de ellos apareció (#84)."""
        reintentos, tipos = 0, {t: 0 for t in TIPOS_FALLA}
        for p in self.pasos:
            for h in p.historial:
                if not h["valida"] and h["intento"] < p.intentos:  # Un intento fallido al que siguió otro
                    reintentos += 1
                    for t in {tipo_de_falla(f) for f in h["fallas"]}:
                        tipos[t] += 1
        return reintentos, tipos

    def resumen(self) -> dict:
        return {"pregunta": self.pregunta, "periodo": list(self.periodo), "hoy": self.hoy, "tope_usd": self.tope_usd,
                "max_vueltas": MAX_VUELTAS, "costo_total_usd": round(self.costo_total, 6),
                "pasos": [p.resumen() for p in self.pasos], "verificaciones": self.verificaciones,
                "cobertura": self.cobertura, "informe": self.informe is not None}


class _Coordinador:
    def __init__(self, inv: Investigacion, correr: Correr):
        self.inv, self.correr = inv, correr

    # ---- Un paso: correr, validar, un reintento, registrar ----

    def _encargo(self, subagente: str, en_que_fijarse: tuple[str, ...], **extra) -> str:
        desde, hasta = self.inv.periodo
        return armar_encargo(Encargo(subagente=subagente, pregunta=self.inv.pregunta, desde=desde, hasta=hasta,
                                     en_que_fijarse=en_que_fijarse, hoy=self.inv.hoy, **extra))

    def _carpeta(self, paso: Paso, sufijo: str = "") -> Path:
        numero = self.inv.pasos.index(paso) + 1
        return self.inv.carpeta / f"{numero:02d}-{paso.clave.replace('·', '-')}{sufijo}"

    def _guardar(self, paso: Paso, sufijo: str, encargo: str, corrida: Corrida, salida: Any, error: str | None,
                 fuentes: dict[str, str], resultados: dict[str, dict] | None) -> None:
        probar._guardar(self._carpeta(paso, sufijo), paso.subagente, encargo, corrida, salida, error, fuentes,
                        resultados)

    def _guardar_intento1(self, paso: Paso, texto: str) -> None:
        """#84: la salida del primer intento, junto al paso, para comparar con la del reintento."""
        if paso.subagente == "redaccion":
            nombre, contenido = "salida_intento1.md", texto
        else:
            try:
                nombre, contenido = "salida_intento1.json", json.dumps(extraer_json(paso.subagente, texto),
                                                                       ensure_ascii=False, indent=2)
            except ErrorSalidaSubagente:
                nombre, contenido = "salida_intento1.txt", texto
        (self._carpeta(paso) / nombre).write_text(contenido, encoding="utf-8")

    async def _paso(self, paso: Paso, encargo: str, tope_corrida: float, recibidos: dict | None = None,
                    fuentes_recibidas: dict[str, str] | None = None,
                    resultados_recibidos: dict[str, dict] | None = None) -> Paso:
        investigador = bool(SUBAGENTES[paso.subagente].herramientas)
        texto, reanudar, sufijo = encargo, None, ""
        while True:
            paso.intentos += 1
            corrida = await self.correr(paso.subagente, texto, tope_usd=tope_corrida, reanudar=reanudar)
            paso.costo_usd += corrida.costo_usd or 0.0
            paso.llamadas_modelo += len(corrida.mensajes_modelo)
            paso.fin = corrida.fin
            paso.fuentes_vistas.update(corrida.fuentes_vistas)  # Las del reintento se suman: misma conversación
            paso.resultados_vistos.update(corrida.resultados_vistos)
            # 5.4: cada número se verifica contra los resultados; los investigadores, contra los suyos; síntesis y
            # redacción, contra los de toda la cadena
            resultados = paso.resultados_vistos if investigador else resultados_recibidos or {}
            error = None
            try:
                paso.salida = validar(paso.subagente, corrida.texto_final, fuentes_vistas=set(paso.fuentes_vistas),
                                      hallazgos_recibidos=recibidos, resultados=resultados)
                paso.fallas = []
            except ErrorSalidaSubagente as e:
                paso.fallas, error = e.fallas, e.a_json()
            paso.historial.append({"intento": paso.intentos, "valida": paso.valida, "fallas": list(paso.fallas)})
            self._guardar(paso, sufijo, texto, corrida, paso.salida, error,
                          paso.fuentes_vistas if investigador else fuentes_recibidas or {},
                          None if investigador else resultados)
            if paso.valida or paso.intentos > 1:
                break
            if not corrida.sesion or self.inv.costo_total >= self.inv.tope_usd:
                break  # Sin sesión no hay conversación que seguir; sin presupuesto, no se reintenta
            self._guardar_intento1(paso, corrida.texto_final)
            texto = MENSAJE_REINTENTO.format(fallas="\n".join(f"- {f}" for f in paso.fallas))
            reanudar, sufijo = corrida.sesion, "-reintento"
        if not paso.valida:
            detalle = "; ".join(paso.fallas[:3]) + (" …" if len(paso.fallas) > 3 else "")
            self.inv.cobertura.append(f"{paso.clave}: salida inválida tras {paso.intentos} intento(s), se siguió sin "
                                      f"ella (fin: {paso.fin}; {detalle})")
        return paso

    # ---- Una fase: varios pasos en paralelo, con el tope repartido ----

    async def _fase(self, nombre: str, trabajos: list[tuple[Paso, str, dict | None, dict | None, dict | None]]
                    ) -> list[Paso] | None:
        restante = self.inv.tope_usd - self.inv.costo_total
        if restante <= 0:
            self.inv.cobertura.append(f"Se alcanzó el tope de {self.inv.tope_usd} USD antes de {nombre} "
                                      f"(gastado: {self.inv.costo_total:.4f} USD): no se corrió ni lo que sigue.")
            return None
        tope_corrida = min(TOPE_COSTO_USD, restante / len(trabajos))
        for paso, *_ in trabajos:
            self.inv.pasos.append(paso)  # Antes de correr: el número de carpeta sigue el orden del plan
        return list(await asyncio.gather(*(self._paso(paso, encargo, tope_corrida, recibidos, fuentes, resultados)
                                           for paso, encargo, recibidos, fuentes, resultados in trabajos)))

    # ---- El flujo ----

    def _hallazgos(self) -> tuple[dict, dict[str, str], dict[str, dict]]:
        """Los hallazgos válidos de los investigadores, por paso, y las fuentes y los resultados (5.4) vistos en sus
        corridas."""
        hallazgos, fuentes, resultados = {}, {}, {}
        for p in self.inv.pasos:
            if p.subagente in INVESTIGADORES and p.valida:
                marca = {"subagente": p.subagente, "vuelta": p.vuelta}
                if p.enfoque:
                    marca["enfoque"] = p.enfoque
                if p.verificacion:
                    marca["verificacion"] = p.verificacion["motivo"]
                hallazgos[p.clave] = {**marca, **p.salida}
                fuentes.update(p.fuentes_vistas)
                resultados.update(p.resultados_vistos)
        return hallazgos, fuentes, resultados

    async def _receptor(self, nombre: str, recibidos: dict, fuentes: dict[str, str],
                        resultados: dict[str, dict]) -> Paso | None:
        paso = Paso(clave=nombre, subagente=nombre, vuelta=None)
        encargo = self._encargo(nombre, EN_QUE_FIJARSE_PRUEBA[nombre], hallazgos=recibidos, fuentes=fuentes)
        hechos = await self._fase(nombre, [(paso, encargo, recibidos, fuentes, resultados)])
        return hechos[0] if hechos else None

    async def investigar(self) -> Investigacion:
        # 1. Primera vuelta, en paralelo
        trabajos = []
        for clave, subagente, enfoque in PRIMERA_VUELTA:
            fijarse = EN_QUE_FIJARSE_ENFOQUE[enfoque] if enfoque else EN_QUE_FIJARSE_PRUEBA[subagente]
            trabajos.append((Paso(clave=clave, subagente=subagente, vuelta=1, enfoque=enfoque),
                             self._encargo(subagente, fijarse, enfoque=enfoque), None, None, None))
        if await self._fase("la primera vuelta", trabajos) is None:
            return self.inv
        hallazgos, fuentes, resultados = self._hallazgos()
        if not hallazgos:
            self.inv.cobertura.append("Ningún investigador entregó una salida válida: no hay nada que revisar ni "
                                      "sintetizar.")
            return self.inv

        # 2. Revisión: decide la segunda vuelta (lo único que decide un modelo)
        revision = await self._receptor("revision", hallazgos, fuentes, resultados)
        if revision is None:
            return self.inv
        if revision.valida:
            self.inv.verificaciones = revision.salida["verificaciones"]
        else:
            self.inv.cobertura.append("Sin segunda vuelta: la revisión no entregó una salida válida.")

        # 3. Segunda vuelta, en paralelo (MAX_VUELTAS: nunca una tercera)
        if self.inv.verificaciones and MAX_VUELTAS >= 2:
            trabajos = []
            for i, v in enumerate(self.inv.verificaciones, start=1):
                paso = Paso(clave=f"{v['subagente']}·verificacion-{i}", subagente=v["subagente"], vuelta=2,
                            verificacion={"motivo": v["motivo"], "encargo": v["encargo"]})
                texto = f"Motivo: {v['motivo'].strip()}\n\nQué medir: {v['encargo'].strip()}"
                trabajos.append((paso, self._encargo(v["subagente"], EN_QUE_FIJARSE_VERIFICACION, verificacion=texto),
                                 None, None, None))
            if await self._fase("la segunda vuelta", trabajos) is None:
                return self.inv
            hallazgos, fuentes, resultados = self._hallazgos()

        # 4. Síntesis y 5. redacción
        sintesis = await self._receptor("sintesis", hallazgos, fuentes, resultados)
        if sintesis is None:
            return self.inv
        if not sintesis.valida:
            self.inv.cobertura.append("Sin informe: la síntesis no entregó una salida válida.")
            return self.inv
        redaccion = await self._receptor("redaccion", sintesis.salida, fuentes, resultados)
        if redaccion is not None and redaccion.valida:
            self.inv.informe = redaccion.salida
        elif redaccion is not None:
            self.inv.cobertura.append("Sin informe: la redacción no entregó una salida válida.")
        return self.inv


async def investigar(pregunta: str, periodo: tuple[str, str], *, correr: Correr = probar.correr,
                     hoy: str | None = None, tope_usd: float = TOPE_INVESTIGACION_USD,
                     carpeta: Path | None = None) -> Investigacion:
    """Corre la investigación completa y la registra. `correr` se inyecta (las pruebas usan subagentes falsos)."""
    carpeta = carpeta or REGISTROS / f"{datetime.now():%Y-%m-%d_%H%M%S}-coordinador"
    carpeta.mkdir(parents=True, exist_ok=True)
    inv = Investigacion(pregunta=pregunta, periodo=periodo, hoy=hoy or fecha_de_corte(), tope_usd=tope_usd,
                        carpeta=carpeta)
    try:
        await _Coordinador(inv, correr).investigar()
    finally:  # Aunque algo falle a mitad, queda lo que se hizo y lo que costó
        if inv.informe:
            (carpeta / "informe.md").write_text(inv.informe, encoding="utf-8")
        (carpeta / "resumen.json").write_text(json.dumps(inv.resumen(), ensure_ascii=False, indent=2),
                                              encoding="utf-8")
        # 5.4: todos los resultados que vio la investigación, para revisar cada número a mano
        todos = {i: r for p in inv.pasos for i, r in p.resultados_vistos.items()}
        (carpeta / probar.ARCHIVO_RESULTADOS).write_text(json.dumps(dict(sorted(todos.items())), ensure_ascii=False,
                                                                    indent=2), encoding="utf-8")
    return inv


# ---- Comando ----

def _plan(pregunta: str, periodo: tuple[str, str], hoy: str) -> str:
    vuelta1 = "\n".join(f"    - {clave}" + (f" (enfoque: {enfoque})" if enfoque else "")
                        for clave, _, enfoque in PRIMERA_VUELTA)
    return (f"Pregunta: {pregunta}\nPeríodo: {periodo[0]} a {periodo[1]} · fecha del análisis: {hoy}\n"
            f"Plan:\n  1. Primera vuelta, en paralelo:\n{vuelta1}\n"
            "  2. Cada salida se valida; si no es válida, un reintento en la misma conversación.\n"
            "  3. Revisión: pide de 0 a 2 verificaciones.\n"
            "  4. Segunda vuelta, en paralelo, con las verificaciones (máximo de vueltas: "
            f"{MAX_VUELTAS}).\n  5. Síntesis y redacción.\n"
            f"Tope: {TOPE_INVESTIGACION_USD} USD en total (y {TOPE_COSTO_USD} USD por corrida).")


async def _comprobar_todos() -> list[str]:
    nombres = list(SUBAGENTES)
    vistos = await asyncio.gather(*(inspeccionar(opciones(n)) for n in nombres))
    return [f"{n}: " + "; ".join(p) for n, (h, s) in zip(nombres, vistos) if (p := comprobar_herramientas(n, h, s))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Investigación con el coordinador (usa la API: cuesta).")
    parser.add_argument("--pregunta", default=PREGUNTA_PRUEBA)
    parser.add_argument("--desde", default=PERIODO_PRUEBA[0])
    parser.add_argument("--hasta", default=PERIODO_PRUEBA[1])
    parser.add_argument("--si", action="store_true", help="No pedir confirmación.")
    args = parser.parse_args(argv)
    periodo = (args.desde, args.hasta)
    try:
        hoy = fecha_de_corte()
    except ErrorArranqueInvestigacion as e:
        print(e, file=sys.stderr)
        return 1
    print("Comprobando sin costo las herramientas de los subagentes…")
    if problemas := asyncio.run(_comprobar_todos()):
        print("No corre:\n" + "\n".join(f"- {p}" for p in problemas), file=sys.stderr)
        return 1
    print("Cada subagente ve exactamente sus herramientas.\n")
    print(_plan(args.pregunta, periodo, hoy))
    if not args.si and input("\nEsto llama a la API. ¿Investigar? (s/n) ").strip().lower() != "s":
        print("No se corrió.")
        return 0
    inv = asyncio.run(investigar(args.pregunta, periodo, hoy=hoy))
    print("\n" + (inv.informe or "(sin informe)"))
    reintentos, tipos = inv.reintentos_por_tipo()
    por_tipo = ", ".join(f"{NOMBRE_TIPO[t]}: {n}" for t, n in tipos.items() if n)
    print(f"\nCosto total: {inv.costo_total:.4f} USD · pasos: {len(inv.pasos)} · verificaciones: "
          f"{len(inv.verificaciones)} · reintentos: {reintentos}" + (f" ({por_tipo})" if por_tipo else ""))
    for v in inv.verificaciones:
        print(f"  - {v['subagente']}: {v['motivo']}")
    if inv.cobertura:
        print("Cobertura:\n" + "\n".join(f"  - {c}" for c in inv.cobertura))
    print(f"Guardado en {inv.carpeta}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
