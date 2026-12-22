"""Herramientas que Claude puede usar durante el chat.

Cada herramienta expone una función de la aplicación. Para agregar una nueva:
  1. Escribir su definición (nombre, descripción, input_schema) en DEFINICIONES.
  2. Escribir la función que la ejecuta y registrarla en _EJECUTORES.
"""

import json
import logging
import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

import config
from base_datos import ErrorBaseDatos
from pedidos import (
    CATEGORIAS_ESCALADO,
    EstadoCambiado,
    EstadoPedido,
    Handoff,
    HandoffInvalido,
    Pedido,
    Reembolso,
    RepositorioCancelaciones,
    RepositorioCancelacionesSQL,
    RepositorioIntentos,
    RepositorioIntentosSQL,
    RepositorioPedidos,
    RepositorioPedidosSQL,
    RepositorioReembolsos,
    RepositorioReembolsosSQL,
    RepositorioTickets,
    RepositorioTicketsSQL,
    consultar_pedidos,
    hash_email,
    numero_ticket,
    obtener_pedido,
)

from .sesion import MAX_ESCALADOS_POR_SESION, MAX_INTENTOS_VERIFICACION, Sesion

LIMITE_REEMBOLSO_SIN_SUPERVISOR = Decimal("800000")  # COP
PLAZO_REEMBOLSO_DIAS = 30  # Días desde la fecha de entrega; el día 30 todavía se permite
# Cancelaciones (etapa 4.3a, bitácora #53 y #58): solo antes del envío. Si el pedido está pagado, se reembolsa el total,
# sin plazo ni regla de retornables, pero con LIMITE_REEMBOLSO_SIN_SUPERVISOR.
ESTADOS_CANCELABLES: tuple[EstadoPedido, ...] = (EstadoPedido.PENDIENTE, EstadoPedido.PAGADO)
# Reembolso de pedidos ya cancelados (etapa 4.3b, bitácora #59). Simplificación: "pagado" lo decide el método de pago.
# Estos métodos se pagan al recibir, así que un pedido cancelado con ellos no tuvo pago; cualquier otro método, sí.
# Riesgo aceptado: un pedido pendiente con otro método que se cancela (4.3a) queda como "pagado" (#59).
METODOS_SIN_PAGO_PREVIO: tuple[str, ...] = ("contraentrega",)

# Intentos fallidos por email, en la base y entre sesiones (etapa 4.2, bitácora #56). Con MAX_FALLOS_POR_EMAIL fallos
# dentro de VENTANA_FALLOS, la verificación con ese email se rechaza sin comparar los datos. El contador por sesión
# (MAX_INTENTOS_VERIFICACION, #45) se mantiene aparte.
MAX_FALLOS_POR_EMAIL = 5
VENTANA_FALLOS = timedelta(minutes=15)

# Registro de errores internos. Va a stderr: en el MCP, stdout es el canal del protocolo.
log = logging.getLogger("asistente.herramientas")

# De dónde salen los datos. Para usar los repositorios en memoria basta con cambiar estas líneas.
_repo_pedidos: RepositorioPedidos = RepositorioPedidosSQL(config.RUTA_BD)
_repo_reembolsos: RepositorioReembolsos = RepositorioReembolsosSQL(config.RUTA_BD)
_repo_tickets: RepositorioTickets = RepositorioTicketsSQL(config.RUTA_BD)
_repo_intentos: RepositorioIntentos = RepositorioIntentosSQL(config.RUTA_BD)
_repo_cancelaciones: RepositorioCancelaciones = RepositorioCancelacionesSQL(config.RUTA_BD)

# Qué día es hoy para las reglas de plazo. Las pruebas la reemplazan por una fecha fija (tests/conftest.py).
_hoy: Callable[[], date] = date.today
# Fecha y hora actuales para la ventana de intentos fallidos. Las pruebas la reemplazan para simular el paso del tiempo.
_ahora: Callable[[], datetime] = datetime.now

