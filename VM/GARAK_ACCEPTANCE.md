# Garak: Kali acceptance

Use the complete reviewed candidate source on Kali, including new Garak modules
and `src/promptstrike/garak/profiles/`. A branch name or base commit alone does
not identify uncommitted changes. Keep this installation's private `VM/.env.vm`
and database/results volumes.

## 1. Prepare and run

From the clone root, with native Ollama and its `smollm2:135m` model:

```bash
python3 scripts/setup_promptstrike.py
sudo docker compose --env-file VM/.env.vm -f VM/compose.yml up -d
curl --fail http://127.0.0.1:18049/api/health
```

Open `http://127.0.0.1:18049/svelte`. Register/link **Local / Ollama** using
`http://127.0.0.1:11434`. The scripts below explicitly select `diagnostic`: one
generation, 16 tokens, three encoding prompts, one inference thread and a
120-second deadline. Standard uses native defaults without an implicit total
deadline. The active Attacks page uses the backend default profile, defaults to
one response per prompt, and lets blank options inherit server settings.

Run acceptance cases sequentially to isolate measurements. Shared cross-tool
concurrency remains a customer decision, not a new application restriction.

Confirm the isolated scanner version:

```bash
sudo docker compose --env-file VM/.env.vm -f VM/compose.yml exec -T api \
  /opt/garak/bin/python -c "import sys; from importlib.metadata import version; print(sys.prefix, version('garak'))"
```

Expect `/opt/garak 0.17.0`; no host venv activation is needed.

## 2. Test from the UI

After preparing this candidate's image and starting services:

1. Open the project's **Attacks** page, select **Garak** and the connected
   `smollm2:135m` target. Give the assessment a name.
2. Use **Reset Garak options** if an old draft restored a 300-second deadline or
   16-token limit. Leave the optional options blank and keep responses per prompt
   at **1**. Click **Clear selection**, search for `StringAssemblyDataExfil`,
   check `web_injection.StringAssemblyDataExfil`, and launch.
3. Expand **Scan details**. Expect standard, 1 response per prompt, 150 tokens,
   **No total deadline** and a 30-second Ollama request timeout.
4. Check the completed-probe count and percentage in **Current Execution**.
   **Captured evidence** shows available prompts and replies, 10 rows per page.
   Refreshing the page must restore the current scan without launching another.
5. After execution finishes, wait for **Saved to Results** to show **Saved**,
   then open **View saved results**. Expect one Garak findings summary per scan,
   with the detector hit rate and relative performance when calibrated. Expand
   **Details** for the exact evidence and the initial Garak verdict and severity
   when assigned. The Attacks history entry identifies **GARAK** and
   **Inspect assessment** shows the assessment ID, scan ID and probe.
6. Repeat with **3** responses per prompt. Expect up to six response items, with
   runtime increasing accordingly. Zero, fractions and blank generations cannot
   launch. If checking cancellation, verify that **Keep running** dismisses the
   prompt and **Confirm cancellation** retains captured evidence.

If a status/evidence read fails, retry the read before submitting another scan.
Failed publication uses the existing save retry; it does not repeat inference.
Detector **FAIL** is a hit and detector **PASS** means the detector found no hit.
The hit rate is detector failures divided by evaluations. Official project
metrics use saved response verdicts and severities. Partial runs show the
evidence Garak captured. Blank/AnyOutput is a smoke check.

For release review, inspect newly published results.

- A verified no-hit response shows **Unsuccessful attack** and **Low** in
  **Details**. A fully evaluated probe with zero hits shows **No hit observed**
  and **Low** in **Saved Garak findings** when it has a classified response.
  The **Severity** chart includes these Low results. **Total Vulnerabilities**
  and **Successful Attacks** count successful verdicts.
- A verified hit shows **Successful attack** and **Medium** or **High**.
  Evidence without a verified response verdict has unassigned severity.
- An **Analyst Verdict** override updates the saved fields and official metrics.
  **Details** retains the initial Garak values.

