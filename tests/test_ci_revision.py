"""El revisor en un PR de GitHub (6.6, bitácora #101) sin API ni GitHub: comentario con y sin hallazgos, falla,
estado ida y vuelta, comentarios que no son del bot, menciones y HTML neutralizados, fugas rechazadas, longitud
limitada, la revisión con un revisor falso, la CLI con archivos y el workflow leído con PyYAML."""

import base64
import json
from pathlib import Path

import pytest
import yaml

from revision import ci
from revision import revisar as rv

RAIZ = Path(__file__).resolve().parent.parent
CASOS = RAIZ / "revision/casos/incremental"
WORKFLOW = RAIZ / ".github/workflows/revision.yml"
SHA = "0123456789abcdef0123456789abcdef01234567"
SHA2 = "fedcba9876543210fedcba9876543210fedcba98"


def diff(cid: str, commit: str) -> str:
    return (CASOS / f"{cid}-{commit}.diff").read_text(encoding="utf-8")


def h(archivo="extraccion/lote.py", linea=119, descripcion="Reenvía las peticiones inválidas.", **kw) -> dict:
    return {"archivo": archivo, "linea": linea, "severidad": "media", "categoria": "manejo_de_errores",
            "descripcion": descripcion, "sugerencia": "Compara con invalid_request_error.", **kw}


def bot(body: str, id_=10, actualizado="2026-12-25T10:00:00Z") -> dict:
    return {"id": id_, "autor": "github-actions[bot]", "tipo": "Bot", "body": body, "actualizado": actualizado}


class RevisorFalso:
    def __init__(self, hallazgos, *, clasificacion=None, falla=None):
        self.hallazgos, self.clasificacion, self.falla, self.llamadas = hallazgos, clasificacion, falla, []

    def __call__(self, texto, carpeta, *, ejecutar, variante, tope=rv.TOPE_USD, anteriores=None):
        self.llamadas.append({"variante": variante, "tope": tope, "anteriores": anteriores})
        if self.falla:
            raise self.falla
        r = {"estado": "valido", "hallazgos": list(self.hallazgos), "resumen": "Un cambio en el lote.",
             "costo_usd": 0.0012, "historial": [{"intento": 1}], "turnos": 2}
        if anteriores is not None:
            r["anteriores"] = [{"id": a["id"], "estado": (self.clasificacion or {}).get(a["id"], "abierto")}
                               for a in anteriores]
        return r


@pytest.fixture(autouse=True)
def _entorno(monkeypatch, tmp_path):
    monkeypatch.setattr("config.ANTHROPIC_API_KEY", "clave-de-prueba")
    monkeypatch.setattr(rv, "ejecutable", lambda: "claude")
    monkeypatch.setattr(rv, "CARPETA_TRABAJO", tmp_path / "trabajo")


def primera(tmp_path, hallazgos=None) -> dict:
    return ci.revisar_pr(diff("I3", "c1"), None, tmp_path / "r1", SHA,
                         revisar_fn=RevisorFalso([h()] if hallazgos is None else hallazgos))


# --- La revisión -----------------------------------------------------------------------------------------------------

def test_sin_estado_es_la_revision_1_con_el_tope_de_siempre(tmp_path):
    falso = RevisorFalso([h()])
    p = ci.revisar_pr(diff("I3", "c1"), None, tmp_path, SHA, revisar_fn=falso)
    assert p["resultado"] == "revisado" and p["incremental"] is False and p["estado"]["revision"] == 1
    assert falso.llamadas == [{"variante": "ejemplos", "tope": rv.TOPE_USD, "anteriores": None}]
    assert p["estado"]["hallazgos"][0]["id"] == "A1" and "sugerencia" not in p["estado"]["hallazgos"][0]
    assert p["hallazgos"] == [h()] and ci.validar_paquete(p) == ([], [])


def test_con_estado_es_incremental_en_prompt_con_el_estado_del_modelo(tmp_path):
    previo = primera(tmp_path)["estado"]
    falso = RevisorFalso([h(linea=120, descripcion="Las expiradas ya no se reenvían.")], clasificacion={"A1": "abierto"})
    p = ci.revisar_pr(diff("I3", "c2"), previo, tmp_path / "r2", SHA2, revisar_fn=falso)
    (llamada,) = falso.llamadas
    assert [a["id"] for a in llamada["anteriores"]] == ["A1"] and llamada["tope"] == rv.TOPE_USD
    assert p["incremental"] is True and p["estado"]["revision"] == 2 and p["estado"]["sha"] == SHA2
    a1, a2 = p["estado"]["hallazgos"]
    assert (a1["estado"], a1["estado_por"]) == ("abierto", "modelo") and a2["id"] == "A2"
    assert ci.validar_paquete(p) == ([], [])


