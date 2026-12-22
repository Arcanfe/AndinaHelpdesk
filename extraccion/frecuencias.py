"""Compara series de corridas ya guardadas, documento por documento (etapa 4.7, bitácora #65). Sin API: no cuesta.

Uso: python -m extraccion.frecuencias --antes A,B,C --despues X,Y,Z
(carpetas de registros/extraccion/, por nombre o ruta)

Con una corrida no se distingue un error real de uno por azar (#64): aquí cada documento aparece con "fallaba k/n →
ahora m/n". Si las corridas de --despues tienen validación (4.7), suma también sus estados y el costo de los reintentos.
"""

import argparse
import json
import sys
from pathlib import Path

from .comparar import frecuencia_de_fallos
from .extraer import CARPETA_RESULTADOS, comparaciones_de_corrida


def _carpeta(nombre: str) -> Path:
    ruta = Path(nombre)
    return ruta if ruta.is_dir() else CARPETA_RESULTADOS / nombre


def _carpetas(lista: str) -> list[Path]:
    return [_carpeta(n.strip()) for n in lista.split(",") if n.strip()]


def comparar_series(antes: list[dict], despues: list[dict]) -> list[dict]:
    """Una fila por documento que falló en alguna serie: fallos antes y después (de n) y los campos."""
    fa, fd = frecuencia_de_fallos(antes), frecuencia_de_fallos(despues)
    filas = []
    for id_ in sorted(set(fa) | set(fd)):
        a, d = fa.get(id_), fd.get(id_)
        filas.append({
            "id": id_,
            "antes": a["fallos"] if a else 0, "n_antes": len(antes),
            "despues": d["fallos"] if d else 0, "n_despues": len(despues),
            "campos_antes": a["campos"] if a else {}, "campos_despues": d["campos"] if d else {},
        })
    return filas


def _validaciones(carpetas: list[Path]) -> list[dict]:
    resumenes = [json.loads((c / "resumen.json").read_text(encoding="utf-8")) for c in carpetas]
    return [r["validacion"] for r in resumenes if "validacion" in r]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Frecuencia de fallos por documento entre series de corridas.")
    parser.add_argument("--antes", required=True, help="Corridas de la línea base, separadas por comas")
    parser.add_argument("--despues", required=True, help="Corridas nuevas, separadas por comas")
    args = parser.parse_args(argv)
    antes, despues = _carpetas(args.antes), _carpetas(args.despues)
    faltan = [c for c in antes + despues if not (c / "extracciones.json").is_file()]
    if faltan:
        print("No hay extracciones.json en: " + ", ".join(str(c) for c in faltan))
        return 2

    filas = comparar_series([comparaciones_de_corrida(c) for c in antes],
                            [comparaciones_de_corrida(c) for c in despues])
    print(f"{'Documento':<10} {'antes':>6} {'después':>8}  campos (después)")
    for f in filas:
        campos = ", ".join(f"{c} {n}/{f['n_despues']}" for c, n in f["campos_despues"].items()) or "—"
        print(f"{f['id']:<10} {f['antes']:>3}/{f['n_antes']} {f['despues']:>5}/{f['n_despues']}  {campos}")

    validaciones = _validaciones(despues)
    if validaciones:
        print("\nValidación en las corridas nuevas:")
        for estado in validaciones[0]["estados"]:
            por_corrida = [len(v["estados"][estado]) for v in validaciones]
            print(f"  {estado:<24} {' / '.join(map(str, por_corrida))}")
        print(f"  activaron la validación: {' / '.join(str(len(v['activaron_validacion'])) for v in validaciones)}")
        print(f"  el reintento arregló:    {[v['reintento_arreglo'] for v in validaciones]}")
        print(f"  el reintento empeoró:    {[v['reintento_empeoro'] for v in validaciones]}")
        costos = " / ".join(f"{v['costo_reintentos_usd']:.4f}" for v in validaciones)
        print(f"  costo de los reintentos: {costos} USD")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
