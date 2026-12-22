"""Hooks del agente (etapas 3.4b y 3.6, bitácora #48 y #50). Son callbacks de Python que el SDK llama en este proceso.

- Confirmación (PreToolUse sobre procesar_reembolso y, desde la 4.3a, cancelar_pedido): el programa le pregunta al
  cliente en la consola, sin pasar por el modelo. Solo "s" deja seguir; cualquier otra respuesta bloquea. Es la
  garantía en código; el prompt solo pide. Para la cancelación muestra estado y monto solo si el pedido es del email
  que se verificó en esta conversación (bitácora #58): si no, pregunta sin datos.
- Identidad (PostToolUse sobre verificar_identidad, 4.3a): guarda el email de la última verificación sin error. Solo
  lo usa la confirmación de la cancelación, para no mostrar datos de un pedido ajeno.
- Reverificación (PreToolUse sobre verificar_identidad, solo al reanudar o bifurcar): el email y el pedido tienen que
  venir de lo que el cliente escribió después de reanudar, no del historial.
- Resources (PreToolUse sobre ListMcpResourcesTool y ReadMcpResourceTool, etapa 4.1, bitácora #55): solo el
  servidor andina. Defensa en profundidad: strict_mcp_config ya deja solo ese servidor.
- Auditoría (PostToolUse y PostToolUseFailure): una línea JSON por herramienta usada, en un archivo (nunca stdout),
  con una lista blanca de datos de entrada y sin las respuestas de las herramientas.

No llama a la API: lo prueban `tests/test_agente_hooks.py` y `tests/test_agente_sesiones.py`.
"""

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Awaitable, Callable

from asistente.herramientas import monto_reembolso_cancelacion
from pedidos import (
    EstadoPedido,
    Pedido,
    RepositorioPedidosSQL,
    RepositorioReembolsosSQL,
    normalizar_email,
    obtener_pedido,
)

PREFIJO = "mcp__andina__"
HERRAMIENTA_REEMBOLSO = f"{PREFIJO}procesar_reembolso"
HERRAMIENTA_CANCELAR = f"{PREFIJO}cancelar_pedido"
# Las que piden confirmación en la consola: mueven dinero o cambian un pedido.
HERRAMIENTAS_CONFIRMADAS: tuple[str, ...] = (HERRAMIENTA_REEMBOLSO, HERRAMIENTA_CANCELAR)
HERRAMIENTA_VERIFICAR = f"{PREFIJO}verificar_identidad"

# Herramientas integradas del Agent SDK para resources MCP. `server` es opcional al listar (sin él lista los de todos
# los servidores) y obligatorio al leer.
HERRAMIENTA_LISTAR_RECURSOS = "ListMcpResourcesTool"
HERRAMIENTA_LEER_RECURSO = "ReadMcpResourceTool"
HERRAMIENTAS_RECURSOS: tuple[str, ...] = (HERRAMIENTA_LISTAR_RECURSOS, HERRAMIENTA_LEER_RECURSO)

RUTA_AUDITORIA = Path(__file__).resolve().parent.parent / "registros" / "agente_auditoria.log"

PREGUNTA = "¿Confirmas reembolsar {monto} COP del {pedido} por '{motivo}'? (s/n) "
PREGUNTA_CANCELAR = "¿Confirmas cancelar el {pedido}{estado} por '{motivo}'?{reembolso} (s/n) "

# Lo que recibe Claude si el cliente no confirma. No incluye la respuesta del cliente: el modelo solo sabe que no
# confirmó.
MENSAJE_NO_CONFIRMADO = (
    "El cliente no confirmó el reembolso en la consola: no se registró nada. Dile que el reembolso no se hizo y no "
    "vuelvas a usar procesar_reembolso salvo que el cliente lo pida de nuevo."
)