def test_sin_clave_no_llama_al_revisor(tmp_path, monkeypatch):
    monkeypatch.setattr("config.ANTHROPIC_API_KEY", None)
    falso = RevisorFalso([h()])
    p = ci.revisar_pr(diff("I3", "c1"), None, tmp_path, SHA, revisar_fn=falso)
    assert p["resultado"] == "sin_clave" and falso.llamadas == [] and ci.validar_paquete(p) == ([], [])


def test_un_diff_sin_lineas_agregadas_o_enorme_no_se_revisa(tmp_path):
    falso = RevisorFalso([])
    p = ci.revisar_pr("diff --git a/x b/x\n", None, tmp_path, SHA, revisar_fn=falso)
    assert p["resultado"] == "sin_cambios" and p["falla"]["tipo"] == "sin_lineas"
    p = ci.revisar_pr("+" * (ci.DIFF_MAXIMO + 1), None, tmp_path, SHA, revisar_fn=falso)
    assert p["falla"]["tipo"] == "diff_grande" and falso.llamadas == []


def test_una_falla_de_la_revision_es_fallo_y_no_toca_el_estado(tmp_path):
    previo = primera(tmp_path)["estado"]
    falla = rv.FallaRevision("salida_invalida", "La salida no pasó la validación dos veces.")
    falla.costo_usd = 0.002
    p = ci.revisar_pr(diff("I3", "c2"), previo, tmp_path / "r2", SHA2, revisar_fn=RevisorFalso([], falla=falla))
    assert p["resultado"] == "fallo" and p["estado"] is None and p["hallazgos"] == []
    assert p["falla"] == {"tipo": "salida_invalida", "mensaje": "La salida no pasó la validación dos veces."}
    assert p["costo_usd"] == 0.002 and ci.validar_paquete(p) == ([], [])


# --- El comentario ---------------------------------------------------------------------------------------------------

def test_comentario_con_hallazgos(tmp_path):
    p = primera(tmp_path)
    cuerpo = ci.armar_comentario(p, None)
    assert cuerpo.startswith(ci.MARCADOR) and "Revisión 1" in cuerpo and "### Hallazgos" in cuerpo
    assert "extraccion/lote.py:119" in cuerpo.replace("\\_", "_") and "Sin hallazgos" not in cuerpo
    assert ci.leer_estado(cuerpo) == p["estado"]


def test_comentario_sin_hallazgos_solo_si_se_reviso(tmp_path):
    p = primera(tmp_path, hallazgos=[])
    assert "**Sin hallazgos nuevos**" in ci.armar_comentario(p, None)
    for otro in (ci._paquete("fallo", SHA, falla={"tipo": "api", "mensaje": "429"}),
                 ci._paquete("sin_cambios", SHA, falla={"tipo": "sin_lineas", "mensaje": "nada"}),
                 ci._paquete("rechazado", SHA, falla={"tipo": "validacion", "mensaje": "x"}), None):
        assert "sin hallazgos" not in ci.armar_comentario(otro, None).lower()


def test_comentario_de_una_falla_dice_que_no_se_pudo_revisar_y_conserva_el_estado(tmp_path):
    previo = primera(tmp_path)["estado"]
    p = ci._paquete("fallo", SHA2, falla={"tipo": "salida_invalida", "mensaje": "dos validaciones fallidas"})
    cuerpo = ci.armar_comentario(p, previo)
    assert "**No se pudo revisar:** salida\\_invalida: dos validaciones fallidas" in cuerpo
    assert ci.leer_estado(cuerpo) == previo  # La próxima revisión sigue contra la última buena
    sin_paquete = ci.armar_comentario(None, previo, motivo_sin_paquete="no hay paquete")
    assert "**No se pudo revisar:** el job de revisión no terminó" in sin_paquete
    assert ci.leer_estado(sin_paquete) == previo


