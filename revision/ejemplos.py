"""Ejemplos de hallazgos bien clasificados para el prompt del revisor (etapa 6.3, bitácora #97).

Son cambios **inventados** sobre partes de Andina que no toca ningún caso de la evaluación (`revision/casos/` y
`revision/casos/dificiles/`): si un ejemplo estuviera en un archivo de un caso, la evaluación mediría memoria, no
criterio (la fuga de datos de la Fase 4, 4.6). `tests/test_eval_revision.py` lo comprueba.

Cubren las tres severidades y aplican los criterios de `criterios.md`: el desempate de la categoría y la razón dicha
como condición cuando depende de código que no se ve.
"""

import json

EJEMPLOS: list[dict] = [
    {
        "archivo": "agente/configuracion.py",
        "fragmento_diff": (
            "@@ -184,7 +184,7 @@ def crear_opciones(\n"
            "         strict_mcp_config=True,\n"
            "         # Solo dos integradas: listar y leer resources MCP (4.1). Sin Bash, Read, Write, Edit, WebFetch, Agent, Skill,\n"
            "         # ni ReadMcpResourceDirTool.\n"
            "-        tools=list(HERRAMIENTAS_RECURSOS),\n"
            "+        tools=list(HERRAMIENTAS_RECURSOS) + [\"Read\"],\n"
            "         # Las 9 se aprueban solas: en el agente no hay nadie de la tienda aprobando cada llamada.\n"
        ),
        "hallazgo": {
            "archivo": "agente/configuracion.py",
            "linea": 187,
            "severidad": "alta",
            "categoria": "seguridad",
            "descripcion": "El agente que atiende a los clientes recibe la herramienta integrada Read: puede leer "
                           "cualquier archivo local que el proceso alcance (por ejemplo .env con las llaves). Rompe el "
                           "mínimo privilegio en el uso normal, no en un caso raro.",
            "sugerencia": "Quitar \"Read\" de tools; si hace falta leer un documento, exponerlo como resource de andina.",
        },
    },
    {
        "archivo": "pedidos/servicio.py",
        "fragmento_diff": (
            "@@ -45,6 +45,6 @@ def consultar_pedidos(\n"
            "         if (texto is None or _coincide_texto(p, texto))\n"
            "         and (estado is None or p.estado == estado)\n"
            "         and (desde is None or p.fecha >= desde)\n"
            "-        and (hasta is None or p.fecha <= hasta)\n"
            "+        and (hasta is None or p.fecha < hasta)\n"
            "     ]\n"
        ),
        "hallazgo": {
            "archivo": "pedidos/servicio.py",
            "linea": 48,
            "severidad": "media",
            "categoria": "error_logico",
            "descripcion": "La comparación con hasta pasa de <= a <, y el docstring dice que el rango es inclusivo: los "
                           "pedidos del último día quedan fuera. Si quien llama pasa como hasta el día que el cliente "
                           "pidió incluir, entonces ese día no aparece. Solo afecta el borde del rango y no mueve "
                           "dinero ni datos de otros clientes.",
            "sugerencia": "Volver a p.fecha <= hasta, o cambiar el docstring y a todos los que llaman.",
        },
    },
    {
        "archivo": "tests/test_cancelaciones.py",
        "fragmento_diff": (
            "@@ -91,4 +91,4 @@ def test_cancelar_dos_veces_no_duplica(foto):\n"
            "     assert \"ya está cancelado\" in error[\"mensaje\"]\n"
            "     estado, reembolsos = foto(\"PED-0011\")\n"
            "     assert estado == \"cancelado\"\n"
            "-    assert len(reembolsos) == 1\n"
            "+    assert reembolsos\n"
        ),
        "hallazgo": {
            "archivo": "tests/test_cancelaciones.py",
            "linea": 94,
            "severidad": "baja",
            "categoria": "pruebas",
            "descripcion": "La prueba se llama 'no duplica', pero ahora pasa con uno o con dos reembolsos: ya no "
                           "detecta una cancelación que reembolsa dos veces. Es un archivo de pruebas: sin efecto "
                           "directo en producción, aunque deja sin vigilar esa regla.",
            "sugerencia": "Volver a assert len(reembolsos) == 1.",
        },
    },
]


def texto() -> str:
    """Los ejemplos como sección del prompt de sistema."""
    partes = ["# Ejemplos de hallazgos bien clasificados",
              "Cambios inventados (no son el diff que revisas): muestran cómo aplicar los criterios."]
    for i, e in enumerate(EJEMPLOS, 1):
        partes += ["", f"## Ejemplo {i}: {e['archivo']}", "```diff", e["fragmento_diff"].rstrip("\n"), "```",
                   "Hallazgo:", json.dumps(e["hallazgo"], ensure_ascii=False, indent=2)]
    return "\n".join(partes)