MENSAJE_CANCELACION_NO_CONFIRMADA = (
    "El cliente no confirmó la cancelación en la consola: no se canceló el pedido ni se registró ningún reembolso. "
    "Dile que la cancelación no se hizo y no vuelvas a usar cancelar_pedido salvo que el cliente lo pida de nuevo."
)

# Lo que recibe Claude si intenta verificar con datos del historial en una conversación reanudada o bifurcada.
MENSAJE_REVERIFICAR = (
    "Esta conversación se reanudó y la verificación anterior ya no vale. Pídele al cliente que escriba de nuevo su "
    "email y el número de uno de sus pedidos, y verifica con lo que responda. No uses los datos de los mensajes "
    "anteriores ni se los menciones."
)

# Lo que recibe Claude si pide resources de otro servidor (o sin indicar servidor).
MENSAJE_RECURSO_BLOQUEADO = (
    "Solo puedes listar y leer los resources del servidor 'andina' (la política de reembolsos y las preguntas "
    "frecuentes). Vuelve a intentarlo con server='andina'."
)

# Lista blanca de la auditoría: por herramienta, qué datos de entrada se guardan. Lo que no está aquí no se guarda.
CAMPOS_AUDITADOS: dict[str, tuple[str, ...]] = {
    "verificar_identidad": ("email", "numero_pedido"),
    "buscar_pedidos": ("estado", "desde", "hasta"),
    "contar_pedidos_por_estado": ("desde", "hasta"),
    "obtener_detalle_pedido": ("numero",),
    "procesar_reembolso": ("numero", "monto", "motivo"),
    "cancelar_pedido": ("numero", "motivo"),
    # Ni resumen, ni intentado, ni sugerencia (texto libre) ni contacto (dato personal): basta con el ticket.
    "escalar_a_humano": ("categoria", "numero"),
    HERRAMIENTA_LISTAR_RECURSOS: ("server",),
    HERRAMIENTA_LEER_RECURSO: ("server", "uri"),
}
MAX_MOTIVO = 200

Preguntar = Callable[[str], Awaitable[str]]


async def preguntar_en_consola(texto: str) -> str:
    """Pregunta en la consola sin bloquear el bucle del SDK (que sigue atendiendo al CLI mientras tanto)."""
    return await asyncio.to_thread(input, texto)


# --- Auditoría -----------------------------------------------------------------


class Auditoria:
    """Registro de auditoría en un archivo, una línea JSON por evento. Nunca escribe en stdout ni stderr."""

    def __init__(self, ruta: Path = RUTA_AUDITORIA):
        self.ruta = Path(ruta)

    def registrar(self, evento: dict[str, Any]) -> None:
        linea = json.dumps({"fecha": datetime.now().isoformat(timespec="seconds"), **evento}, ensure_ascii=False)
        try:
            self.ruta.parent.mkdir(parents=True, exist_ok=True)
            with self.ruta.open("a", encoding="utf-8") as archivo:
                archivo.write(linea + "\n")
        except OSError:
            pass  # La auditoría no debe tumbar la conversación con el cliente.


def nombre_corto(herramienta: str) -> str:
    return herramienta.removeprefix(PREFIJO)


def enmascarar_email(email: Any) -> str:
    """marta.salazar@example.com → m***@example.com: basta para reconocer intentos sin guardar el email entero."""
    texto = str(email)
    usuario, arroba, dominio = texto.partition("@")
    if not arroba or not usuario:
        return "***"
    return f"{usuario[0]}***@{dominio}"


def entrada_auditada(herramienta: str, entrada: dict[str, Any]) -> dict[str, Any]:
    """Solo los campos de la lista blanca, con el email enmascarado y el motivo recortado."""
    resultado: dict[str, Any] = {}
    for campo in CAMPOS_AUDITADOS.get(nombre_corto(herramienta), ()):
        if campo not in entrada or entrada[campo] is None:
            continue
        valor = entrada[campo]
        if campo == "email":
            valor = enmascarar_email(valor)
        elif campo == "motivo":
            valor = str(valor)[:MAX_MOTIVO]
        resultado[campo] = valor
    return resultado