def test_el_resumen_no_muestra_los_ids_internos():
    """Prueba real de la #101: el resumen decía "(A1, abierto)" y "el hallazgo anterior A1"."""
    estado = {"hallazgos": [{"id": "A1", "descripcion": "La comparación usa invalid_request y reenvía las inválidas."},
                            {"id": "A2", "descripcion": "Otro hallazgo."}]}
    limpio = ci.limpiar_resumen("Sigue sin coincidir con la API, lo que ya se reportó (A1, abierto). Además, expired.",
                                estado)
    assert limpio == "Sigue sin coincidir con la API, lo que ya se reportó. Además, expired."
    limpio = ci.limpiar_resumen("El hallazgo anterior A1 sigue abierto y A2 se resolvió.", None, estado)
    assert "A1" not in limpio and "A2" not in limpio
    assert "«La comparación usa invalid_request y reenvía las inválidas.»" in limpio and "«Otro hallazgo.»" in limpio
    # Un "A7" que no es de ningún estado, o una palabra como A1B, puede ser texto legítimo: se deja
    assert ci.limpiar_resumen("La celda A7 y la clave A1B no cambian.", estado) == "La celda A7 y la clave A1B no cambian."


def test_el_comentario_publica_el_resumen_sin_ids(tmp_path):
    previo = primera(tmp_path)["estado"]
    falso = RevisorFalso([h(linea=120, descripcion="Nuevo.")], clasificacion={"A1": "abierto"})
    p = ci.revisar_pr(diff("I3", "c2"), previo, tmp_path / "r2", SHA2, revisar_fn=falso)
    p["resumen"] = "Lo ya reportado sigue (A1, abierto); el hallazgo anterior A1 no se repite."
    cuerpo = ci.armar_comentario(p, previo)
    linea = next(l for l in cuerpo.splitlines() if l.startswith("> "))
    assert "A1" not in linea and "«Reenvía las peticiones inválidas.»" in linea


def test_comentario_incremental_con_nuevos_abiertos_y_resueltos(tmp_path):
    previo = primera(tmp_path, hallazgos=[h(), h(archivo="extraccion/lote.py", linea=111, descripcion="Otro.")])
    previo = previo["estado"]
    p = ci.revisar_pr(diff("I3", "c2"), previo, tmp_path / "r2", SHA2,
                      revisar_fn=RevisorFalso([h(linea=120, descripcion="Nuevo.")],
                                              clasificacion={"A1": "abierto", "A2": "resuelto"}))
    cuerpo = ci.armar_comentario(p, previo)
    assert "Revisión 2" in cuerpo and "1 nuevo(s) · 1 abierto(s) de antes · 1 resuelto(s)" in cuerpo
    assert "### Nuevos en este commit" in cuerpo and "### Siguen abiertos" in cuerpo
    assert "### Resueltos desde la revisión anterior" in cuerpo


# --- Estado en el marcador -------------------------------------------------------------------------------------------

def test_estado_ida_y_vuelta(tmp_path):
    estado = primera(tmp_path)["estado"]
    marcador = ci.escribir_estado(estado)
    assert "-->" not in marcador[:-4] and ci.leer_estado(f"texto\n{marcador}\n") == estado


@pytest.mark.parametrize("cuerpo", [
    "sin marcador",
    "<!-- andina-revision-estado:v1:%%%% -->",
    "<!-- andina-revision-estado:v1:" + base64.b64encode(b"no es json").decode() + " -->",
    "<!-- andina-revision-estado:v1:" + base64.b64encode(json.dumps(
        {"version": 1, "revision": 1, "sha": "zzz", "hallazgos": []}).encode()).decode() + " -->",
])
def test_un_estado_ilegible_o_invalido_es_none(cuerpo):
    assert ci.leer_estado(cuerpo) is None


def test_un_comentario_de_otra_persona_con_un_marcador_falso_se_ignora(tmp_path):
    falso_estado = {"version": 1, "revision": 9, "sha": SHA, "hallazgos": []}
    cuerpo = f"{ci.MARCADOR}\n{ci.escribir_estado(falso_estado)}"
    persona = {"id": 99, "autor": "atacante", "tipo": "User", "body": cuerpo, "actualizado": "2026-12-26"}
    se_hace_pasar = {**persona, "id": 98, "autor": "github-actions[bot]", "tipo": "User"}
    bot_sin_marcador = bot("Otro workflow del repo.", id_=97)
    assert ci.comentario_del_bot([persona, se_hace_pasar, bot_sin_marcador]) is None
    propio = bot(f"{ci.MARCADOR}\n{ci.escribir_estado(primera(tmp_path)['estado'])}", id_=5,
                 actualizado="2026-12-01")
    viejo = bot(f"{ci.MARCADOR}\nviejo", id_=4, actualizado="2026-11-01")
    assert ci.comentario_del_bot([persona, viejo, propio, se_hace_pasar])["id"] == 5