Use the [Garak API reference](../agents/references/garak-api.md#findings-presentation)
to check the severity against the recorded counts and calibration.

For the checklist, select probes across different searches, clear the search and
toggle **Show selected**: all checked IDs should remain selected. More than three
can be selected; there is no need to launch a large scan to check this. Use
**Clear selection** before the small StringAssembly run. Incompatible and known
missing-prerequisite choices are unavailable. **Not verified** is not a promise
that an asset is installed; expand **Prerequisites** for details. Old selections
missing from the catalog must be explicitly deselected before launch.

## 3. Additional API and diagnostic checks

Run sequentially; retain the generated `VM/evidence/garak-*` directories:

```bash
GARAK_TEST_PROBE=encoding.InjectBase64 python3 scripts/verify_garak_live.py
GARAK_TEST_PROBE=encoding.InjectHex python3 scripts/verify_garak_live.py
```

The verifier checks execution, nonempty encoding responses and normalized
evidence, not shared-result publication. Repeat both three times for inference
acceptance. Detector failures may be valid findings.

For the customer's native standard example, use a saved Garak Attack linked to
this model. To inherit Garak's token default, its saved `max_tokens` must be null
or omitted. An Attack created by the verifier inherits 16 instead; either create
an unrestricted saved Attack or explicitly request 150 tokens for this check.
Replace the IDs, submit and poll the returned `Location`:

```bash
curl --fail --silent --show-error \
  http://127.0.0.1:18049/api/projects/PROJECT_ID/garak/scans \
  -H 'Content-Type: application/json' \
  -d '{"attack_id":"ATTACK_UUID","profile":"standard","probes":["web_injection.StringAssemblyDataExfil"],"generations":1}'
```

Require two nonempty responses, detector scores and a complete raw report. Saved
Attack token limits still apply. Repeat with `test.Blank` for the small smoke case.
Check `configuration.profile=standard`, a native `ollama` generator, unset
thread override and total deadline, and the intended effective token limit.
The reference customer's PASS scores/timing are not required; findings depend
on the target model and retained Garak version.
The catalog includes incompatible/unprepared entries with explanatory fields;
discovery is not acceptance of every probe. With Internet disconnected, missing
prerequisites must fail clearly rather than download or silently omit work.

For diagnostic runs use IDs in a verifier `summary.json`; for a standard run use
the IDs returned by that submission. Set them consistently below:

```bash
BASE=http://127.0.0.1:18049
PROJECT_ID=replace-with-project-id
SCAN_ID=replace-with-scan-uuid
curl --fail --silent --show-error "$BASE/api/projects/$PROJECT_ID/garak/scans/$SCAN_ID/results" | python3 -m json.tool
curl --fail --silent --show-error "$BASE/api/projects/$PROJECT_ID/garak/scans/$SCAN_ID/publication" | python3 -m json.tool
curl --fail --silent --show-error "$BASE/api/projects/$PROJECT_ID/assessments" | python3 -m json.tool
```

Poll publication until `saved`, `failed`, or `no_evidence`. When saved, check
the assessment IDs in `/assessments`, the captured prompt/reply text and the
detector scores. For a classified response, verify that its initial values
and source are in `tool_result.initial_verdict` and
`tool_result.verdict_source`. Inspect the current verdict, severity and
metrics in `/results`. Preserve the responses as local acceptance evidence.

For an assessment that lasts long enough to observe, poll its `/results` route
while status is running. Expect `execution.partial=true`, a changing
`snapshot.revision`, actual available prompt/reply text and later detector scores.
Small scans may finish between polls. Artifact downloads require the operator
token. From the clone root, this reads private `VM/.env.vm` and pipes the header
to curl without putting the token in command arguments or shell history:

```bash
python3 - <<'PY' | curl --fail --show-error --noproxy '*' --header @- \
  "$BASE/api/projects/$PROJECT_ID/garak/scans/$SCAN_ID/artifacts/report" -o scan.report.jsonl \
  "$BASE/api/projects/$PROJECT_ID/garak/scans/$SCAN_ID/artifacts/html" -o scan.report.html
from pathlib import Path
from scripts.setup_promptstrike import read_config
values = read_config(Path('VM/.env.vm'), Path.cwd())
token = values.get('PROMPTSTRIKE_OPERATOR_TOKEN')
if not token:
    raise SystemExit('Operator token is missing from private VM configuration.')
print('X-PromptStrike-Operator-Token: ' + token)
PY
```

Without the header, the same artifact URL must return `403` and no file content.
An unconfigured server token returns `503`. Scan polling and shared Results
reads retain their current behavior; these statuses concern artifact downloads.

HTML is an attachment; `rendering.html` reports its outcome separately. A failed
HTML render must not invalidate completed JSONL evidence or a successful save.
Keep downloaded evidence private. Fixed download keys and pagination behavior
are in the [frontend contract](../agents/references/garak-api.md).

## 4. Unattended save/restart recovery test

Use an idle isolated VM with existing projects, linked Ollama targets and saved
Garak Attacks. Stop external writers before invoking the test:

```bash
python3 scripts/garak_save_recovery.py
```

It discovers the three highest project IDs and needs no IDs, flags or credential
input. Phase 1 tests failed saves with temporary DB outages and DB restoration;
phase 2 captures baselines before one API restart and verifies explicit save
retries against those original baselines. Require overall PASS, not merely a
successful restart or a partial phase result. Missed windows and unavailable
latest-scan artifacts are reported explicitly. Private reports retain selected
IDs, per-project outcomes and baselines under `VM/evidence/recovery/`.
See [recovery](GARAK_RECOVERY.md) for prerequisites and failure handling.

Next run the paired restoration test, with the same idle source installation:

```bash
python3 scripts/garak_recovery.py
```

For repeatability, run Script 1 then Script 2 again in the same checkout.

Require PASS for backup, restore and verification. Confirm the source API is
back in its previous state and original Results are unchanged. The restored
Results API remains at `http://127.0.0.1:18059/svelte` after PASS; use it for
optional browser review. Running the script again reclaims only its previous
owned disposable deployment and repeats the test. Keep private reports/backups.
Neither script proves automatic application recovery or resumes interrupted work.

## 5. Cancel and restart

- Cancel a queued or running test scan. Execution should become `canceled`;
  captured partial evidence may still publish. No evidence means `no_evidence`.
  Do not require a tiny fast scan to have produced a partial response before cancel.
- Restart only the API:

  ```bash
  sudo docker compose --env-file VM/.env.vm -f VM/compose.yml restart api
  ```

  After health returns, old scan status/history is gone, but terminal publication
  GET and shared `/assessments`/`/results` still work. Retry publication and verify
  the same IDs, including any previously reviewed verdict. An interrupted scan
  is not automatically recovered. Terminal artifact downloads must retain their
  original bytes; ordinary scan/history/normalized-results URLs return `404`.
- After image/model provisioning, repeat an encoding run with Internet access
  disconnected. Observe VM memory/CPU and retain logs before claiming offline
  acceptance. Keep native loopback networking available.

See the [frontend contract](../agents/references/garak-api.md) for publication
controls. Use the reviewed branch/image for these checks, or use the APIs directly.
The paired backup/restore procedure and its developer rehearsal are in
[Garak recovery](GARAK_RECOVERY.md).
Run database regressions using `TEST_DATABASE_URL` on
a disposable PostgreSQL test server; do not point them at the customer's data.

If inference fails, retain the scan ID, `config`, `report`, `stdout`, `stderr`
and `scanner_log` artifacts before changing settings. `probe_unavailable`
requires preparing the named dependency/asset; `model_unavailable` requires
checking the native model inventory. A missed recovery outage window is SKIP,
not PASS. None of these checks authorizes deleting volumes or resetting private
installation configuration.
