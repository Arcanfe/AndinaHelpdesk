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
detiene y lo dice en la cobertura) y máximo de vueltas.
Fallas (5.5, bitácora #86): una excepción de la API se clasifica (transitoria: un reintento tras una espera corta;
permanente: sin reintento) y el paso queda `fallo` sin tumbar la investigación; un fin por tope de turnos o de
presupuesto deja el paso `incompleto` (su salida, si es válida, se usa como parcial); los errores de herramienta se
cuentan y el investigador debe decirlos en no_cubierto. La cobertura llega a síntesis y redacción, y el informe la
muestra en "Alcance de esta investigación". Todo queda en registros/investigacion/<fecha-hora>-coordinador/.
`correr` se inyecta: las pruebas usan subagentes falsos, sin API.
"""

import argparse
import asyncio
import json
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

from agente.configuracion import inspeccionar
from mcp_investigacion.consultas import VARIABLE_FALLAR, ErrorArranqueInvestigacion, fecha_de_corte

from . import probar
from .encargos import (EN_QUE_FIJARSE_ENFOQUE, EN_QUE_FIJARSE_PRUEBA, EN_QUE_FIJARSE_VERIFICACION, PERIODO_PRUEBA,
                       PREGUNTA_PRUEBA, Encargo, armar_encargo)
from .fallas import FINES_INCOMPLETOS, PERMANENTE, FallaCorrida, clasificar
from .probar import REGISTROS, Corrida
from .salidas import (ERRORES_DE_COBERTURA, NOMBRE_TIPO, TIPOS_FALLA, ErrorSalidaSubagente, extraer_json,
                      tipo_de_falla, validar)
from .subagentes import (DEL_COORDINADOR, INVESTIGADORES, MODELO, MODELO_SONNET, SUBAGENTES, TOPE_COSTO_USD,
                         comprobar_herramientas, opciones)

TOPE_INVESTIGACION_USD = 1.0  # Toda la investigación; cada corrida además tiene su max_budget_usd
MAX_VUELTAS = 2  # Primera vuelta + una segunda con las verificaciones de la revisión
ESPERA_TRANSITORIA_S = 5.0  # 5.5: antes del único reintento de una falla transitoria de la API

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
    # 5.5 (#86)
    parcial: bool = False  # Terminó por un tope con una salida válida: se usa, marcada como parcial
    falla: dict | None = None  # {clase, tipo, mensaje, intentado, intento}: la corrida no terminó (excepción o API)
    fallas_api: list[dict] = field(default_factory=list)  # Cada falla de la API, también las que se recuperaron
    errores_herramienta: dict[str, dict[str, int]] = field(default_factory=dict)  # herramienta → tipo → n
    cobertura_recibida: tuple[str, ...] | None = None  # Síntesis y redacción: la que trajo su encargo

    @property
    def valida(self) -> bool:
        """Hay una salida que se puede usar (también la parcial de un paso incompleto)."""
        return self.salida is not None

    @property
    def estado(self) -> str:
        if self.falla is not None:
            return "fallo"
        if self.fin in FINES_INCOMPLETOS:
            return "incompleto"
        return "valido" if self.valida else "invalido"

    @property
    def intentado(self) -> str:
        """Qué encargo se intentó, en una línea (el texto completo queda en encargo.md de su carpeta)."""
        if self.enfoque:
            return f"{self.subagente}, con el enfoque {self.enfoque}"
        if self.verificacion:
            return f"{self.subagente}, verificación: {self.verificacion['motivo']}"
        return self.subagente

    def resumen(self) -> dict:
        return {"clave": self.clave, "subagente": self.subagente, "vuelta": self.vuelta, "enfoque": self.enfoque,
                "verificacion": self.verificacion, "estado": self.estado, "valida": self.valida,
                "parcial": self.parcial, "intentos": self.intentos, "costo_usd": round(self.costo_usd, 6),
                "llamadas_modelo": self.llamadas_modelo, "fin": self.fin, "fallas": self.fallas,
                "historial": self.historial, "falla": self.falla, "fallas_api": self.fallas_api,
                "errores_herramienta": self.errores_herramienta, "cobertura_recibida": self.cobertura_recibida}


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
    modelos: dict[str, str] = field(default_factory=dict)  # 5.6: subagente → modelo, solo los que cambian
    tipo: str = "coordinador"  # 5.6: "coordinador" o "unico" (la línea base de un solo agente)
    duracion_s: float | None = None  # 5.6: para el tiempo del reporte de la evaluación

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
                "cobertura": self.cobertura, "informe": self.informe is not None,
                "tipo": self.tipo, "duracion_s": self.duracion_s,
                # 5.6: el modelo de cada subagente que corrió (el corrector separa las configuraciones con esto)
                "modelos": {n: self.modelos.get(n) or SUBAGENTES[n].modelo or MODELO
                            for n in sorted({p.subagente for p in self.pasos})}}


class _Coordinador:
    def __init__(self, inv: Investigacion, correr: Correr, espera: float = ESPERA_TRANSITORIA_S):
        self.inv, self.correr, self.espera = inv, correr, espera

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
            try:
                corrida = await self._correr_seguro(paso, texto, tope_corrida, reanudar)
            except FallaCorrida as f:
                self._registrar_falla(paso, f, texto, sufijo)
                return paso
            paso.costo_usd += corrida.costo_usd or 0.0
            paso.llamadas_modelo += len(corrida.mensajes_modelo)
            paso.fin = corrida.fin
            paso.fuentes_vistas.update(corrida.fuentes_vistas)  # Las del reintento se suman: misma conversación
            paso.resultados_vistos.update(corrida.resultados_vistos)
            for herramienta, por_tipo in corrida.errores_por_herramienta.items():  # 5.5: se suman entre intentos
                suma = paso.errores_herramienta.setdefault(herramienta, {})
                for tipo, n in por_tipo.items():
                    suma[tipo] = suma.get(tipo, 0) + n
            # 5.4: cada número se verifica contra los resultados; los investigadores, contra los suyos; síntesis y
            # redacción, contra los de toda la cadena
            resultados = paso.resultados_vistos if investigador else resultados_recibidos or {}
            error = None
            try:
                paso.salida = validar(paso.subagente, corrida.texto_final, fuentes_vistas=set(paso.fuentes_vistas),
                                      hallazgos_recibidos=recibidos, resultados=resultados,
                                      errores_herramienta=paso.errores_herramienta if investigador else None,
                                      cobertura=paso.cobertura_recibida)
                paso.fallas = []
            except ErrorSalidaSubagente as e:
                paso.fallas, error = e.fallas, e.a_json()
            paso.historial.append({"intento": paso.intentos, "valida": paso.valida, "fallas": list(paso.fallas)})
            self._guardar(paso, sufijo, texto, corrida, paso.salida, error,
                          paso.fuentes_vistas if investigador else fuentes_recibidas or {},
                          None if investigador else resultados)
            if paso.valida or paso.intentos > 1:
                break
            if corrida.fin in FINES_INCOMPLETOS:
                break  # 5.5: un tope no se arregla reintentando (pide más turnos o más presupuesto)
            if not corrida.sesion or self.inv.costo_total >= self.inv.tope_usd:
                break  # Sin sesión no hay conversación que seguir; sin presupuesto, no se reintenta
            self._guardar_intento1(paso, corrida.texto_final)
            texto = MENSAJE_REINTENTO.format(fallas="\n".join(f"- {f}" for f in paso.fallas))
            reanudar, sufijo = corrida.sesion, "-reintento"
        detalle = "; ".join(paso.fallas[:3]) + (" …" if len(paso.fallas) > 3 else "")
        if paso.estado == "incompleto":
            paso.parcial = paso.valida
            self.inv.cobertura.append(
                f"{paso.clave}: terminó por un tope ({paso.fin}); se usa su salida como parcial: puede faltarle lo "
                "que no alcanzó a investigar." if paso.valida else
                f"{paso.clave}: terminó por un tope ({paso.fin}) sin una salida válida; se siguió sin ella ({detalle})")
        elif not paso.valida:
            self.inv.cobertura.append(f"{paso.clave}: salida inválida tras {paso.intentos} intento(s), se siguió sin "
                                      f"ella (fin: {paso.fin}; {detalle})")
        self._cobertura_herramientas(paso)
        return paso

    # ---- Fallas (5.5, bitácora #86) ----

    async def _correr_seguro(self, paso: Paso, texto: str, tope_corrida: float, reanudar: str | None) -> Corrida:
        """Una corrida que no tumba la investigación: una falla transitoria se reintenta UNA vez, tras una espera
        corta; una permanente (o la transitoria que se repite) se lanza como FallaCorrida."""
        for intento_api in (1, 2):
            try:
                # 5.6: `modelo` solo si la investigación lo cambia para ese subagente (los falsos no lo reciben)
                extra = {"modelo": m} if (m := self.inv.modelos.get(paso.subagente)) else {}
                return await self.correr(paso.subagente, texto, tope_usd=tope_corrida, reanudar=reanudar, **extra)
            except Exception as e:  # CancelledError no es Exception: cancelar sigue cancelando
                falla = clasificar(e)
                paso.fallas_api.append({**falla.a_dict(), "intento_api": intento_api})
                if not falla.transitoria or intento_api == 2:
                    raise falla from e
            await asyncio.sleep(self.espera)
        raise AssertionError("inalcanzable")

    def _registrar_falla(self, paso: Paso, f: FallaCorrida, texto: str, sufijo: str) -> None:
        paso.falla = {**f.a_dict(), "intentado": paso.intentado, "intento": paso.intentos}
        carpeta = self._carpeta(paso, sufijo)
        carpeta.mkdir(parents=True, exist_ok=True)
        (carpeta / "encargo.md").write_text(texto, encoding="utf-8")
        (carpeta / "falla.json").write_text(json.dumps(paso.falla, ensure_ascii=False, indent=2), encoding="utf-8")
        self.inv.cobertura.append(f"{paso.clave}: falló ({f.clase}, {f.tipo}) y no se pudo hacer: {paso.intentado}. "
                                  f"{f.mensaje}")
        self._cobertura_herramientas(paso)

    def _cobertura_herramientas(self, paso: Paso) -> None:
        """Herramientas que no se pudieron usar (no_disponible, transitorio, interno): lo que dependía de ellas no se
        buscó. Los errores de validación no entran: son del modelo, que corrige la llamada (decisión del usuario)."""
        for herramienta, por_tipo in sorted(paso.errores_herramienta.items()):
            cuenta = {t: n for t, n in por_tipo.items() if t in ERRORES_DE_COBERTURA}
            if cuenta:
                n = sum(cuenta.values())
                self.inv.cobertura.append(f"{paso.clave}: la herramienta {herramienta} devolvió error {n} "
                                          f"{'vez' if n == 1 else 'veces'} ({', '.join(sorted(cuenta))}): lo que "
                                          "dependía de ella no se pudo buscar.")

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
        # 5.5: return_exceptions: un paso que se rompe (un error del código) no se lleva a los que terminaron
        hechos = await asyncio.gather(*(self._paso(paso, encargo, tope_corrida, recibidos, fuentes, resultados)
                                        for paso, encargo, recibidos, fuentes, resultados in trabajos),
                                      return_exceptions=True)
        for (paso, *_), hecho in zip(trabajos, hechos):
            if isinstance(hecho, BaseException):
                paso.salida = None
                paso.falla = {"clase": PERMANENTE, "tipo": "interno", "mensaje": f"{type(hecho).__name__}: {hecho}",
                              "intentado": paso.intentado, "intento": paso.intentos}
                self.inv.cobertura.append(f"{paso.clave}: error interno del coordinador ({type(hecho).__name__}); se "
                                          f"siguió sin este paso: {paso.intentado}.")
        return [paso for paso, *_ in trabajos]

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
                if p.parcial:
                    marca["parcial"] = True  # 5.5: terminó por un tope; puede faltarle algo
                hallazgos[p.clave] = {**marca, **p.salida}
                fuentes.update(p.fuentes_vistas)
                resultados.update(p.resultados_vistos)
        return hallazgos, fuentes, resultados

    async def _receptor(self, nombre: str, recibidos: dict, fuentes: dict[str, str],
                        resultados: dict[str, dict]) -> Paso | None:
        # 5.5: síntesis y redacción reciben la cobertura (lo que no se pudo hacer hasta aquí)
        cobertura = tuple(self.inv.cobertura) if nombre in ("sintesis", "redaccion") and self.inv.cobertura else None
        paso = Paso(clave=nombre, subagente=nombre, vuelta=None, cobertura_recibida=cobertura)
        encargo = self._encargo(nombre, EN_QUE_FIJARSE_PRUEBA[nombre], hallazgos=recibidos, fuentes=fuentes,
                                cobertura=cobertura)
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
        elif revision.estado != "fallo":  # Si falló, _registrar_falla ya lo anotó
            self.inv.cobertura.append("Sin segunda vuelta: la revisión no entregó una salida válida.")
        else:
            self.inv.cobertura.append("Sin segunda vuelta: la revisión falló.")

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
            self.inv.cobertura.append("Sin informe: la síntesis no entregó una salida válida."
                                      if sintesis.estado != "fallo" else "Sin informe: la síntesis falló.")
            return self.inv
        redaccion = await self._receptor("redaccion", sintesis.salida, fuentes, resultados)
        if redaccion is not None and redaccion.valida:
            self.inv.informe = redaccion.salida
        elif redaccion is not None:
            self.inv.cobertura.append("Sin informe: la redacción no entregó una salida válida."
                                      if redaccion.estado != "fallo" else "Sin informe: la redacción falló.")
        return self.inv


async def investigar(pregunta: str, periodo: tuple[str, str], *, correr: Correr = probar.correr,
                     hoy: str | None = None, tope_usd: float = TOPE_INVESTIGACION_USD,
                     carpeta: Path | None = None, espera: float = ESPERA_TRANSITORIA_S,
                     modelos: dict[str, str] | None = None) -> Investigacion:
    """Corre la investigación completa y la registra. `correr` se inyecta (las pruebas usan subagentes falsos);
    `espera`, los segundos antes de reintentar una falla transitoria (las pruebas usan 0); `modelos` (5.6),
    subagente → modelo para los que no usan el de su definición (el experimento con Sonnet en datos)."""
    carpeta = carpeta or REGISTROS / f"{datetime.now():%Y-%m-%d_%H%M%S}-coordinador"
    carpeta.mkdir(parents=True, exist_ok=True)
    inv = Investigacion(pregunta=pregunta, periodo=periodo, hoy=hoy or fecha_de_corte(), tope_usd=tope_usd,
                        carpeta=carpeta, modelos=dict(modelos or {}))
    inicio = time.monotonic()
    try:
        await _Coordinador(inv, correr, espera).investigar()
    finally:  # Aunque algo falle a mitad, queda lo que se hizo y lo que costó
        guardar_investigacion(inv, inicio)
    return inv


def guardar_investigacion(inv: Investigacion, inicio: float) -> None:
    """informe.md (si hay), resumen.json y resultados.json en la carpeta de la investigación (también la del único)."""
    inv.duracion_s = round(time.monotonic() - inicio, 1)
    carpeta = inv.carpeta
    if inv.informe:
        (carpeta / "informe.md").write_text(inv.informe, encoding="utf-8")
    (carpeta / "resumen.json").write_text(json.dumps(inv.resumen(), ensure_ascii=False, indent=2), encoding="utf-8")
    # 5.4: todos los resultados que vio la investigación, para revisar cada número a mano
    todos = {i: r for p in inv.pasos for i, r in p.resultados_vistos.items()}
    (carpeta / probar.ARCHIVO_RESULTADOS).write_text(json.dumps(dict(sorted(todos.items())), ensure_ascii=False,
                                                                indent=2), encoding="utf-8")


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
    nombres = list(DEL_COORDINADOR)  # 5.6: el único no es del coordinador
    vistos = await asyncio.gather(*(inspeccionar(opciones(n)) for n in nombres))
    return [f"{n}: " + "; ".join(p) for n, (h, s) in zip(nombres, vistos) if (p := comprobar_herramientas(n, h, s))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Investigación con el coordinador (usa la API: cuesta).")
    parser.add_argument("--pregunta", default=PREGUNTA_PRUEBA)
    parser.add_argument("--desde", default=PERIODO_PRUEBA[0])
    parser.add_argument("--hasta", default=PERIODO_PRUEBA[1])
    parser.add_argument("--modelo-datos", default=MODELO,
                        help=f"Modelo del subagente de datos (5.6). Por defecto {MODELO}; el experimento: "
                             f"{MODELO_SONNET}.")
    parser.add_argument("--si", action="store_true", help="No pedir confirmación.")
    args = parser.parse_args(argv)
    periodo = (args.desde, args.hasta)
    modelos = {"datos": args.modelo_datos} if args.modelo_datos != MODELO else {}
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
    if modelos:
        print(f"Modelo de datos: {modelos['datos']} (los demás, {MODELO}).")
    if fallar := os.environ.get(VARIABLE_FALLAR):
        print(f"\n⚠️  Inyección de fallas activa ({VARIABLE_FALLAR}): {fallar} devolverá siempre no_disponible.")
    if not args.si and input("\nEsto llama a la API. ¿Investigar? (s/n) ").strip().lower() != "s":
        print("No se corrió.")
        return 0
    inv = asyncio.run(investigar(args.pregunta, periodo, hoy=hoy, modelos=modelos))
    print("\n" + (inv.informe or "(sin informe)"))
    reintentos, tipos = inv.reintentos_por_tipo()
    por_tipo = ", ".join(f"{NOMBRE_TIPO[t]}: {n}" for t, n in tipos.items() if n)
    print(f"\nCosto total: {inv.costo_total:.4f} USD · pasos: {len(inv.pasos)} · verificaciones: "
          f"{len(inv.verificaciones)} · reintentos: {reintentos}" + (f" ({por_tipo})" if por_tipo else ""))
    for v in inv.verificaciones:
        print(f"  - {v['subagente']}: {v['motivo']}")
    for p in inv.pasos:
        if p.estado != "valido":
            motivo = (f"{p.falla['clase']}, {p.falla['tipo']}" if p.falla else
                      ("parcial" if p.parcial else f"fin: {p.fin}") if p.estado == "incompleto" else
                      f"{len(p.fallas)} falla(s)")
            print(f"  · {p.clave}: {p.estado} ({motivo})")
    if inv.cobertura:
        print("Cobertura:\n" + "\n".join(f"  - {c}" for c in inv.cobertura))
    print(f"Guardado en {inv.carpeta}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