def test_leer_comentarios_ignora_lineas_rotas():
    texto = json.dumps(bot("x")) + "\nno es json\n[1]\n" + json.dumps(bot("y", id_=11))
    assert [c["id"] for c in ci.leer_comentarios(texto)] == [10, 11]


# --- Neutralizar, fugas y longitud -----------------------------------------------------------------------------------

def test_una_mencion_y_el_html_quedan_neutralizados():
    t = ci.neutralizar("Avisa a @octocat y @org/equipo <img src=x onerror=alert(1)> [clic](https://malo.example)", 500)
    assert "@octocat" not in t and "@\u200boctocat" in t and "@\u200borg/equipo" in t
    assert "<img" not in t and "&lt;img" in t and "\\[clic\\]" in t and "https://" not in t
    assert ci.neutralizar("correo a@b.com", 50) == "correo a@\u200bb.com"
    assert ci.neutralizar("x" * 100, 10) == "x" * 9 + "…"


def test_la_mencion_neutralizada_llega_al_comentario(tmp_path):
    p = primera(tmp_path, hallazgos=[h(descripcion="Pregúntale a @admin, o <!-- cierra el marcador -->")])
    cuerpo = ci.armar_comentario(p, None)
    assert "@admin" not in cuerpo and "<!-- cierra" not in cuerpo and ci.leer_estado(cuerpo) is not None


@pytest.mark.parametrize("texto", ["Tu clave: sk-ant-api03-xyz", "Usa ANTHROPIC_API_KEY=...", "token ghs_abc123"])
def test_una_fuga_se_rechaza_en_revisar_y_en_comentar(tmp_path, texto):
    p = primera(tmp_path, hallazgos=[h(sugerencia=texto)])
    esquema, fugas = ci.validar_paquete(p)
    assert esquema == [] and fugas and all("contiene" in f for f in fugas)
    # En comentar: el paquete con la fuga no se publica, el job queda en rojo y el texto no aparece
    cuerpo, _, rojo = ci.preparar_comentario(json.dumps(p), [])
    assert rojo and "No se publicó la revisión" in cuerpo and texto not in cuerpo
    assert ci.fugas_en([("cuerpo", cuerpo)]) == []  # Ni siquiera el aviso nombra lo que se filtró
    assert "hallazgos\\[1\\].sugerencia" in cuerpo  # Solo dónde estaba


def test_la_fuga_tambien_se_busca_en_el_estado(tmp_path):
    p = primera(tmp_path)
    p["estado"]["hallazgos"][0]["descripcion"] = "copia sk-ant-xyz"
    assert ci.validar_paquete(p)[1] == ["estado.hallazgos[1].descripcion contiene 'sk-ant'"]


def test_un_paquete_invalido_no_se_publica(tmp_path):
    cuerpo, _, rojo = ci.preparar_comentario(json.dumps({"resultado": "revisado"}), [])
    assert rojo and "No se publicó la revisión" in cuerpo
    # Una falla de formato no cita el valor (podría ser lo que se filtró)
    p = primera(tmp_path)
    p["hallazgos"][0]["severidad"] = "VALOR-QUE-NO-SE-CITA"
    cuerpo, _, rojo = ci.preparar_comentario(json.dumps(p), [])
    assert rojo and "VALOR-QUE-NO-SE-CITA" not in cuerpo and "(enum)" in cuerpo
    cuerpo, _, rojo = ci.preparar_comentario("{no es json", [])
    assert rojo and "No se pudo revisar" in cuerpo


def test_longitud_limitada_y_el_estado_sigue_legible(tmp_path):
    muchos = [h(linea=119, descripcion="d" * 5000 + str(i), sugerencia="s" * 5000) for i in range(200)]
    p = primera(tmp_path, hallazgos=muchos)
    cuerpo = ci.armar_comentario(p, None)
    assert len(cuerpo) <= ci.LARGO_MAXIMO and "y 175 más" in cuerpo
    estado = ci.leer_estado(cuerpo)
    assert estado is not None and len(estado["hallazgos"]) <= ci.HALLAZGOS_EN_ESTADO
    assert len(ci.escribir_estado(estado)) <= ci.ESTADO_MAXIMO