def tipo_de_error(respuesta: Any) -> str | None:
    """El `tipo` de nuestro JSON de error ({"error": {"tipo": ...}}) dentro de la respuesta, o None si no hay error.

    La respuesta de una herramienta MCP puede llegar como texto, como lista de bloques de texto o como un dict con
    `content` / `isError`: se revisan las tres formas.
    """
    if isinstance(respuesta, str):
        try:
            return tipo_de_error(json.loads(respuesta))
        except (json.JSONDecodeError, RecursionError):
            return None
    if isinstance(respuesta, list):
        for bloque in respuesta:
            if (tipo := tipo_de_error(bloque)) is not None:
                return tipo
        return None
    if isinstance(respuesta, dict):
        error = respuesta.get("error")
        if isinstance(error, dict):
            return str(error.get("tipo", "desconocido"))
        for clave in ("text", "content"):
            if clave in respuesta and (tipo := tipo_de_error(respuesta[clave])) is not None:
                return tipo
        if respuesta.get("isError") or respuesta.get("is_error"):
            return "desconocido"
    return None


def crear_hook_auditoria(auditoria: Auditoria):
    """Callback para PostToolUse y PostToolUseFailure. Siempre devuelve {}: registra, no decide."""

    async def hook_auditoria(datos: dict[str, Any], tool_use_id: str | None, contexto: Any) -> dict:
        herramienta = datos.get("tool_name", "")
        if datos.get("hook_event_name") == "PostToolUseFailure":
            tipo = tipo_de_error(datos.get("error", "")) or "fallo"
        else:
            tipo = tipo_de_error(datos.get("tool_response"))  # Se lee, pero nunca se guarda: trae datos personales
        auditoria.registrar({
            "evento": "herramienta",
            "sesion": datos.get("session_id"),
            "herramienta": nombre_corto(herramienta),
            "entrada": entrada_auditada(herramienta, datos.get("tool_input") or {}),
            "error": tipo is not None,
            "tipo_error": tipo,
            "duracion_ms": datos.get("duration_ms"),
        })
        return {}

    return hook_auditoria


# --- Confirmación del reembolso --------------------------------------------------


def formatear_monto(monto: Any) -> str:
    """300000 → 300.000. Si no es un número entero, tal como vino (la herramienta lo rechazará)."""
    try:
        valor = Decimal(str(monto))
    except InvalidOperation:
        return str(monto)
    if not valor.is_finite() or valor != valor.to_integral_value():
        return str(monto)
    return f"{int(valor):,}".replace(",", ".")


def texto_confirmacion(entrada: dict[str, Any]) -> str:
    return PREGUNTA.format(
        monto=formatear_monto(entrada.get("monto")),
        pedido=entrada.get("numero", "?"),
        motivo=entrada.get("motivo", ""),
    )


@dataclass
class IdentidadAgente:
    """Email de la última verificación sin error en esta conversación del agente. La identidad de verdad vive en la
    Sesion del proceso MCP; esta copia solo decide si la confirmación puede mostrar datos de un pedido (#58).
    Una conversación reanudada o bifurcada crea opciones nuevas, y con ellas una IdentidadAgente vacía (#50)."""

    email: str | None = None


def crear_hook_identidad(identidad: IdentidadAgente):
    """Callback PostToolUse sobre verificar_identidad: guarda el email solo si la herramienta no devolvió error.

    Un fallo posterior no lo borra, igual que en la Sesion (un fallo no quita una identidad ya verificada).
    """

    async def hook_identidad(datos: dict[str, Any], tool_use_id: str | None, contexto: Any) -> dict:
        if datos.get("tool_name") != HERRAMIENTA_VERIFICAR:
            return {}
        email = (datos.get("tool_input") or {}).get("email")
        if isinstance(email, str) and email.strip() and tipo_de_error(datos.get("tool_response")) is None:
            identidad.email = email
        return {}

    return hook_identidad