DEFINICIONES: list[dict[str, Any]] = [
    {
        "name": "verificar_identidad",
        "description": (
            "Verifica la identidad del cliente con el email con el que compró y el número de uno de sus pedidos. "
            "Si coinciden, la conversación queda asociada a ese cliente y devuelve su nombre; si no, devuelve un "
            "error 'Los datos no coinciden' sin decir cuál dato falló. Úsala antes de cualquier otra herramienta, "
            "en cuanto el cliente dé los dos datos; si falta alguno, pídeselo primero. Nunca identifiques al "
            "cliente solo por su nombre. Tras varios intentos fallidos, la verificación se bloquea en la conversación, "
            "y un email con demasiados intentos fallidos se bloquea por un tiempo."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "email": {"type": "string", "description": "Email con el que el cliente hizo sus compras."},
                "numero_pedido": {"type": "string", "description": "Número de uno de sus pedidos, ej. PED-0001."},
            },
            "required": ["email", "numero_pedido"],
            "additionalProperties": False,
        },
    },
    {
        "name": "buscar_pedidos",
        "description": (
            "Lista los pedidos del cliente verificado y devuelve un resumen de cada uno "
            "(número, fecha, cliente, estado, total). Úsala cuando el cliente quiere ver sus pedidos. "
            "El estado y el rango de fechas son opcionales y sirven para acotar el resultado. Si el cliente "
            "solo quiere saber cuántos pedidos tiene en cada estado, usa contar_pedidos_por_estado. "
            "Requiere haber verificado la identidad con verificar_identidad."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "estado": {
                    "type": "string",
                    "enum": [e.value for e in EstadoPedido],
                    "description": "Estado del pedido.",
                },
                "desde": {"type": "string", "description": "Fecha inicial inclusiva, formato YYYY-MM-DD."},
                "hasta": {"type": "string", "description": "Fecha final inclusiva, formato YYYY-MM-DD."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "obtener_detalle_pedido",
        "description": (
            "Devuelve el detalle completo de un pedido del cliente verificado: cliente y contacto, productos (indicando si cada uno "
            "es retornable), total, método de pago, dirección de envío, número de guía, fecha de entrega "
            "estimada, fecha real de entrega (null si aún no se ha entregado), los reembolsos ya hechos "
            "(monto, motivo y fecha de cada uno), el total reembolsado, el estado del reembolso "
            "(estado_reembolso: ninguno, parcial o total), cuánto se puede reembolsar todavía por este canal "
            "(disponible_para_reembolso, ya calculado con todas las reglas), el motivo cuando ese disponible es 0 "
            "(motivo_no_disponible: no entregado, cancelado sin pago, fuera de plazo, productos no retornables, límite sin "
            "supervisor, etc.; null si hay disponible) y el último día para pedir un reembolso "
            "(reembolsable_hasta; null sin fecha de entrega). Para explicarle al cliente por qué no se puede "
            "reembolsar, usa motivo_no_disponible. "
            "Úsala cuando se conoce el número exacto del pedido (ej. PED-0002). Un pedido que no es del cliente "
            "verificado responde como no encontrado. Requiere haber verificado la identidad."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "numero": {"type": "string", "description": "Número del pedido, ej. PED-0002."},
            },
            "required": ["numero"],
            "additionalProperties": False,
        },
    },
    {
        "name": "contar_pedidos_por_estado",
        "description": (
            "Cuenta cuántos pedidos tiene el cliente verificado en cada estado (pendiente, pagado, enviado, "
            "entregado, cancelado, devuelto) y devuelve el conteo por estado, incluidos los que tienen 0, y el "
            "total. Úsala cuando el cliente pregunta cuántos pedidos tiene o cuántos hay en cierto estado "
            "(ej. '¿cuántos pedidos tengo pendientes?'). No devuelve los pedidos: para verlos usa "
            "buscar_pedidos, y para el detalle de uno usa obtener_detalle_pedido. El rango de fechas es "
            "opcional. Requiere haber verificado la identidad."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "desde": {"type": "string", "description": "Fecha inicial inclusiva, formato YYYY-MM-DD."},
                "hasta": {"type": "string", "description": "Fecha final inclusiva, formato YYYY-MM-DD."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "procesar_reembolso",
        "description": (
            "Registra un reembolso para un pedido del cliente verificado y devuelve la confirmación: ok, mensaje, número del "
            "pedido, monto reembolsado, motivo y fecha del registro. Úsala solo cuando el cliente pida "
            "explícitamente reembolsar un pedido, indicando monto y motivo. Antes de usarla conviene "
            "consultar obtener_detalle_pedido para ver el estado del pedido, lo ya reembolsado y "
            "disponible_para_reembolso (con motivo_no_disponible si es 0). Solo se reembolsan pedidos "
            "entregados, dentro del plazo desde la entrega y hasta el valor de los productos retornables, o "
            "pedidos cancelados que ya se pagaron (hasta su total, sin plazo ni regla de productos retornables). En "
            "los dos casos se aplica el límite sin supervisor. "
            "Si una regla de negocio lo impide, devuelve un error que explica el motivo y no registra nada."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "numero": {"type": "string", "description": "Número del pedido, ej. PED-0001."},
                "monto": {"type": "number", "description": "Monto a reembolsar en pesos colombianos (COP)."},
                "motivo": {"type": "string", "description": "Motivo del reembolso."},
            },
            "required": ["numero", "monto", "motivo"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cancelar_pedido",
        "description": (
            "Cancela un pedido del cliente verificado y devuelve la confirmación: ok, mensaje, número del pedido, "
            "estado nuevo y el reembolso registrado (null si no hubo). Úsala solo cuando el cliente pida "
            "explícitamente cancelar un pedido, con un motivo. Solo se cancelan pedidos pendientes o pagados, es "
            "decir, todavía sin enviar. Si el pedido está pagado, la cancelación registra a la vez un reembolso del "
            "total del pedido; a ese reembolso no se le aplican el plazo ni la regla de productos retornables, pero "
            "sí el límite sin supervisor. Antes de usarla, consulta obtener_detalle_pedido, resume al cliente el "
            "pedido, su estado y si se le reembolsará el total, y espera su confirmación explícita. Si el reembolso "
            "supera el límite sin supervisor, no cancela nada: escala con escalar_a_humano, categoría "
            "supera_autoridad. Si una regla de negocio lo impide, devuelve un error que explica el motivo y no "
            "cambia nada."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "numero": {"type": "string", "description": "Número del pedido, ej. PED-0001."},
                "motivo": {"type": "string", "description": "Motivo de la cancelación, con palabras del cliente."},
            },
            "required": ["numero", "motivo"],
            "additionalProperties": False,
        },
    },
    {
        "name": "escalar_a_humano",
        "description": (
            "Escala el caso a una persona del equipo: registra un ticket escalado con un resumen para quien lo "
            "reciba y devuelve el número de ticket (ej. TCK-0004) para dárselo al cliente. Úsala cuando el cliente "
            "pide hablar con una persona, cuando lo que pide supera lo que se puede hacer por este canal (por "
            "ejemplo, un reembolso que requiere supervisor), cuando la política no cubre el caso, cuando no se puede "
            "verificar su identidad o cuando no hay avance tras varios intentos. No la uses si el caso se puede "
            "resolver con las otras herramientas, aunque el cliente esté molesto, ni para saltarse una regla clara. "
            "Funciona sin identidad verificada: en ese caso pide antes al cliente un email o teléfono de contacto "
            "y envíalo en contacto. Con identidad verificada, el pedido (si se indica) debe ser del cliente."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "categoria": {
                    "type": "string",
                    "enum": list(CATEGORIAS_ESCALADO),
                    "description": (
                        "La causa de fondo por la que se escala, aunque el cliente también pida una persona. "
                        "supera_autoridad: la política sí cubre la acción, pero el monto o la acción superan lo que "
                        "puedes hacer solo (ej. un reembolso válido que pasa el límite sin supervisor). "
                        "fuera_de_politica: la política no contempla la situación y no hay una regla que alguien "
                        "pueda solo aprobar (ej. un producto no retornable que llegó "
                        "defectuoso). Para decidir entre esas dos: si existe una "
                        "regla que lo permite con aprobación, es supera_autoridad; si no existe regla, es "
                        "fuera_de_politica. identidad_no_verificable: no se pudo verificar al cliente. sin_avance: "
                        "varios intentos sin resolver. solicitud_cliente: pidió una persona y no aplica ninguna de "
                        "las anteriores."
                    ),
                },
                "resumen": {"type": "string", "description": "Lo que pidió el cliente, en una o dos frases."},
                "intentado": {"type": "string", "description": "Lo que ya se hizo o se consultó en la conversación."},
                "sugerencia": {"type": "string", "description": "El siguiente paso sugerido para la persona."},
                "numero": {"type": "string", "description": "Número del pedido relacionado, ej. PED-0005 (opcional)."},
                "contacto": {
                    "type": "string",
                    "description": (
                        "Email o teléfono que dio el cliente para que lo contacten. Obligatorio si su identidad "
                        "no está verificada."
                    ),
                },
            },
            "required": ["categoria", "resumen", "intentado", "sugerencia"],
            "additionalProperties": False,
        },
    },
]


class ErrorHerramienta(Exception):
    """Error que se le devuelve a Claude para que corrija la llamada o informe al cliente.

    Por defecto es de validación (dato mal escrito o faltante). Las subclases cambian `tipo` y `reintentable`.
    El chat y el MCP lo serializan igual con `a_json()`.
    """

    tipo: str = "validacion"
    reintentable: bool = False

    def a_json(self) -> str:
        """El mismo JSON de error para todas las puertas (chat y MCP)."""
        return json.dumps(
            {"error": {"tipo": self.tipo, "reintentable": self.reintentable, "mensaje": str(self)}},
            ensure_ascii=False,
        )


class PedidoNoEncontrado(ErrorHerramienta):
    """El pedido pedido no existe. Reintentar con el mismo dato no sirve."""

    tipo = "no_encontrado"


class ReglaBloqueada(ErrorHerramienta):
    """Una regla de negocio impidió ejecutar la acción. La interfaz debe mostrarlo."""

    tipo = "regla_negocio"


class IdentidadRequerida(ErrorHerramienta):
    """La herramienta necesita un cliente verificado y la sesión no lo tiene. Reintentar igual no sirve."""

    tipo = "identidad_requerida"


class VerificacionFallida(ErrorHerramienta):
    """verificar_identidad no aceptó los datos, o la verificación ya está bloqueada en la sesión.

    Un solo tipo para los dos casos: Claude debe pedirle al cliente que revise sus datos, o informar el bloqueo;
    nunca reintentar con los mismos datos.
    """

    tipo = "verificacion_fallida"


MENSAJE_IDENTIDAD_REQUERIDA = (
    "Primero hay que verificar la identidad del cliente: pídele el email con el que compró y el número de uno de "
    "sus pedidos (ej. PED-0001), y usa verificar_identidad."
)
MENSAJE_VERIFICACION_BLOQUEADA = (
    "La verificación de identidad quedó bloqueada en esta conversación por demasiados intentos fallidos. "
    "No se pueden consultar ni modificar pedidos en esta conversación."
)
# Genérico a propósito: igual exista o no el email, y sin repetirlo (4.2, bitácora #56).
MENSAJE_EMAIL_BLOQUEADO = (
    "No se puede verificar la identidad con ese email por ahora, por demasiados intentos fallidos. Pide al cliente "
    "que lo intente más tarde, u ofrécele pasar su caso a una persona del equipo."
)
MENSAJE_DATOS_NO_COINCIDEN = (
    "Los datos no coinciden. Pide al cliente que revise su email y el número de pedido. Intentos restantes: {restantes}."
)

# Herramientas que se pueden usar sin cliente verificado. Todas las demás lo exigen (una nueva queda protegida).
# escalar_a_humano: quien no puede verificarse también necesita una salida; sin identidad no toca la base (#49).
_SIN_IDENTIDAD = {"verificar_identidad", "escalar_a_humano"}


class ErrorTransitorio(ErrorHerramienta):
    """Falla temporal (por ejemplo, la base de datos no está disponible). Se puede reintentar."""

    tipo = "transitorio"
    reintentable = True


class ErrorInterno(ErrorHerramienta):
    """Un error de programación de la app, no de quien llama. El detalle va al registro, no al mensaje."""

    tipo = "interno"


def ejecutar(nombre: str, entrada: dict[str, Any], sesion: Sesion) -> str:
    """Ejecuta la herramienta pedida por Claude y devuelve el resultado como texto JSON.

    `sesion` es la de la conversación (chat) o la del proceso (MCP): la crea la puerta, nunca Claude.
    Si falla, lanza ErrorHerramienta (o una subclase); quien llama la convierte con `a_json()`.
    Un resultado vacío (por ejemplo, 0 pedidos) no es un error.
    """
    ejecutor = _EJECUTORES.get(nombre)
    definicion = next((d for d in DEFINICIONES if d["name"] == nombre), None)
    if ejecutor is None or definicion is None:
        # Sin ejecutor o sin definición, para quien llama la herramienta no existe (mismo mensaje en los dos casos).
        raise ErrorHerramienta(f"La herramienta '{nombre}' no existe.")
    _validar_datos(definicion["input_schema"], entrada)
    if nombre not in _SIN_IDENTIDAD and not sesion.verificada:
        raise IdentidadRequerida(MENSAJE_VERIFICACION_BLOQUEADA if sesion.bloqueada else MENSAJE_IDENTIDAD_REQUERIDA)
    try:
        resultado = ejecutor(sesion, **entrada)
    except ErrorHerramienta:
        raise  # Errores esperados: ya traen su tipo.
    except (sqlite3.Error, ErrorBaseDatos) as e:
        raise ErrorTransitorio("La base de datos no está disponible; la operación no se completó.") from e
    except Exception as e:
        # Cualquier otra cosa es un error de programación, no un dato mal enviado: no se disfraza de "validacion".
        # El detalle (con traceback) va al registro; a quien llama solo le llega un mensaje genérico.
        log.exception("Error interno en la herramienta '%s' con datos %r", nombre, entrada)
        raise ErrorInterno("Ocurrió un error interno; la operación no se completó.") from e
    return json.dumps(resultado, ensure_ascii=False)


def _validar_datos(esquema: dict[str, Any], entrada: dict[str, Any]) -> None:
    """Revisa los nombres de los datos contra el input_schema de DEFINICIONES.

    Así el error dice qué dato sobra o falta y cuáles son válidos, en vez del texto de Python en inglés
    (que además mostraba el nombre interno de la función).
    """
    validos = list(esquema.get("properties", {}))

    desconocidos = [c for c in entrada if c not in validos]
    if desconocidos:
        etiqueta = "Dato desconocido" if len(desconocidos) == 1 else "Datos desconocidos"
        raise ErrorHerramienta(
            f"{etiqueta}: {', '.join(repr(c) for c in desconocidos)}. "
            f"Los datos válidos son: {', '.join(validos)}."
        )

    faltantes = [c for c in esquema.get("required", []) if c not in entrada]
    if faltantes:
        etiqueta = "Falta el dato obligatorio" if len(faltantes) == 1 else "Faltan los datos obligatorios"
        raise ErrorHerramienta(f"{etiqueta}: {', '.join(repr(c) for c in faltantes)}.")

    for campo, valor in entrada.items():
        if valor is None and campo not in esquema.get("required", []):
            continue  # Un opcional en null cuenta como no enviado, como antes.
        propiedad = esquema["properties"][campo]
        tipo = propiedad.get("type")
        if tipo in _TIPOS_JSON and not _es_del_tipo(valor, tipo):
            raise ErrorHerramienta(f"El dato '{campo}' debe ser {_TIPOS_JSON[tipo]}; se recibió {valor!r}.")
        if "enum" in propiedad and valor not in propiedad["enum"]:
            raise ErrorHerramienta(
                f"El dato '{campo}' no es válido: {valor!r}. Los valores válidos son: {', '.join(propiedad['enum'])}."
            )


_TIPOS_JSON = {"string": "un texto", "number": "un número"}


def _es_del_tipo(valor: Any, tipo: str) -> bool:
    if tipo == "string":
        return isinstance(valor, str)
    # number: int o float, pero no bool (en Python, True es un int).
    return isinstance(valor, (int, float)) and not isinstance(valor, bool)


# --- Ejecutores ---------------------------------------------------------------


def _verificar_identidad(sesion: Sesion, email: str, numero_pedido: str) -> dict:
    if sesion.bloqueada:
        raise VerificacionFallida(MENSAJE_VERIFICACION_BLOQUEADA)
    # Email bloqueado (4.2): se rechaza ANTES de comparar los datos, aunque sean correctos. Cuenta para la sesión,
    # pero no se registra en la tabla: si se registrara, reintentar mantendría bloqueado al cliente para siempre.
    ahora = _ahora().replace(microsecond=0)
    email_hash = hash_email(email, config.requerir_clave_intentos())
    if _repo_intentos.contar_posteriores(email_hash, ahora - VENTANA_FALLOS) >= MAX_FALLOS_POR_EMAIL:
        sesion.intentos_fallidos += 1
        raise VerificacionFallida(MENSAJE_EMAIL_BLOQUEADO)
    pedido = obtener_pedido(numero_pedido, repositorio=_repo_pedidos)
    if pedido is None or pedido.cliente.email.strip().lower() != email.strip().lower():
        # Mismo mensaje si el pedido no existe, si es de otro cliente o si el email no es: no da pistas.
        # Un fallo no borra una identidad ya verificada.
        _repo_intentos.registrar(email_hash, ahora)  # Exista o no el email: solo su hash y cuándo (4.2)
        sesion.intentos_fallidos += 1
        if sesion.bloqueada:
            raise VerificacionFallida(f"Los datos no coinciden. {MENSAJE_VERIFICACION_BLOQUEADA}")
        restantes = MAX_INTENTOS_VERIFICACION - sesion.intentos_fallidos
        raise VerificacionFallida(MENSAJE_DATOS_NO_COINCIDEN.format(restantes=restantes))
    # Un éxito tampoco borra los fallos del email en la base (4.2): se vencen solos con la ventana.
    # Un éxito NO reinicia intentos_fallidos: los fallos cuentan para toda la sesión. Si se reiniciaran, verificarse
    # con datos propios entre intento e intento permitiría probar datos ajenos sin fin (bitácora #45).
    sesion.cliente_id = pedido.cliente.id
    sesion.nombre = pedido.cliente.nombre
    return {
        "verificado": True,
        "nombre": pedido.cliente.nombre,
        "mensaje": f"Identidad verificada: {pedido.cliente.nombre}. Ya se pueden consultar sus pedidos.",
    }


def _buscar_pedidos(sesion: Sesion, estado=None, desde=None, hasta=None) -> dict:
    pedidos = _pedidos_del_cliente(sesion, estado=estado, desde=_fecha(desde, "desde"), hasta=_fecha(hasta, "hasta"))
    return {"cantidad": len(pedidos), "pedidos": [_resumen(p) for p in pedidos]}


def _contar_pedidos_por_estado(sesion: Sesion, desde=None, hasta=None) -> dict:
    pedidos = _pedidos_del_cliente(sesion, desde=_fecha(desde, "desde"), hasta=_fecha(hasta, "hasta"))
    conteo = {e.value: 0 for e in EstadoPedido}
    for p in pedidos:
        conteo[p.estado.value] += 1
    return {"total": len(pedidos), "por_estado": conteo}


def _obtener_detalle_pedido(sesion: Sesion, numero: str) -> dict:
    pedido = _pedido_del_cliente(sesion, numero)
    reembolsos = _repo_reembolsos.obtener_por_pedido(pedido.numero)
    ya_reembolsado = _total_reembolsado(reembolsos)
    disponible, motivo_no_disponible = _disponibilidad(pedido, ya_reembolsado)
    reembolsable_hasta = _reembolsable_hasta(pedido)
    return {
        **_detalle(pedido),
        "reembolsos": [
            {"monto": str(r.monto), "motivo": r.motivo, "fecha": r.fecha.isoformat(timespec="seconds")}
            for r in reembolsos
        ],
        "total_reembolsado": str(ya_reembolsado),
        # Calculados a partir de la tabla reembolsos; no se guardan en la base (bitácora #42 y #44).
        "estado_reembolso": _estado_reembolso(pedido, ya_reembolsado),
        "disponible_para_reembolso": str(disponible),
        "motivo_no_disponible": motivo_no_disponible,
        "reembolsable_hasta": reembolsable_hasta.isoformat() if reembolsable_hasta else None,
    }


def _procesar_reembolso(sesion: Sesion, numero: str, monto, motivo: str) -> dict:
    pedido = _pedido_del_cliente(sesion, numero)
    try:
        monto = Decimal(str(monto))
    except InvalidOperation:
        raise ErrorHerramienta(f"El monto '{monto}' no es un número válido.")
    if monto <= 0:
        raise ErrorHerramienta("El monto del reembolso debe ser mayor que cero.")
    if monto != monto.to_integral_value():
        raise ErrorHerramienta("El monto debe ser en pesos enteros, sin centavos.")
    if not motivo or not motivo.strip():
        raise ErrorHerramienta("Se requiere un motivo para el reembolso.")

    _validar_reglas_reembolso(pedido, monto)

    reembolso = Reembolso(pedido.numero, monto, motivo.strip(), datetime.now())
    _repo_reembolsos.registrar(reembolso)
    return {
        "ok": True,
        "mensaje": f"Reembolso de {monto} COP registrado para el pedido {pedido.numero}.",
        "numero_pedido": pedido.numero,
        "monto": str(monto),
        "motivo": reembolso.motivo,
        "fecha": reembolso.fecha.isoformat(timespec="seconds"),
    }


def monto_reembolso_cancelacion(pedido: Pedido, ya_reembolsado: Decimal) -> Decimal:
    """Lo que se reembolsa al cancelar: si el pedido está pagado, el total menos lo ya reembolsado (en la práctica, el
    total); si no, 0. La usan la herramienta y el hook de confirmación del agente, para que den la misma cifra."""
    if pedido.estado != EstadoPedido.PAGADO:
        return Decimal("0")
    return max(pedido.total - ya_reembolsado, Decimal("0"))


def _cancelar_pedido(sesion: Sesion, numero: str, motivo: str) -> dict:
    """Etapa 4.3a (bitácora #58). Valida en orden: del cliente, motivo, ya cancelado, estado, límite sin supervisor."""
    pedido = _pedido_del_cliente(sesion, numero)
    if not motivo or not motivo.strip():
        raise ErrorHerramienta("Se requiere un motivo para la cancelación.")
    if pedido.estado == EstadoPedido.CANCELADO:
        raise ReglaBloqueada(f"El pedido {pedido.numero} ya está cancelado; no se registró nada.")
    if pedido.estado not in ESTADOS_CANCELABLES:
        raise ReglaBloqueada(
            f"Solo se pueden cancelar pedidos pendientes o pagados (todavía sin enviar); el pedido {pedido.numero} "
            f"está '{pedido.estado.value}'. No se canceló el pedido."
        )

    ya_reembolsado = _total_reembolsado(_repo_reembolsos.obtener_por_pedido(pedido.numero))
    monto = monto_reembolso_cancelacion(pedido, ya_reembolsado)
    # Sin plazo ni regla de retornables: el producto nunca llegó. El límite sin supervisor sí aplica (#53).
    if monto > 0 and ya_reembolsado + monto > LIMITE_REEMBOLSO_SIN_SUPERVISOR:
        raise ReglaBloqueada(
            f"Cancelar el pedido {pedido.numero} reembolsaría {monto} COP, y los reembolsos que suman más de "
            f"{LIMITE_REEMBOLSO_SIN_SUPERVISOR} COP por pedido requieren aprobación de un supervisor. No se canceló "
            f"el pedido ni se registró ningún reembolso. Escala el caso con escalar_a_humano, categoría "
            f"supera_autoridad."
        )

    reembolso = None
    if monto > 0:
        reembolso = Reembolso(
            pedido.numero, monto, f"Cancelación del pedido: {motivo.strip()}", _ahora().replace(microsecond=0)
        )
    try:
        _repo_cancelaciones.cancelar(pedido.numero, pedido.estado, reembolso)
    except EstadoCambiado:
        raise ReglaBloqueada(
            f"El estado del pedido {pedido.numero} cambió mientras se cancelaba; no se registró nada. Consulta de "
            f"nuevo el detalle del pedido."
        )
    mensaje = f"Pedido {pedido.numero} cancelado."
    if reembolso is not None:
        mensaje += f" Se registró un reembolso de {monto} COP, el total pagado."
    else:
        mensaje += " No había pago que reembolsar."
    return {
        "ok": True,
        "mensaje": mensaje,
        "numero_pedido": pedido.numero,
        "estado": EstadoPedido.CANCELADO.value,
        "reembolso": str(monto) if reembolso is not None else None,
    }


def _cancelado_pagado(pedido: Pedido) -> bool | None:
    """Si un pedido cancelado se llegó a pagar, según su método de pago (4.3b, bitácora #59): None sin método
    registrado (no se puede saber), False si el método se paga al recibir (METODOS_SIN_PAGO_PREVIO), True si no."""
    if not pedido.metodo_pago or not pedido.metodo_pago.strip():
        return None
    return "".join(pedido.metodo_pago.split()).lower() not in METODOS_SIN_PAGO_PREVIO


def _validar_reglas_reembolso(pedido: Pedido, monto: Decimal) -> None:
    """Reglas de negocio. Viven en código: Claude no puede saltárselas.

    Dos casos: un pedido entregado (plazo y retornables) o uno cancelado que se pagó (4.3b: sin plazo ni retornables).
    En los dos, el total y el límite sin supervisor. El mismo orden que `_disponibilidad` (#47).
    """
    if pedido.estado not in (EstadoPedido.ENTREGADO, EstadoPedido.CANCELADO):
        raise ReglaBloqueada(
            f"Solo se pueden reembolsar pedidos en estado 'entregado', o cancelados que ya se pagaron; "
            f"el pedido {pedido.numero} está '{pedido.estado.value}'."
        )
    cancelado = pedido.estado == EstadoPedido.CANCELADO

    if cancelado:
        pagado = _cancelado_pagado(pedido)
        if pagado is None:
            raise ReglaBloqueada(
                f"El pedido {pedido.numero} está cancelado y no tiene método de pago registrado: no se puede saber si "
                f"se pagó. No se registró el reembolso de {monto} COP. Disponible para reembolso: 0 COP."
            )
        if not pagado:
            raise ReglaBloqueada(
                f"El pedido {pedido.numero} está cancelado y se pagaba {pedido.metodo_pago}: no hubo pago que "
                f"reembolsar. No se registró el reembolso de {monto} COP. Disponible para reembolso: 0 COP."
            )

    dias = None if cancelado else _dias_desde_entrega(pedido)
    if not cancelado and dias is None:
        raise ReglaBloqueada(
            f"El pedido {pedido.numero} figura como entregado, pero no tiene fecha de entrega registrada: no se "
            f"puede verificar el plazo de {PLAZO_REEMBOLSO_DIAS} días para reembolsos. No se registró el reembolso "
            f"de {monto} COP. Disponible para reembolso: 0 COP."
        )
    if not cancelado and dias > PLAZO_REEMBOLSO_DIAS:
        raise ReglaBloqueada(
            f"Los reembolsos solo se pueden pedir dentro de los {PLAZO_REEMBOLSO_DIAS} días siguientes a la "
            f"entrega. El pedido {pedido.numero} se entregó el {pedido.fecha_entrega.isoformat()} (hace {dias} "
            f"días). No se registró el reembolso de {monto} COP. Disponible para reembolso: 0 COP."
        )

    ya_reembolsado = _total_reembolsado(_repo_reembolsos.obtener_por_pedido(pedido.numero))
    disponible = pedido.total - ya_reembolsado
    if monto > disponible:
        raise ReglaBloqueada(
            f"El monto ({monto} COP) supera lo que se puede reembolsar del pedido {pedido.numero}: "
            f"total {pedido.total} COP, ya reembolsado {ya_reembolsado} COP, disponible {disponible} COP."
        )

    retornable = _valor_retornable(pedido)
    if not cancelado and ya_reembolsado + monto > retornable:
        disponible_retornable = max(retornable - ya_reembolsado, Decimal("0"))
        no_retornables = ", ".join(i.producto for i in pedido.items if not i.es_retornable)
        raise ReglaBloqueada(
            f"Solo se puede reembolsar el valor de los productos retornables del pedido {pedido.numero}: "
            f"{retornable} COP (no retornables: {no_retornables}). No se registró el reembolso de {monto} COP. "
            f"Ya reembolsado {ya_reembolsado} COP, disponible {disponible_retornable} COP."
        )

    if ya_reembolsado + monto > LIMITE_REEMBOLSO_SIN_SUPERVISOR:
        sin_supervisor = max(LIMITE_REEMBOLSO_SIN_SUPERVISOR - ya_reembolsado, Decimal("0"))
        raise ReglaBloqueada(
            f"Los reembolsos que suman más de {LIMITE_REEMBOLSO_SIN_SUPERVISOR} COP por pedido requieren "
            f"aprobación de un supervisor. No se registró el reembolso de {monto} COP. "
            f"Pedido {pedido.numero}: ya reembolsado {ya_reembolsado} COP, "
            f"sumaría {ya_reembolsado + monto} COP con este monto, "
            f"todavía se puede reembolsar sin supervisor {sin_supervisor} COP."
        )


def _total_reembolsado(reembolsos: list[Reembolso]) -> Decimal:
    """Suma de los reembolsos de un pedido. La usan el detalle y las reglas, para que siempre coincidan."""
    return sum((r.monto for r in reembolsos), Decimal("0"))


def _valor_retornable(pedido: Pedido) -> Decimal:
    """Valor de los productos retornables del pedido: el máximo que se puede reembolsar en total."""
    return sum((i.subtotal for i in pedido.items if i.es_retornable), Decimal("0"))


def _dias_desde_entrega(pedido: Pedido) -> int | None:
    """Días entre la entrega y hoy (`_hoy()`), o None si el pedido no tiene fecha de entrega."""
    if pedido.fecha_entrega is None:
        return None
    return (_hoy() - pedido.fecha_entrega).days


def _estado_reembolso(pedido: Pedido, ya_reembolsado: Decimal) -> str:
    """ninguno / parcial / total, comparando lo reembolsado con el total del pedido. No se guarda en la base."""
    if ya_reembolsado <= 0:
        return "ninguno"
    if ya_reembolsado >= pedido.total:
        return "total"
    return "parcial"


def _reembolsable_hasta(pedido: Pedido) -> date | None:
    """Último día en que se puede pedir un reembolso (el día 30 se permite), o None sin fecha de entrega."""
    if pedido.fecha_entrega is None:
        return None
    return pedido.fecha_entrega + timedelta(days=PLAZO_REEMBOLSO_DIAS)


def _disponibilidad(pedido: Pedido, ya_reembolsado: Decimal) -> tuple[Decimal, str | None]:
    """(disponible, motivo): lo máximo que se puede reembolsar por este canal sin romper ninguna regla de
    `_validar_reglas_reembolso` y, si es 0, la regla que lo impide (si no, None).

    Revisa las reglas en el mismo orden y con las mismas constantes y funciones, para que el detalle nunca prometa
    algo que se rechace ni dé un motivo distinto del que daría la regla (bitácora #47).
    """
    cero = Decimal("0")
    if pedido.estado not in (EstadoPedido.ENTREGADO, EstadoPedido.CANCELADO):
        return cero, f"no entregado: el pedido está '{pedido.estado.value}'"
    cancelado = pedido.estado == EstadoPedido.CANCELADO
    if cancelado:
        pagado = _cancelado_pagado(pedido)
        if pagado is None:
            return cero, "cancelado sin método de pago registrado: no se puede saber si se pagó"
        if not pagado:
            return cero, f"cancelado sin pago: se pagaba {pedido.metodo_pago}, no hubo pago que reembolsar"
    dias = None if cancelado else _dias_desde_entrega(pedido)
    if not cancelado and dias is None:
        return cero, (
            f"sin fecha de entrega: no se puede verificar el plazo de {PLAZO_REEMBOLSO_DIAS} días desde la entrega"
        )
    if not cancelado and dias > PLAZO_REEMBOLSO_DIAS:
        return cero, (
            f"fuera de plazo: se entregó el {pedido.fecha_entrega.isoformat()}, "
            f"el plazo venció el {_reembolsable_hasta(pedido).isoformat()}"
        )
    if ya_reembolsado >= pedido.total:
        return cero, f"total ya reembolsado: se reembolsaron {ya_reembolsado} COP de un total de {pedido.total} COP"
    # Un cancelado que se pagó se reembolsa hasta su total: sin la regla de retornables (4.3b).
    retornable = pedido.total if cancelado else _valor_retornable(pedido)
    if ya_reembolsado >= retornable:
        no_retornables = ", ".join(i.producto for i in pedido.items if not i.es_retornable)
        return cero, (
            f"productos no retornables: solo se reembolsa el valor de los retornables ({retornable} COP) y ya se "
            f"reembolsaron {ya_reembolsado} COP (no retornables: {no_retornables})"
        )
    if ya_reembolsado >= LIMITE_REEMBOLSO_SIN_SUPERVISOR:
        return cero, (
            f"límite sin supervisor alcanzado: ya se reembolsaron {ya_reembolsado} COP y más de "
            f"{LIMITE_REEMBOLSO_SIN_SUPERVISOR} COP por pedido requiere aprobación de un supervisor"
        )
    tope = min(pedido.total, retornable, LIMITE_REEMBOLSO_SIN_SUPERVISOR)
    return tope - ya_reembolsado, None


MENSAJE_CONTACTO_REQUERIDO = (
    "Para escalar sin identidad verificada se necesita un contacto: pide al cliente un email o un teléfono donde "
    "una persona lo pueda contactar y envíalo en 'contacto'."
)


def _escalar_a_humano(
    sesion: Sesion, categoria: str, resumen: str, intentado: str, sugerencia: str, numero=None, contacto=None
) -> dict:
    contacto = contacto.strip() if contacto and contacto.strip() else None  # Vacío = no enviado
    if sesion.verificada:
        # El pedido, si se indica, debe ser del cliente: uno ajeno responde igual que uno inexistente.
        pedido = _pedido_del_cliente(sesion, numero).numero if numero else None
        datos = {"identidad_verificada": True, "cliente_id": sesion.cliente_id, "pedido": pedido}
        caso = ("pedido", pedido) if pedido else ("cliente", str(sesion.cliente_id))
    else:
        # Sin identidad (nunca verificada o bloqueada): no se consulta la base. El número de pedido se guarda solo
        # como texto declarado, sin comprobar que exista: la respuesta no revela nada de la base.
        if contacto is None:
            raise ErrorHerramienta(MENSAJE_CONTACTO_REQUERIDO)
        declarado = (numero or "").strip() or None
        datos = {"identidad_verificada": False, "pedido_declarado": declarado}
        caso = ("pedido", declarado.upper()) if declarado else ("contacto", contacto.lower())
    try:
        handoff = Handoff(
            categoria=categoria, resumen=resumen, intentado=intentado, sugerencia=sugerencia, contacto=contacto, **datos
        )
    except HandoffInvalido as e:
        raise ErrorHerramienta(str(e)) from e
    if existente := sesion.escalados.get(caso):  # Antes del límite: no crea nada, así que no cuenta
        return {
            "ticket": existente,
            "estado": "escalado",
            "ya_existia": True,
            "mensaje": (
                f"Este caso ya está escalado en {existente}; si hay un dato nuevo, díselo al cliente y no crees otro "
                "ticket."
            ),
        }
    if len(sesion.escalados) >= MAX_ESCALADOS_POR_SESION:
        raise ReglaBloqueada(
            f"Ya se registraron {MAX_ESCALADOS_POR_SESION} casos escalados en esta conversación: no se registró otro. "
            "Una persona revisará los que ya están; dale al cliente los números de ticket que ya tiene."
        )
    ticket = numero_ticket(_repo_tickets.registrar_escalado(handoff))
    sesion.escalados[caso] = ticket
    return {
        "ticket": ticket,
        "estado": "escalado",
        "identidad_verificada": handoff.identidad_verificada,
        "mensaje": (
            f"Caso escalado a una persona con el ticket {ticket}. Dale este número al cliente; una persona del "
            "equipo revisará el caso. No vuelvas a intentar la acción que estaba bloqueada."
        ),
    }


def _pedidos_del_cliente(sesion: Sesion, **filtros) -> list[Pedido]:
    """Pedidos del cliente verificado de la sesión, con los filtros de consultar_pedidos."""
    pedidos = consultar_pedidos(repositorio=_repo_pedidos, **filtros)
    return [p for p in pedidos if p.cliente.id == sesion.cliente_id]


def _pedido_del_cliente(sesion: Sesion, numero: str) -> Pedido:
    """El pedido, solo si es del cliente verificado. Uno ajeno responde igual que uno inexistente."""
    pedido = obtener_pedido(numero, repositorio=_repo_pedidos)
    if pedido is None or pedido.cliente.id != sesion.cliente_id:
        raise PedidoNoEncontrado(f"No existe un pedido con número '{numero}'.")
    return pedido


_EJECUTORES: dict[str, Callable[..., dict]] = {
    "verificar_identidad": _verificar_identidad,
    "buscar_pedidos": _buscar_pedidos,
    "obtener_detalle_pedido": _obtener_detalle_pedido,
    "contar_pedidos_por_estado": _contar_pedidos_por_estado,
    "procesar_reembolso": _procesar_reembolso,
    "cancelar_pedido": _cancelar_pedido,
    "escalar_a_humano": _escalar_a_humano,
}


# --- Conversión de modelos a datos simples (JSON) -----------------------------


def _fecha(valor: str | None, campo: str) -> date | None:
    if not valor:
        return None
    try:
        return date.fromisoformat(valor)
    except ValueError:
        raise ErrorHerramienta(f"'{campo}' debe tener formato YYYY-MM-DD; se recibió '{valor}'.")


def _resumen(p: Pedido) -> dict:
    return {
        "numero": p.numero,
        "fecha": p.fecha.isoformat(),
        "cliente": p.cliente.nombre,
        "estado": p.estado.value,
        "total": str(p.total),
    }


def _detalle(p: Pedido) -> dict:
    return {
        **_resumen(p),
        "cliente": {
            "nombre": p.cliente.nombre,
            "email": p.cliente.email,
            "telefono": p.cliente.telefono,
        },
        "items": [
            {
                "producto": i.producto,
                "cantidad": i.cantidad,
                "precio_unitario": str(i.precio_unitario),
                "subtotal": str(i.subtotal),
                "es_retornable": i.es_retornable,
            }
            for i in p.items
        ],
        "metodo_pago": p.metodo_pago,
        "direccion_envio": p.direccion_envio,
        "numero_guia": p.numero_guia,
        "fecha_entrega_estimada": (
            p.fecha_entrega_estimada.isoformat() if p.fecha_entrega_estimada else None
        ),
        "fecha_entrega": p.fecha_entrega.isoformat() if p.fecha_entrega else None,
    }