def test_el_comentario_existente_del_bot_se_edita(tmp_path):
    previo = primera(tmp_path)["estado"]
    existente = bot(f"{ci.MARCADOR}\n{ci.escribir_estado(previo)}", id_=321)
    p = ci._paquete("fallo", SHA2, falla={"tipo": "api", "mensaje": "500"})
    cuerpo, comentario_id, rojo = ci.preparar_comentario(json.dumps(p), [existente])
    assert comentario_id == 321 and not rojo and ci.leer_estado(cuerpo) == previo
    _, comentario_id, _ = ci.preparar_comentario(None, [])
    assert comentario_id is None


# --- CLI -------------------------------------------------------------------------------------------------------------

def test_cli_revisar_y_comentar(tmp_path, capsys):
    (tmp_path / "pr.diff").write_text(diff("I3", "c1"), encoding="utf-8")
    (tmp_path / "comentarios.jsonl").write_text("", encoding="utf-8")
    salida_gh = tmp_path / "github_output"
    secreto = "DESCRIPCION-QUE-NO-VA-AL-LOG-7f3a"
    falso = RevisorFalso([h(descripcion=secreto)])
    assert ci.main(["revisar", "--diff", str(tmp_path / "pr.diff"), "--comentarios", str(tmp_path / "comentarios.jsonl"),
                    "--sha", SHA, "--salida", str(tmp_path / "paquete"), "--github-output", str(salida_gh),
                    "--resumen", str(tmp_path / "resumen.md")], revisar_fn=falso) == 0
    log = capsys.readouterr().out
    assert "resultado=revisado" in log and secreto not in log  # El log de Actions es público
    assert secreto not in (tmp_path / "resumen.md").read_text(encoding="utf-8")
    assert "resultado=revisado" in salida_gh.read_text(encoding="utf-8")
    assert ci.main(["comentar", "--paquete", str(tmp_path / "paquete/paquete.json"), "--comentarios",
                    str(tmp_path / "comentarios.jsonl"), "--salida", str(tmp_path / "c"),
                    "--github-output", str(salida_gh)]) == 0
    cuerpo = json.loads((tmp_path / "c/cuerpo.json").read_text(encoding="utf-8"))["body"]
    assert cuerpo == (tmp_path / "c/cuerpo.md").read_text(encoding="utf-8") and secreto in cuerpo
    salida = salida_gh.read_text(encoding="utf-8")
    assert "comentario_id=\n" in salida and "rojo=false" in salida


def test_cli_sin_paquete_publica_que_no_se_pudo_revisar(tmp_path):
    (tmp_path / "comentarios.jsonl").write_text("", encoding="utf-8")
    assert ci.main(["comentar", "--paquete", str(tmp_path / "no-existe.json"), "--comentarios",
                    str(tmp_path / "comentarios.jsonl"), "--salida", str(tmp_path / "c")]) == 0
    assert "No se pudo revisar" in (tmp_path / "c/cuerpo.md").read_text(encoding="utf-8")


