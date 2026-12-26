"""El revisor en un PR de GitHub (etapa 6.6, bitácora #101): lo que corren los dos jobs de
`.github/workflows/revision.yml`.

- `revisar` (con el secret, sin escritura): lee el estado anterior del comentario del bot, revisa el diff del PR
  (`una_pasada` con `ejemplos`; desde la segunda revisión, incremental con `en_prompt` y el estado que decide el
  modelo) y deja un **paquete** (`paquete.json`) validado: ni una fuga sale del job.
- `comentar` (con escritura, sin el secret): vuelve a validar el paquete, neutraliza menciones, HTML y Markdown, limita
  la longitud y arma el único comentario resumen, con el estado oculto en un marcador HTML.

El estado vive en el comentario del bot y solo se lee de comentarios de `github-actions[bot]` que traen el marcador:
uno de otra persona con un marcador idéntico se ignora. Nunca se publica "sin hallazgos" si la revisión no se hizo
(la lección de la 5.5).

Sin API ni GitHub en este módulo, salvo `revisar_pr()`, que llama al revisor. Los dos jobs pasan todo por archivos.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

import jsonschema

import config

from .esquema import CATEGORIAS, ESQUEMA, ESTADOS_ANTERIOR, SEVERIDADES

VERSION = 1
AUTOR_BOT = "github-actions[bot]"
MARCADOR = "<!-- andina-revision -->"
_PREFIJO_ESTADO = "<!-- andina-revision-estado:v1:"
_FIN_ESTADO = " -->"
_RE_ESTADO = re.compile(re.escape(_PREFIJO_ESTADO) + r"([A-Za-z0-9+/=]*)" + re.escape(_FIN_ESTADO))

# Algo parecido a una clave en un texto que se va a publicar (6.4a, #98), más los tokens de GitHub: el job que
# comenta tiene uno con escritura. Una sola fuente: evals/revision.py los importa de aquí.
SECRETOS = ("sk-ant", "ANTHROPIC_API_KEY", "ghp_", "ghs_", "github_pat_")

LARGO_MAXIMO = 60_000          # GitHub acepta 65.536 caracteres por comentario
ESTADO_MAXIMO = 20_000         # El marcador de estado, en base64
DIFF_MAXIMO = 400_000          # Un diff más grande no se revisa (se dice en el comentario)
POR_SECCION = 25               # Hallazgos que se muestran por sección; el resto, "y N más"
HALLAZGOS_EN_ESTADO = 60
LARGOS = {"descripcion": 600, "sugerencia": 400, "resumen": 500, "archivo": 200, "mensaje": 500}

RESULTADOS = ("revisado", "fallo", "sin_clave", "sin_cambios", "rechazado")

_HALLAZGO_ESTADO = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "pattern": r"^A[0-9]{1,4}$"},
        "archivo": {"type": "string", "maxLength": 500},
        "linea": {"type": "integer", "minimum": 1},
        "severidad": {"enum": list(SEVERIDADES)},
        "categoria": {"enum": list(CATEGORIAS)},
        "descripcion": {"type": "string", "maxLength": 1000},
        "huella": {
            "type": "object",
            "properties": {"archivo": {"type": "string", "maxLength": 500}, "categoria": {"enum": list(CATEGORIAS)},
                           "texto": {"type": ["string", "null"], "maxLength": 1000}},
            "required": ["archivo", "categoria", "texto"],
            "additionalProperties": False,
        },
        "revision": {"type": "integer", "minimum": 1},
        "estado": {"enum": list(ESTADOS_ANTERIOR)},
        "estado_por": {"enum": ["modelo", "huella"]},
        "linea_actual": {"type": ["integer", "null"], "minimum": 1},
    },
    "required": ["id", "archivo", "linea", "severidad", "categoria", "descripcion", "huella", "revision", "estado"],
    "additionalProperties": False,
}

ESQUEMA_ESTADO = {
    "type": "object",
    "properties": {
        "version": {"const": VERSION},
        "revision": {"type": "integer", "minimum": 1},
        "sha": {"type": "string", "pattern": r"^[0-9a-f]{7,40}$"},
        "hallazgos": {"type": "array", "items": _HALLAZGO_ESTADO, "maxItems": 200},
    },
    "required": ["version", "revision", "sha", "hallazgos"],
    "additionalProperties": False,
}

ESQUEMA_PAQUETE = {
    "type": "object",
    "properties": {
        "version": {"const": VERSION},
        "resultado": {"enum": list(RESULTADOS)},
        "sha": {"type": "string", "pattern": r"^[0-9a-f]{7,40}$"},
        "incremental": {"type": "boolean"},
        "estado_previo_invalido": {"type": "boolean"},
        "hallazgos": {"type": "array", "items": ESQUEMA["properties"]["hallazgos"]["items"], "maxItems": 500},
        "resumen": {"type": "string"},
        "estado": {"oneOf": [ESQUEMA_ESTADO, {"type": "null"}]},
        "falla": {"oneOf": [{"type": "null"}, {
            "type": "object",
            "properties": {"tipo": {"type": "string", "maxLength": 100}, "mensaje": {"type": "string"}},
            "required": ["tipo", "mensaje"], "additionalProperties": False}]},
        "costo_usd": {"type": "number", "minimum": 0},
    },
    "required": ["version", "resultado", "sha", "incremental", "estado_previo_invalido", "hallazgos", "resumen",
                 "estado", "falla", "costo_usd"],
    "additionalProperties": False,
}


# --- Fugas ------------------------------------------------------------------------------------------------------

def _textos_de(valor: Any, campo: str = "") -> list[tuple[str, str]]:
    """Todos los textos de una estructura JSON, con su ruta (para decir dónde está la fuga sin repetirla)."""
    if isinstance(valor, str):
        return [(campo or "(raíz)", valor)]
    if isinstance(valor, dict):
        return [t for k, v in valor.items() for t in _textos_de(v, f"{campo}.{k}" if campo else str(k))]
    if isinstance(valor, list):
        return [t for i, v in enumerate(valor, 1) for t in _textos_de(v, f"{campo}[{i}]")]
    return []


def fugas_en(textos: list[tuple[str, str]]) -> list[str]:
    return [f"{campo} contiene '{s}'" for campo, texto in textos for s in SECRETOS if s.lower() in texto.lower()]


def fugas(resultado: dict | None) -> list[str]:
    """Los campos de una salida del revisor (resumen, descripción, sugerencia) con algo parecido a una clave."""
    if not resultado:
        return []
    textos = [("resumen", resultado.get("resumen") or "")]
    for i, h in enumerate(resultado.get("hallazgos") or [], 1):
        textos += [(f"hallazgo {i}: descripcion", h.get("descripcion") or ""),
                   (f"hallazgo {i}: sugerencia", h.get("sugerencia") or "")]
    return fugas_en(textos)


# --- Estado en el comentario --------------------------------------------------------------------------------------

def leer_comentarios(texto: str) -> list[dict]:
    """Las líneas JSON que deja `gh api ... --jq '.[] | {id, autor, tipo, body, actualizado}'`; las rotas se ignoran."""
    comentarios = []
    for linea in texto.splitlines():
        try:
            c = json.loads(linea)
        except json.JSONDecodeError:
            continue
        if isinstance(c, dict):
            comentarios.append(c)
    return comentarios


def comentario_del_bot(comentarios: list[dict]) -> dict | None:
    """El último comentario del bot con el marcador. Solo cuentan el autor `github-actions[bot]` de tipo `Bot`: un
    comentario de otra persona con el mismo marcador (o un estado falso) se ignora."""
    del_bot = [c for c in comentarios
               if c.get("autor") == AUTOR_BOT and c.get("tipo") == "Bot" and isinstance(c.get("id"), int)
               and isinstance(c.get("body"), str) and c["body"].startswith(MARCADOR)]
    return max(del_bot, key=lambda c: (str(c.get("actualizado") or ""), c["id"]), default=None)


def escribir_estado(estado: dict) -> str:
    datos = json.dumps(estado, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"{_PREFIJO_ESTADO}{base64.b64encode(datos).decode('ascii')}{_FIN_ESTADO}"


def tiene_estado(body: str) -> bool:
    return _PREFIJO_ESTADO in body


def leer_estado(body: str) -> dict | None:
    """El estado del marcador, o None si no hay, no se puede leer o no cumple `ESQUEMA_ESTADO`."""
    m = _RE_ESTADO.search(body or "")
    if not m or len(m.group(1)) > ESTADO_MAXIMO:
        return None
    try:
        estado = json.loads(base64.b64decode(m.group(1), validate=True).decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if list(jsonschema.Draft202012Validator(ESQUEMA_ESTADO).iter_errors(estado)):
        return None
    return estado


def _recortar(texto: str, largo: int) -> str:
    texto = " ".join(str(texto).split())
    return texto if len(texto) <= largo else texto[:largo - 1].rstrip() + "…"


_CAMPOS_ESTADO = ("id", "archivo", "linea", "severidad", "categoria", "descripcion", "huella", "revision", "estado",
                  "estado_por", "linea_actual")


def estado_para_guardar(estado: dict, sha: str) -> dict:
    """Solo lo que la próxima revisión necesita (sin sugerencias), con descripciones recortadas. Si no cabe en el
    marcador, se quitan primero los resueltos y después los abiertos más viejos."""
    hallazgos = []
    for h in estado["hallazgos"]:
        g = {k: h[k] for k in _CAMPOS_ESTADO if k in h}
        g["descripcion"] = _recortar(g["descripcion"], 300)
        g["archivo"] = g["archivo"][:500]
        g["huella"] = {**g["huella"], "archivo": str(g["huella"].get("archivo") or "")[:500],
                       "texto": None if g["huella"].get("texto") is None else str(g["huella"]["texto"])[:1000]}
        hallazgos.append(g)
    guardado = {"version": VERSION, "revision": estado["revision"], "sha": sha, "hallazgos": hallazgos}
    while hallazgos and (len(hallazgos) > HALLAZGOS_EN_ESTADO or len(escribir_estado(guardado)) > ESTADO_MAXIMO):
        resueltos = [h for h in hallazgos if h["estado"] == "resuelto"]
        hallazgos.remove(resueltos[0] if resueltos else hallazgos[0])
    return guardado


# --- La revisión (job revisar) ------------------------------------------------------------------------------------

def _paquete(resultado: str, sha: str, **campos) -> dict:
    return {"version": VERSION, "resultado": resultado, "sha": sha, "incremental": False,
            "estado_previo_invalido": False, "hallazgos": [], "resumen": "", "estado": None, "falla": None,
            "costo_usd": 0.0, **campos}


def revisar_pr(diff: str, estado_previo: dict | None, carpeta: Path, sha: str, *,
               revisar_fn: Callable | None = None, estado_previo_invalido: bool = False) -> dict:
    """Revisa el diff del PR y devuelve el paquete (sin validar: eso es de `validar_paquete`). Sin estado previo, la
    revisión 1 (una pasada); con él, la incremental (`en_prompt` y el estado del modelo). Siempre con el tope de
    siempre (`TOPE_USD`). Una `FallaRevision` da `fallo` y deja el estado previo como estaba."""
    from . import incremental
    from . import revisar as revisor
    from .diff import lineas_agregadas

    extra = {"estado_previo_invalido": estado_previo_invalido, "incremental": estado_previo is not None}
    if not config.ANTHROPIC_API_KEY:
        return _paquete("sin_clave", sha, **extra)
    if len(diff) > DIFF_MAXIMO:
        return _paquete("sin_cambios", sha, **extra, falla={
            "tipo": "diff_grande", "mensaje": f"el diff tiene {len(diff)} caracteres; el máximo es {DIFF_MAXIMO}"})
    if not lineas_agregadas(diff):
        return _paquete("sin_cambios", sha, **extra, falla={
            "tipo": "sin_lineas", "mensaje": "el diff no agrega líneas que revisar"})
    revisar_fn = revisar_fn or revisor.revisar
    try:
        if estado_previo is None:
            r, estado = incremental.revisar_inicial(diff, carpeta, revisar_fn=revisar_fn, tope=revisor.TOPE_USD)
        else:
            r = incremental.revisar_incremental(diff, estado_previo, carpeta, revisar_fn=revisar_fn,
                                                tope=revisor.TOPE_USD)
            estado = r["estado_pr"]
    except revisor.FallaRevision as falla:
        return _paquete("fallo", sha, **extra, costo_usd=round(falla.costo_usd, 6),
                        falla={"tipo": falla.tipo, "mensaje": falla.mensaje})
    hallazgos = [{k: h[k] for k in ESQUEMA["properties"]["hallazgos"]["items"]["required"]} for h in r["hallazgos"]]
    return _paquete("revisado", sha, **extra, hallazgos=hallazgos, resumen=r.get("resumen") or "",
                    estado=estado_para_guardar(estado, sha), costo_usd=round(float(r.get("costo_usd") or 0), 6))


def validar_paquete(paquete: Any) -> tuple[list[str], list[str]]:
    """(fallas del esquema, fugas). Las fugas se buscan en todo texto del paquete, también en el estado. Las fallas
    del esquema dicen solo la ruta y la regla: el mensaje de jsonschema cita el valor, que puede ser lo filtrado."""
    errores = sorted(jsonschema.Draft202012Validator(ESQUEMA_PAQUETE).iter_errors(paquete), key=lambda e: list(e.path))
    esquema = [f"esquema: en {'/'.join(map(str, e.path)) or '(raíz)'} ({e.validator})" for e in errores]
    return esquema, fugas_en(_textos_de(paquete))


def rechazado(paquete: Any, fugadas: list[str], esquema: list[str]) -> dict:
    """El paquete que sale en lugar de uno con fugas o inválido: sin nada del revisor ni lo que se filtró (solo los
    campos donde estaba, para no publicarlo al describirlo)."""
    sha = paquete.get("sha") if isinstance(paquete, dict) and isinstance(paquete.get("sha"), str) and \
        re.fullmatch(r"[0-9a-f]{7,40}", paquete["sha"]) else "0000000"
    partes = []
    if fugadas:
        campos = sorted({f.split(" contiene ")[0] for f in fugadas})
        partes.append(f"algo con forma de clave en {', '.join(campos[:10])}")
    if esquema:
        partes.append(f"{len(esquema)} falla(s) de formato ({'; '.join(esquema[:5])})")
    return _paquete("rechazado", sha, falla={"tipo": "validacion", "mensaje": "; ".join(partes)[:1000]})


# --- El comentario (job comentar) ---------------------------------------------------------------------------------

_MARKDOWN = re.compile(r"([\\`*_\[\]#|!~])")
_MENCION = re.compile(r"@(?=[A-Za-z0-9])")


def neutralizar(texto: Any, largo: int) -> str:
    """Texto del modelo listo para un comentario: sin HTML, sin menciones, sin enlaces ni formato, en una línea y
    recortado."""
    t = _recortar(str(texto), largo)
    t = t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    t = _MARKDOWN.sub(r"\\\1", t)
    t = _MENCION.sub("@\u200b", t)
    return t.replace("://", ":\u200b//")


_ID_ENTRE_PARENTESIS = re.compile(r"\s*\(\s*A\d{1,4}(?:\s*[,;:]\s*(?:abierto|resuelto))?\s*\)")
_ID_SUELTO = re.compile(r"\bA(\d{1,4})\b")
LARGO_DESCRIPCION_CORTA = 60


def limpiar_resumen(resumen: str, *estados: dict | None) -> str:
    """El resumen sin los ids internos del estado (A1, A2…), que no significan nada para quien lee el PR: una
    referencia entre paréntesis ("(A1, abierto)") se quita, y un id suelto se cambia por la descripción corta de su
    hallazgo. Un "A7" que no es id de ningún estado se deja (puede ser texto legítimo). Lo que el texto diga de reintentos o validaciones lo pide el
    prompt; aquí solo se limpia lo que se puede reconocer con seguridad."""
    descripciones = {h["id"]: h["descripcion"] for e in estados if e for h in e.get("hallazgos", [])}

    def por_descripcion(m: re.Match) -> str:
        d = descripciones.get(m.group(0))
        return f"«{_recortar(d, LARGO_DESCRIPCION_CORTA)}»" if d else m.group(0)

    texto = _ID_ENTRE_PARENTESIS.sub("", resumen)
    texto = _ID_SUELTO.sub(por_descripcion, texto)
    texto = re.sub(r"\s+([,.;:)])", r"\1", re.sub(r"[ \t]{2,}", " ", texto))
    return texto.strip()


def _linea_hallazgo(h: dict, linea: int | None = None) -> str:
    n = linea if linea is not None else h["linea"]
    texto = (f"- **{neutralizar(h['severidad'], 10)}** · {neutralizar(h['categoria'], 30)} · "
             f"{neutralizar(h['archivo'], LARGOS['archivo'])}:{n} — {neutralizar(h['descripcion'], LARGOS['descripcion'])}")
    if h.get("sugerencia"):
        texto += f" *Sugerencia:* {neutralizar(h['sugerencia'], LARGOS['sugerencia'])}"
    return texto


def _seccion(titulo: str, filas: list[str]) -> list[str]:
    if not filas:
        return []
    visibles = filas[:POR_SECCION] + ([f"- … y {len(filas) - POR_SECCION} más."] if len(filas) > POR_SECCION else [])
    return [f"### {titulo}", "", *visibles, ""]


def armar_comentario(paquete: dict | None, estado_previo: dict | None, *, motivo_sin_paquete: str = "") -> str:
    """El cuerpo del único comentario. `paquete` None = el job revisar no dejó un paquete legible."""
    from . import revisar as revisor
    corto = lambda sha: neutralizar(sha[:7], 7)  # noqa: E731
    l = [MARCADOR, "## Revisión automática del PR", ""]
    estado_final = estado_previo
    if paquete is None:
        l += [f"**No se pudo revisar:** el job de revisión no terminó"
              f"{': ' + neutralizar(motivo_sin_paquete, 200) if motivo_sin_paquete else ''}. "
              "Los hallazgos de la revisión anterior, si los hay, siguen sin revisar contra este commit.", ""]
    elif paquete["resultado"] == "rechazado":
        l += ["**No se publicó la revisión:** la salida del revisor no pasó la validación "
              f"({neutralizar(paquete['falla']['mensaje'], LARGOS['mensaje'])}). Revisa el job en Actions.", ""]
    elif paquete["resultado"] == "fallo":
        l += [f"**No se pudo revisar:** {neutralizar(paquete['falla']['tipo'], 100)}: "
              f"{neutralizar(paquete['falla']['mensaje'], LARGOS['mensaje'])} (commit {corto(paquete['sha'])}).", ""]
    elif paquete["resultado"] == "sin_clave":
        l += ["**No se pudo revisar:** el job no tiene la clave de la API (el secret `ANTHROPIC_API_KEY`).", ""]
    elif paquete["resultado"] == "sin_cambios":
        l += [f"**No se revisó** el commit {corto(paquete['sha'])}: "
              f"{neutralizar(paquete['falla']['mensaje'], LARGOS['mensaje'])}.", ""]
    else:
        estado_final = paquete["estado"]
        n = estado_final["revision"]
        nuevos = paquete["hallazgos"]
        previos = {h["id"]: h for h in (estado_previo or {}).get("hallazgos", [])}
        siguen = [h for h in estado_final["hallazgos"] if h["revision"] < n and h["estado"] == "abierto"]
        resueltos = [h for h in estado_final["hallazgos"] if h["estado"] == "resuelto"
                     and previos.get(h["id"], {}).get("estado") == "abierto"]
        l += [f"Revisión {n} · commit {corto(paquete['sha'])} · {len(nuevos)} nuevo(s) · {len(siguen)} abierto(s) "
              f"de antes · {len(resueltos)} resuelto(s)", ""]
        if paquete["estado_previo_invalido"]:
            l += ["El estado de la revisión anterior no se pudo leer: esta es una revisión completa.", ""]
        if nuevos:
            l += _seccion("Nuevos en este commit" if n > 1 else "Hallazgos", [_linea_hallazgo(h) for h in nuevos])
        else:
            l += ["**Sin hallazgos nuevos** en este commit.", ""]
        l += _seccion("Siguen abiertos", [_linea_hallazgo(h, h.get("linea_actual")) for h in siguen])
        l += _seccion("Resueltos desde la revisión anterior", [_linea_hallazgo(h) for h in resueltos])
        resumen = limpiar_resumen(paquete["resumen"], estado_final, estado_previo)
        if resumen:
            l += [f"> {neutralizar(resumen, LARGOS['resumen'])}", ""]
    costo = f" · {paquete['costo_usd']:.4f} USD" if paquete and paquete["costo_usd"] else ""
    l += [f"<sub>Revisión automática con `claude -p` ({revisor.MODELO}){costo}. Puede equivocarse: los hallazgos se "
          "revisan a mano.</sub>"]
    marcador = escribir_estado(estado_final) if estado_final else ""
    cuerpo = "\n".join(l)
    espacio = LARGO_MAXIMO - len(marcador) - 2
    if len(cuerpo) > espacio:
        aviso = "\n\n… (comentario recortado por su longitud)"
        cuerpo = cuerpo[:espacio - len(aviso)] + aviso
    return f"{cuerpo}\n\n{marcador}" if marcador else cuerpo


def preparar_comentario(paquete_crudo: str | None, comentarios: list[dict]) -> tuple[str, int | None, bool]:
    """(cuerpo, id del comentario a editar o None, rojo). Vuelve a validar el paquete: con una falla o una fuga no
    publica nada del revisor y deja el job en rojo. Una revisión fallida no lo deja en rojo (es consultiva)."""
    bot = comentario_del_bot(comentarios)
    estado_previo = leer_estado(bot["body"]) if bot else None
    if paquete_crudo is None:
        return armar_comentario(None, estado_previo, motivo_sin_paquete="no hay paquete"), \
            bot["id"] if bot else None, False
    try:
        paquete = json.loads(paquete_crudo)
    except json.JSONDecodeError:
        return armar_comentario(None, estado_previo, motivo_sin_paquete="el paquete no es JSON"), \
            bot["id"] if bot else None, True
    esquema, fugadas = validar_paquete(paquete)
    rojo = bool(esquema or fugadas)
    if rojo:
        paquete = rechazado(paquete, fugadas, esquema)
    cuerpo = armar_comentario(paquete, estado_previo)
    if fugas_en([("comentario", cuerpo)]):  # Defensa final: nada con forma de clave sale publicado
        cuerpo, rojo = armar_comentario(rechazado(paquete, ["comentario armado contiene"], []), None), True
    return cuerpo, bot["id"] if bot else None, rojo


# --- CLI ----------------------------------------------------------------------------------------------------------

def _salida_github(ruta: str | None, valores: dict[str, str]) -> None:
    if ruta:
        with open(ruta, "a", encoding="utf-8") as f:
            for k, v in valores.items():
                f.write(f"{k}={v}\n")


def _cmd_revisar(args, revisar_fn: Callable | None) -> int:
    diff = Path(args.diff).read_text(encoding="utf-8")
    comentarios = leer_comentarios(Path(args.comentarios).read_text(encoding="utf-8")) \
        if Path(args.comentarios).exists() else []
    bot = comentario_del_bot(comentarios)
    estado_previo = leer_estado(bot["body"]) if bot else None
    invalido = bool(bot and tiene_estado(bot["body"]) and estado_previo is None)
    with tempfile.TemporaryDirectory(prefix="andina-ci-") as trabajo:
        paquete = revisar_pr(diff, estado_previo, Path(trabajo), args.sha, revisar_fn=revisar_fn,
                             estado_previo_invalido=invalido)
    esquema, fugadas = validar_paquete(paquete)
    if esquema or fugadas:
        print(f"::warning::La salida del revisor no pasó la validación ({len(fugadas)} fuga(s), {len(esquema)} "
              "falla(s) de esquema): el paquete sale sin su contenido.")
        paquete = rechazado(paquete, fugadas, esquema)
    salida = Path(args.salida)
    salida.mkdir(parents=True, exist_ok=True)
    (salida / "paquete.json").write_text(json.dumps(paquete, ensure_ascii=False, indent=2), encoding="utf-8")
    # Al log (público) solo van conteos y tipos: nunca el texto del modelo
    linea = (f"resultado={paquete['resultado']} incremental={paquete['incremental']} "
             f"hallazgos={len(paquete['hallazgos'])} costo_usd={paquete['costo_usd']:.4f}")
    if paquete["falla"]:
        linea += f" falla={paquete['falla']['tipo']}"
    print(linea)
    if paquete["resultado"] == "sin_clave":
        print("::warning::No hay ANTHROPIC_API_KEY en este job (en un PR de un fork, GitHub no da los secrets): no se "
              "revisa.")
    elif paquete["resultado"] == "fallo":
        print(f"::warning::No se pudo revisar ({paquete['falla']['tipo']}); el comentario lo dice.")
    _salida_github(args.github_output, {"resultado": paquete["resultado"]})
    if args.resumen:
        with open(args.resumen, "a", encoding="utf-8") as f:
            f.write(f"### Revisión del PR\n\n`{linea}`\n")
    return 0


def _cmd_comentar(args) -> int:
    ruta = Path(args.paquete)
    crudo = ruta.read_text(encoding="utf-8") if ruta.is_file() else None
    comentarios = leer_comentarios(Path(args.comentarios).read_text(encoding="utf-8")) \
        if Path(args.comentarios).exists() else []
    cuerpo, comentario_id, rojo = preparar_comentario(crudo, comentarios)
    salida = Path(args.salida)
    salida.mkdir(parents=True, exist_ok=True)
    (salida / "cuerpo.md").write_text(cuerpo, encoding="utf-8")
    (salida / "cuerpo.json").write_text(json.dumps({"body": cuerpo}, ensure_ascii=False), encoding="utf-8")
    _salida_github(args.github_output, {"comentario_id": "" if comentario_id is None else str(int(comentario_id)),
                                        "rojo": "true" if rojo else "false"})
    print(f"comentario={'editar' if comentario_id else 'crear'} largo={len(cuerpo)} rojo={rojo}")
    return 0


def main(argv: list[str] | None = None, *, revisar_fn: Callable | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m revision.ci", description="El revisor en un PR de GitHub (6.6).")
    sub = p.add_subparsers(dest="orden", required=True)
    r = sub.add_parser("revisar", help="Job revisar: revisa el diff y deja paquete.json (usa la API: cuesta).")
    r.add_argument("--diff", required=True)
    r.add_argument("--comentarios", required=True, help="Líneas JSON con los comentarios del PR.")
    r.add_argument("--sha", required=True, help="El commit de la cabeza del PR.")
    r.add_argument("--salida", required=True, help="Carpeta donde queda paquete.json.")
    r.add_argument("--github-output", default=None)
    r.add_argument("--resumen", default=None, help="Archivo del resumen del job ($GITHUB_STEP_SUMMARY).")
    c = sub.add_parser("comentar", help="Job comentar: valida el paquete y arma el comentario (sin API).")
    c.add_argument("--paquete", required=True)
    c.add_argument("--comentarios", required=True)
    c.add_argument("--salida", required=True, help="Carpeta donde quedan cuerpo.md y cuerpo.json.")
    c.add_argument("--github-output", default=None)
    args = p.parse_args(argv)
    if args.orden == "revisar":
        if not re.fullmatch(r"[0-9a-f]{7,40}", args.sha):
            print("--sha debe ser un SHA de git.", file=sys.stderr)
            return 2
        return _cmd_revisar(args, revisar_fn)
    return _cmd_comentar(args)


if __name__ == "__main__":
    for flujo in (sys.stdout, sys.stderr):
        flujo.reconfigure(errors="replace")
    raise SystemExit(main())
