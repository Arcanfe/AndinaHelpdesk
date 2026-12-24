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


def esquema_json() -> str:
    """El esquema como texto compacto, para el argumento `--json-schema`."""
    return json.dumps(ESQUEMA, ensure_ascii=False, separators=(",", ":"))