def test_cli_sin_clave_avisa_y_no_falla(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("config.ANTHROPIC_API_KEY", None)
    (tmp_path / "pr.diff").write_text(diff("I3", "c1"), encoding="utf-8")
    assert ci.main(["revisar", "--diff", str(tmp_path / "pr.diff"), "--comentarios", str(tmp_path / "no.jsonl"),
                    "--sha", SHA, "--salida", str(tmp_path / "p")], revisar_fn=RevisorFalso([])) == 0
    assert "::warning::" in capsys.readouterr().out
    assert json.loads((tmp_path / "p/paquete.json").read_text(encoding="utf-8"))["resultado"] == "sin_clave"


def test_cli_con_una_fuga_sube_un_paquete_rechazado(tmp_path, capsys):
    (tmp_path / "pr.diff").write_text(diff("I3", "c1"), encoding="utf-8")
    assert ci.main(["revisar", "--diff", str(tmp_path / "pr.diff"), "--comentarios", str(tmp_path / "no.jsonl"),
                    "--sha", SHA, "--salida", str(tmp_path / "p")],
                   revisar_fn=RevisorFalso([h(descripcion="sk-ant-api03-filtrada")])) == 0
    texto = (tmp_path / "p/paquete.json").read_text(encoding="utf-8")
    assert "sk-ant-api03" not in texto and json.loads(texto)["resultado"] == "rechazado"
    assert "::warning::" in capsys.readouterr().out


def test_cli_rechaza_un_sha_que_no_es_de_git(tmp_path):
    assert ci.main(["revisar", "--diff", "x", "--comentarios", "x", "--sha", "main; rm -rf /",
                    "--salida", str(tmp_path)]) == 2


def test_evals_usa_las_mismas_fugas():
    from evals import revision as ev
    assert ev.SECRETOS is ci.SECRETOS and ev.fugas is ci.fugas


# --- El workflow -----------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def wf() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _pasos(wf, job) -> list[dict]:
    return wf["jobs"][job]["steps"]


def test_workflow_eventos_concurrencia_y_permisos(wf):
    texto = "\n".join(l for l in WORKFLOW.read_text(encoding="utf-8").splitlines() if not l.lstrip().startswith("#"))
    eventos = wf[True]  # YAML 1.1 lee la clave "on" como True
    assert list(eventos) == ["pull_request"] and "pull_request_target" not in texto
    assert eventos["pull_request"]["types"] == ["opened", "synchronize", "reopened", "ready_for_review"]
    assert wf["concurrency"] == {"group": "revision-pr-${{ github.event.pull_request.number }}",
                                 "cancel-in-progress": True}
    assert wf["permissions"] == {}
    assert wf["jobs"]["revisar"]["permissions"] == {"contents": "read", "pull-requests": "read"}
    assert wf["jobs"]["comentar"]["permissions"] == {"contents": "read", "pull-requests": "write"}
    assert wf["jobs"]["revisar"]["if"] == "github.event.pull_request.draft == false"
    assert "draft == false" in wf["jobs"]["comentar"]["if"] and wf["jobs"]["comentar"]["needs"] == "revisar"
    assert "head.repo.full_name == github.repository" in wf["jobs"]["comentar"]["if"]  # forks: sin escritura


def test_workflow_el_secret_solo_en_el_paso_del_revisor(wf):
    con_secret = [(job, p.get("name")) for job in wf["jobs"] for p in _pasos(wf, job) if "secrets." in json.dumps(p)]
    assert con_secret == [("revisar", "Revisar")]
    assert "secrets." not in json.dumps({k: v for k, v in wf["jobs"]["revisar"].items() if k != "steps"})
    assert "secrets." not in json.dumps(wf["jobs"]["comentar"])
    con_token = [(job, p.get("name")) for job in wf["jobs"] for p in _pasos(wf, job) if "github.token" in json.dumps(p)]
    assert all(nombre in ("Leer los comentarios del PR", "Publicar el comentario") for _, nombre in con_token)
    assert ("revisar", "Publicar el comentario") not in con_token


def test_workflow_acciones_fijadas_y_cli_fija(wf):
    usos = [p["uses"] for job in wf["jobs"] for p in _pasos(wf, job) if "uses" in p]
    assert usos and all(u.split("@")[1].isalnum() and len(u.split("@")[1]) == 40 for u in usos)
    instalar = next(p["run"] for p in _pasos(wf, "revisar") if "npm install" in p.get("run", ""))
    assert "@anthropic-ai/claude-code@2.1.357" in instalar and "claude --version" in instalar


def test_workflow_codigo_de_la_base_sin_credenciales_y_artifact_corto(wf):
    checkouts = [p for job in wf["jobs"] for p in _pasos(wf, job) if p.get("uses", "").startswith("actions/checkout")]
    assert len(checkouts) == 2 and all(p["with"]["persist-credentials"] is False for p in checkouts)
    diff_paso = next(p for p in _pasos(wf, "revisar") if p.get("id") == "diff")
    assert 'git checkout --quiet --detach "$BASE_SHA"' in diff_paso["run"]
    orden = [p.get("id") or p.get("name") for p in _pasos(wf, "revisar")]
    assert orden.index("diff") < orden.index("revisar")  # Nada del PR corre: primero se vuelve a la base
    assert next(p for p in _pasos(wf, "comentar") if p.get("uses", "").startswith("actions/checkout"))["with"][
        "ref"] == "${{ github.event.pull_request.base.sha }}"
    subir = next(p for p in _pasos(wf, "revisar") if p.get("uses", "").startswith("actions/upload-artifact"))
    assert subir["with"]["retention-days"] == 1 and subir["with"]["path"].endswith("paquete.json")


def test_workflow_sin_texto_del_pr_interpolado_en_run(wf):
    for job in wf["jobs"]:
        for p in _pasos(wf, job):
            run = p.get("run", "")
            assert "${{" not in run, f"{job}/{p.get('name')}: usa env:, no ${{{{ }}}} dentro de run"
    texto = WORKFLOW.read_text(encoding="utf-8")
    for peligroso in ("pull_request.title", "pull_request.body", "head.ref", "head_ref"):
        assert peligroso not in texto