def datos_de_cancelacion(numero: Any, email_verificado: str | None, ruta_bd: Path) -> tuple[Pedido, Decimal] | None:
    """(pedido, monto que se reembolsaría) si el pedido es del email verificado; si no, None.

    Solo lee la base. Sin verificación, con un pedido ajeno o inexistente, o si la lectura falla, devuelve None y la
    confirmación pregunta sin datos: así nunca muestra el estado ni el total de un pedido de otra persona.
    """
    if not email_verificado or not isinstance(numero, str):
        return None
    try:
        pedido = obtener_pedido(numero, repositorio=RepositorioPedidosSQL(ruta_bd))
        if pedido is None or normalizar_email(pedido.cliente.email) != normalizar_email(email_verificado):
            return None
        reembolsos = RepositorioReembolsosSQL(ruta_bd).obtener_por_pedido(pedido.numero)
    except Exception:  # Base no disponible, etc.: se pregunta sin datos (la herramienta decidirá)
        return None
    ya_reembolsado = sum((r.monto for r in reembolsos), Decimal("0"))
    return pedido, monto_reembolso_cancelacion(pedido, ya_reembolsado)


def texto_confirmacion_cancelacion(entrada: dict[str, Any], datos: tuple[Pedido, Decimal] | None) -> str:
    estado = reembolso = ""
    if datos is not None:
        pedido, monto = datos
        if pedido.estado == EstadoPedido.PAGADO:
            estado = f" (pagado, total {formatear_monto(pedido.total)} COP)"
            reembolso = f" Se reembolsarán {formatear_monto(monto)} COP."
        else:
            estado = f" ({pedido.estado.value})"
            if pedido.estado == EstadoPedido.PENDIENTE:
                reembolso = " No hay pago que reembolsar."
    return PREGUNTA_CANCELAR.format(
        pedido=entrada.get("numero", "?"), estado=estado, motivo=entrada.get("motivo", ""), reembolso=reembolso
    )


def _bloquear(motivo: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": motivo,
        }
    }


def crear_hook_confirmacion(
    preguntar: Preguntar = preguntar_en_consola,
    auditoria: Auditoria | None = None,
    identidad: IdentidadAgente | None = None,
    ruta_bd: Path | None = None,
):
    """Callback PreToolUse: antes de procesar_reembolso o cancelar_pedido, el cliente confirma en la consola. Solo "s"
    deja seguir.

    Con "s" devuelve {} (sin opinión): la llamada sigue el flujo normal de permisos, sin saltarse ninguna regla.
    Cualquier otra respuesta, o un error al preguntar, la bloquea (deny).
    Para cancelar, `identidad` y `ruta_bd` permiten mostrar estado y monto de un pedido propio; sin ellos, pregunta
    sin datos.
    """

    async def hook_confirmacion(datos: dict[str, Any], tool_use_id: str | None, contexto: Any) -> dict:
        herramienta = datos.get("tool_name", "")
        if herramienta not in HERRAMIENTAS_CONFIRMADAS:
            return {}  # Segunda capa: el matcher ya filtra, pero ninguna otra herramienta debe preguntar.
        entrada = datos.get("tool_input") or {}
        if herramienta == HERRAMIENTA_CANCELAR:
            email = identidad.email if identidad is not None else None
            cancelacion = datos_de_cancelacion(entrada.get("numero"), email, ruta_bd) if ruta_bd else None
            texto = texto_confirmacion_cancelacion(entrada, cancelacion)
            negado = MENSAJE_CANCELACION_NO_CONFIRMADA
        else:
            texto = texto_confirmacion(entrada)
            negado = MENSAJE_NO_CONFIRMADO
        try:
            respuesta = await preguntar(texto)
        except (Exception, KeyboardInterrupt):  # stdin cerrado, Ctrl+C...: no hay confirmación
            respuesta = ""
        confirmado = str(respuesta).strip().lower() == "s"
        if auditoria is not None:
            auditoria.registrar({
                "evento": "confirmacion",
                "sesion": datos.get("session_id"),
                "herramienta": nombre_corto(herramienta),
                "entrada": entrada_auditada(herramienta, entrada),
                "confirmado": confirmado,
            })
        return {} if confirmado else _bloquear(negado)

    return hook_confirmacion


