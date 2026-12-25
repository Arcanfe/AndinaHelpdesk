"""JSON Schema de la salida del revisor (etapa 6.1, bitácora #94). Una sola fuente: la CLI lo recibe con
`--json-schema` y el código lo vuelve a validar con `jsonschema`.

Severidades y categorías son **provisionales**: la 6.3 las afina con criterios y ejemplos.
"""

import json

SEVERIDADES = ("alta", "media", "baja")
CATEGORIAS = (
    "regla_de_negocio",
    "seguridad",
    "dinero",
    "error_logico",
    "manejo_de_errores",
    "pruebas",
    "otro",
)

_HALLAZGO = {
    "type": "object",
    "properties": {
        "archivo": {"type": "string", "description": "Ruta del archivo tal como aparece en el diff (sin 'b/')."},
        "linea": {
            "type": "integer",
            "minimum": 1,
            "description": "Número de línea en el archivo nuevo; debe ser una línea agregada o modificada del diff.",
        },
        "severidad": {"type": "string", "enum": list(SEVERIDADES)},
        "categoria": {"type": "string", "enum": list(CATEGORIAS)},
        "descripcion": {"type": "string", "description": "Qué está mal y qué consecuencia tiene."},
        "sugerencia": {"type": "string", "description": "Cómo corregirlo."},
    },
    "required": ["archivo", "linea", "severidad", "categoria", "descripcion", "sugerencia"],
    "additionalProperties": False,
}

ESQUEMA = {
    "type": "object",
    "properties": {
        "hallazgos": {"type": "array", "items": _HALLAZGO},
        "resumen": {"type": "string", "description": "Una o dos frases sobre el cambio y lo encontrado."},
    },
    "required": ["hallazgos", "resumen"],
    "additionalProperties": False,
}


ESTADOS_ANTERIOR = ("abierto", "resuelto")

# Revisión incremental con los hallazgos anteriores en el prompt (6.5, bitácora #100): además, el revisor clasifica
# cada hallazgo anterior por su id. El código valida que cada id exista y que no falte ninguno (revisar.validar).
ESQUEMA_INCREMENTAL = {
    **ESQUEMA,
    "properties": {
        **ESQUEMA["properties"],
        "anteriores": {
            "type": "array",
            "description": "Cada hallazgo anterior, por su id: abierto si el problema sigue en el diff (aunque la "
                           "línea se haya movido o reformateado), resuelto si ya no está.",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "estado": {"type": "string", "enum": list(ESTADOS_ANTERIOR)}},
                "required": ["id", "estado"],
                "additionalProperties": False,
            },
        },
    },
    "required": [*ESQUEMA["required"], "anteriores"],
}


def esquema_json(incremental: bool = False) -> str:
    """El esquema como texto compacto, para el argumento `--json-schema` (con `incremental`, el de la 6.5)."""
    return json.dumps(ESQUEMA_INCREMENTAL if incremental else ESQUEMA, ensure_ascii=False, separators=(",", ":"))
