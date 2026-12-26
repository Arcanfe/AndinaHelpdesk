# El revisor de código en cada PR (GitHub Actions)

Etapa 6.6 (bitácora #101). El workflow `.github/workflows/revision.yml` revisa cada PR con el revisor de la Fase 6
(`claude -p` con Haiku, sin herramientas, el diff por stdin) y deja **un único comentario** con los hallazgos. Al
volver a revisar el mismo PR (un commit nuevo), reporta solo lo nuevo y dice qué sigue abierto y qué se resolvió.

## 0. Antes del Action: el revisor en local y su evaluación

El Action corre el mismo revisor que se puede correr en local. Los dos usan `ANTHROPIC_API_KEY` de `.env` y la CLI
`claude` en el `PATH`.

- **Una revisión local:** `python -m revision.revisar ARCHIVO.diff` (o `git diff | python -m revision.revisar - --si`).
  - Muestra el costo estimado y pide confirmación.
  - **Costo:** unos 0,001 USD por diff (0,0008 a 0,003 USD), con un tope de 0,10 USD.
  - Guarda la salida en `registros/revision/<fecha-hora>/`.
- **La evaluación con casos plantados:** `python -m evals.revision --corridas 5 --conjunto regresion,dificil`.
  - Son 115 revisiones, unos 0,1 USD, con un tope de 1 USD por lote.
  - Con `--conjunto regresion` solo son 60 revisiones, unos 0,04 USD.
  - `python -m evals.revision --calificar "registros/revision/lote-*"` recalifica sin API.
- **En el Action:** unos 0,0015 a 0,003 USD por revisión de un PR, medido en el PR real de la bitácora #101.

## 1. Crear una clave exclusiva para CI, con límite de gasto

No uses tu clave personal: si el workflow la filtrara o la usara de más, afectaría todo lo demás. Una clave solo para
CI, en un workspace propio con límite de gasto, acota el daño a ese límite.

1. En la [Claude Console](https://platform.claude.com), ve a **Settings → Workspaces**
   (`platform.claude.com/settings/workspaces`) y haz clic en **Create workspace**. Ponle un nombre claro, por ejemplo
   `andina-ci`.
2. Fija su **límite de gasto mensual**: en **Spend limits** (`platform.claude.com/spending/spend-limits`), bajo
   **Workspace limits**, elige el workspace y haz clic en **Set limit** junto a **Monthly spend limit**. Una revisión
   cuesta del orden de 0,001 a 0,003 USD (tope en código: 0,10 USD por revisión); 5 USD al mes alcanzan para miles de
   revisiones. Puedes agregar avisos por correo en **Email notifications**.
   El límite de un workspace nunca supera el de la organización; si no lo fijas, es el de la organización.
3. Crea la clave **en ese workspace**: en **API keys** (`platform.claude.com/keys/api-keys`), haz clic en
   **Create key** (si el diálogo ofrece otras formas de conectar, elige **Somewhere else**) y pon **Scope** en el
   workspace `andina-ci`. Una clave con alcance de un workspace solo funciona en ese workspace. Elige un
   **vencimiento** (por ejemplo, una fecha a unos meses): no se puede cambiar después, y una clave que vence limita
   cuánto sirve si se filtra. Copia la clave al crearla.
4. Si un día la clave se filtra, en la misma página **Disable** la apaga (se puede deshacer) y **Delete** la borra;
   crea otra y reemplaza el secret: el workflow no cambia.

## 2. Agregarla como secret del repositorio

1. En GitHub, ve al repositorio → **Settings → Secrets and variables → Actions**.
2. **New repository secret**, nombre `ANTHROPIC_API_KEY`, y pega la clave.
3. No la escribas en ningún archivo, ni en `.env` de este repo en un commit: el único lugar es el secret.

GitHub enmascara los secrets en los logs, pero el workflow además no los imprime: el secret solo existe como variable
de entorno del paso "Revisar".

## 3. Qué hace cada job

El workflow corre en `pull_request` (`opened`, `synchronize`, `reopened`, `ready_for_review`), salta los borradores y
cancela la corrida anterior del mismo PR si llega un commit nuevo (`concurrency`). **No** usa `pull_request_target`.

La idea central es la **separación de privilegios**: ningún job tiene a la vez la clave y permiso de escritura.

| Job | Permisos | Secret | Qué hace |
|---|---|---|---|
| `revisar` | `contents: read`, `pull-requests: read` | `ANTHROPIC_API_KEY`, solo en el paso "Revisar" | Arma el diff (base…cabeza del PR), vuelve al código de la **base**, instala Python y la CLI de Claude Code **2.1.357** (fija), lee el estado anterior del comentario del bot, corre el revisor y sube `paquete.json` (validado: esquema y fugas) como artifact, con retención de 1 día. |
| `comentar` | `contents: read`, `pull-requests: write` | ninguno | Trae el código de la **base**, baja el paquete, lo **vuelve a validar**, neutraliza menciones (`@`), HTML y Markdown, limita la longitud y crea o edita el único comentario del bot. |

- **El código que corre es el de la rama base**, en los dos jobs. El PR solo aporta el diff: un PR que cambie
  `revision/` (el prompt, el esquema, la validación) se revisa con el revisor de la base, y su código no corre con la
  clave ni con permiso de escritura.
- **El estado** de la revisión incremental va oculto al final del comentario (`<!-- andina-revision-estado:v1:… -->`,
  en base64). Solo se lee de comentarios de `github-actions[bot]` que empiezan con `<!-- andina-revision -->`: un
  comentario de otra persona con el mismo marcador se ignora. Si el estado no se puede leer, la revisión es completa
  y el comentario lo dice.
- **Desde el segundo commit**, la revisión es incremental: el revisor recibe los hallazgos anteriores (como dato no
  confiable), reporta solo lo nuevo y clasifica cada anterior como abierto o resuelto (validado en código).
- **Las acciones** de GitHub van fijadas por SHA completo (con su versión en un comentario).

## 4. Qué se publica y qué no

El repositorio es público: el comentario, los logs y los artifacts los puede ver cualquiera.

- **El log** solo muestra conteos (resultado, hallazgos, costo, tipo de falla), nunca el texto del modelo.
- **El artifact** es solo `paquete.json`, ya validado en `revisar`, y se borra al día.
- **Fugas:** si algo de la salida se parece a una clave (`sk-ant`, `ANTHROPIC_API_KEY`, `ghp_`, `ghs_`,
  `github_pat_`), el paquete sale sin contenido y el comentario dice "No se publicó la revisión", nombrando solo el
  campo donde estaba. En ese caso el job `comentar` termina en rojo.

## 5. Fallas, forks y el primer PR

- **La revisión falló** (la API, el tope, dos salidas inválidas): el comentario dice **"No se pudo revisar: …"** y el
  check queda verde, con un aviso. La revisión es consultiva: nunca se publica "sin hallazgos" si no se revisó. El
  estado anterior se conserva, así que la próxima revisión sigue siendo incremental contra la última buena.
- **El job `revisar` se cayó** sin dejar paquete: `comentar` publica "No se pudo revisar: el job de revisión no
  terminó".
- **PRs de forks:** GitHub no les da el secret ni un token con escritura. `revisar` termina con un aviso
  ("no hay ANTHROPIC_API_KEY…") sin fallar el PR, y `comentar` no corre.
- **El primer PR** (el que agrega este workflow y `revision/ci.py`) no se puede revisar a sí mismo: el código sale de
  la base, que todavía no lo tiene, y el job termina con un aviso. Fusiónalo y prueba con un PR siguiente.

## 6. Proteger el workflow

En un PR del mismo repositorio, GitHub corre el workflow **tal como está en el PR**: quien puede abrir ramas aquí puede
cambiarlo. Para que un cambio a `.github/` no pase sin revisión, protege la rama principal (Settings → Branches o
Rulesets: PR obligatorio con aprobación) y, si hay más personas, agrega un `CODEOWNERS` con `.github/` a tu nombre.

## 7. Probarlo sin GitHub

```bash
python -m revision.ci revisar --diff revision/casos/incremental/I3-c1.diff --comentarios vacio.jsonl \
  --sha 1111111111111111111111111111111111111111 --salida /tmp/p1        # usa la API (unos 0,001 USD)
python -m revision.ci comentar --paquete /tmp/p1/paquete.json --comentarios vacio.jsonl --salida /tmp/c1   # sin API
```

`comentar` deja `cuerpo.md` (para leerlo) y `cuerpo.json` (lo que se envía a GitHub). Las pruebas sin API están en
`tests/test_ci_revision.py`, incluida una revisión del workflow (permisos, secret, acciones fijadas, código de la base).
