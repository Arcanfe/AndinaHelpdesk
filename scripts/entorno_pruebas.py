"""Fecha fija para las pruebas (`tests/`) y la evaluación de conversaciones (`evals/`). La app no usa este módulo."""

from datetime import date

# "Hoy" fijo para las reglas de plazo: el resultado no depende del día en que se corre.
# Con esta fecha, los pedidos sembrados están dentro del plazo de reembolso salvo PED-0010 (47 días).
HOY_PRUEBAS = date(2026, 12, 16)

# Llave del hash de emails (etapa 4.2) para tests/ y evals/: fija y pública, para no depender de .env. La app usa la de
# .env (ANDINA_CLAVE_INTENTOS); esta no protege nada real.
CLAVE_INTENTOS_PRUEBAS = "clave-de-pruebas-no-secreta"

# Arranque del servidor MCP (`python -c`): igual que `python -m mcp_server`, pero con "hoy" fijo. El servidor corre en
# otro proceso, adonde no llega un cambio hecho en este; aquí se fija `_hoy` antes de arrancar, con la fecha que llega
# como argumento.
ARRANQUE_CON_HOY_FIJO = (
    "import datetime, runpy, sys\n"
    "from asistente import herramientas\n"
    "hoy = datetime.date.fromisoformat(sys.argv[1])\n"
    "herramientas._hoy = lambda: hoy\n"
    "runpy.run_module('mcp_server', run_name='__main__', alter_sys=True)\n"
)