# --- Resources solo de andina (etapa 4.1) -------------------------------------------


def crear_hook_recursos(servidor: str, auditoria: Auditoria | None = None):
    """Callback PreToolUse para listar y leer resources: solo deja pasar `server` == `servidor`.

    Bloquea otro servidor y también un listado sin `server`, que listaría los resources de todos los servidores.
    """

    async def hook_recursos(datos: dict[str, Any], tool_use_id: str | None, contexto: Any) -> dict:
        herramienta = datos.get("tool_name", "")
        if herramienta not in HERRAMIENTAS_RECURSOS:
            return {}  # Segunda capa: el matcher ya filtra.
        entrada = datos.get("tool_input") or {}
        if entrada.get("server") == servidor:
            return {}
        if auditoria is not None:
            auditoria.registrar({
                "evento": "recurso_bloqueado",
                "sesion": datos.get("session_id"),
                "herramienta": herramienta,
                "entrada": entrada_auditada(herramienta, entrada),
            })
        return _bloquear(MENSAJE_RECURSO_BLOQUEADO)

    return hook_recursos


# --- Reverificación al reanudar (etapa 3.6) ----------------------------------------

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_NUMERO = re.compile(r"(?<!\w)(?:ped[\s-]*)?(\d+)(?!\w)")


def datos_escritos_por_el_cliente(entrada: dict[str, Any], mensajes: list[str]) -> bool:
    """True si el email Y el número de pedido de la llamada aparecen en estos mensajes del cliente.

    El número se compara por su valor: "PED-0001", "ped 1" y "1" son el mismo pedido.
    """
    texto = "\n".join(mensajes).lower()
    email = str(entrada.get("email", "")).strip().lower()
    pedido = _NUMERO.fullmatch(str(entrada.get("numero_pedido", "")).strip().lower())
    if not email or pedido is None:
        return False
    emails = set(_EMAIL.findall(texto))
    # Sin los emails: el "1" de ana.1@example.com no es un número de pedido.
    numeros = {int(n) for n in _NUMERO.findall(_EMAIL.sub(" ", texto))}
    return email in emails and int(pedido.group(1)) in numeros


def crear_hook_reverificacion(mensajes: list[str], auditoria: Auditoria | None = None):
    """Callback PreToolUse para conversaciones reanudadas o bifurcadas (bitácora #50).

    `mensajes` es la lista viva de lo que el cliente ha escrito desde que se reanudó: la llena la consola. El
    historial trae el email y el pedido de antes; sin este control, Claude podría verificarse solo con ellos.
    Un bloqueo no gasta un intento de verificación, porque la llamada no llega al servidor.
    """

    async def hook_reverificacion(datos: dict[str, Any], tool_use_id: str | None, contexto: Any) -> dict:
        herramienta = datos.get("tool_name", "")
        if herramienta != HERRAMIENTA_VERIFICAR:
            return {}
        entrada = datos.get("tool_input") or {}
        if datos_escritos_por_el_cliente(entrada, mensajes):
            return {}
        if auditoria is not None:
            auditoria.registrar({
                "evento": "reverificacion_bloqueada",
                "sesion": datos.get("session_id"),
                "herramienta": nombre_corto(herramienta),
                "entrada": entrada_auditada(herramienta, entrada),
            })
        return _bloquear(MENSAJE_REVERIFICAR)

    return hook_reverificacion
