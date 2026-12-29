# Garak integration

Garak runs through the shared PromptStrike backend and publishes terminal
evidence through Team 14's existing AssessmentRepository and Results API.

- [VM setup](../../../README.md#customer-kali-installation) for dependencies and startup.
- [Kali acceptance](../../../VM/GARAK_ACCEPTANCE.md): customer examples, live evidence and recovery checks.
- [Garak API](../../../agents/references/garak-api.md): execution, publication and frontend request/response contracts.

## Start and verify on Kali

Use the complete candidate source on the VM, including new modules and YAML
profiles. Run from its checkout root; retain private `VM/.env.vm` and volumes:

```bash
python3 scripts/setup_promptstrike.py
sudo docker compose --env-file VM/.env.vm -f VM/compose.yml up -d
curl --fail http://127.0.0.1:18049/api/health
python3 scripts/verify_garak_live.py
```

Expected health: `{"status":"ok","database":"connected"}`. The verifier's default
Blank scan checks connectivity/API behavior; use the acceptance guide for real
Base64/Hex evidence and the customer's standard StringAssembly example.

Root and VM Compose build the root Dockerfile's `full-api` target. The app
invokes Garak **0.17.0** through its isolated `/opt/garak/bin/python` environment.

## Registered model connections

Register the model in the project, run **Test connection**, then select it in a
saved Garak Attack. Trusted registration authorizes that destination for Garak;
provider display names do not restrict execution. No per-model or per-host
Compose/environment change is required. The backend checks the saved target,
tested status and listed model again before execution.
`GARAK_APPROVED_ENDPOINTS` no longer filters these asynchronous scans; the
separate shared tool resolver keeps its existing policy.

| API | Registered base URL example | Execution |
| --- | --- | --- |
| Native Ollama | `http://10.0.2.2:11434` for Windows-host Ollama from Kali NAT | Native chat in standard mode; REST generate in diagnostic mode. |
| OpenAI-compatible chat | `https://api.groq.com/openai/v1` | Garak's built-in REST generator uses `/chat/completions`. |

Discovery checks `/api/tags` or `/models`; use the API base URL, including its
prefix where required. Model IDs must match the returned list (native Ollama
also accepts its usual `:latest` alias). Other HTTP API formats need an adapter;
a successful connection test alone does not establish chat-protocol support.

Authenticated APIs accept an optional temporary bearer `api_key` in the
scan POST body. The connection-test key is not saved or reused. The scan key
stays in process memory and the scanner environment, then is discarded; it is
excluded from saved configuration, artifacts and job responses. Literal key
echoes in model responses are redacted before evidence capture.
Keys require HTTPS except for loopback test services. Redirects are refused.

## Profiles and effective settings

| Setting | `standard` — default | `diagnostic` — explicit tests |
| --- | --- | --- |
| Native Ollama transport | `ollama`, resolving to `ollama.OllamaGeneratorChat` | Built-in REST `/api/generate` |
| Generations | Garak default: 5 | 1 |
| Output tokens | Garak default: 150, unless overridden/inherited | At most 16 |
| Soft prompt cap | Garak default: 256 | 3 |
| Temperature | Model default | 0.1 by default |
| Native Ollama thread override | 1 (shared default) | 1 |
| Connector timeout | 30 seconds | 60 seconds |
| Total deadline | Optional; none by default | At most 120 seconds |
| Extended detectors | Enabled | Disabled |

Profiles are reviewed repository equivalents in [standard.yaml](profiles/standard.yaml)
and [diagnostic.yaml](profiles/diagnostic.yaml), not the customer's original YAML.
Each run retains its effective `scan.config.yaml` and settings/source metadata.
Compatible chat APIs use REST in both profiles and receive `max_tokens`,
`temperature` when set, and `stream=false`; Ollama thread/options fields are not
sent to those APIs.

Standard inference uses the shared `ollama_inference_options()` helper in
`promptstrike.llm.inference_options`. The worker adds `num_thread` to the pinned
Garak 0.17.0 native connector's option map so both chat and generate requests
forward the setting. Plain `python -m garak` does not install this adapter; use
the application worker entrypoint. Revalidate the adapter when changing Garak.
See [shared inference settings](../../../README.md#shared-ollama-inference-settings)
for adoption by other tools.

Non-null request values win, followed by saved Attack token settings, profile
values and Garak defaults. Null/omitted settings inherit; null does not clear a
saved token limit. Standard has no old integration-only numeric ceilings.
Diagnostic overrides remain bounded. Target authorization and output locations
remain server-controlled. Legacy global `GARAK_PROMPT_CAP` and
`GARAK_OLLAMA_NUM_THREADS` values no longer force diagnostic behavior.

The active project **Attacks** page defaults to one response per prompt and
reads the backend's default profile and limits. Blank token, temperature and
total-deadline fields inherit server defaults. Old saved draft overrides remain
visible; **Reset Garak options** clears them. Three generations of StringAssembly
can produce six responses because the probe has two prompts. The page shows
effective settings and captured evidence while execution is active.

## Assessment flow

Under `P = /api/projects/{project_id}`:

1. Register and test the project's model connection; save a Garak Attack.
2. Read `GET P/garak/probes`; submit `POST P/garak/scans` with its `attack_id`.
   The API returns `202`, a scan ID and status `Location`.
3. Poll status and `GET P/garak/scans/{scan_id}/results` for live evidence.
4. After execution ends, continue polling `/publication` until saving settles.
5. Read saved rows through `GET P/assessments` or `GET P/results`.

History and cancellation are available under `/garak/scans`. The UI asks for
confirmation before requesting cancellation. Execution, publication and HTML
rendering have separate statuses.

The scan screen and shared Results show Garak's probe/detector PASS/FAIL counts
and detector hit rate (failed ÷ evaluated). One scan summary is displayed once,
even when several response assessments retain it. Partial evidence qualifies the
finding. Expand response details for the saved prompt, reply and detector scores.

On first publication, verified security detector evidence can initialize a
response's verdict. A detector hit is a **Successful attack**. A response with
verified passes from all applicable security detectors is an **Unsuccessful
attack** with **Low** severity. Evidence without an initial verdict appears as
**Not reviewed** with unassigned severity.
Verified hits start at **Medium** and can rise to **High** under the hit-rate or
calibrated Z-score rules. The probe summary shows the highest initial severity
from responses that support its outcome. **Analyst Verdict** edits the saved
verdict or severity, and Details retains both original Garak values. Official
metrics use the current saved fields. See the
[publication and severity rules](../../../agents/references/garak-api.md#findings-presentation).

Failed saves retain immutable manifests/receipts and can be retried without
inference through `POST .../scans/{scan_id}/publication/retry`. It requires the
private `X-PromptStrike-Operator-Token` header. Repeated saves retain assessment
IDs and analyst edits. See the [Garak API reference](../../../agents/references/garak-api.md)
for response examples.

## Catalog and offline prerequisites

The catalog comes from the pinned runtime's shipped plugin metadata. Select
exact `module.Class` IDs; no wildcards, module-wide selectors or client YAML
paths. Omitted selection stays `encoding.InjectBase64`. Explicit inactive-by-default
choices such as `test.Blank` and the customer's
`web_injection.StringAssemblyDataExfil` are supported.

Entries describe text/Ollama compatibility, detectors and known prerequisites.
Both Garak components use the same searchable checklist: select across searches,
use Show selected to inspect checked IDs and Clear selection to reset. There is
no three-probe limit or modifier-click requirement. Descriptions and prerequisite
details remain visible; known unavailable choices cannot be newly selected.
An unavailable saved selection must be explicitly removed before running.
Compatibility is not proof that assets are provisioned; `available: null` means
unverified. Selected probes/detectors initialize before inference. Unknown or
incompatible IDs return `400`; known missing dependencies return `409`.
Later initialization failures produce `probe_unavailable` with log guidance.

The scanner entrypoint is
`/opt/garak/bin/python -m promptstrike.garak.garak_runtime scan --config ...`.
It runs Garak's CLI with the retained YAML, offline Hugging Face flags and Python
network restrictions permitting only the registered model endpoint after checks.
Normal scanning installs/downloads no prerequisites. This dependency policy is
not an operating-system sandbox for arbitrary third-party code.

## Live evidence, artifacts and restart

The worker tails complete JSONL records, buffers unfinished lines and atomically
writes normalized snapshots. Later records enrich actual attempt/output evidence.
Active and interrupted evidence is marked partial. Current Execution shows
completed probes as a fraction of selected probes. It displays 0% before the
first probe finishes, alongside the indeterminate bar. Publication waits for
terminal execution.

`/results` returns the full snapshot by default. Current Execution requests 10
evidence rows per page. API clients can request `limit` and `offset` and retain
`snapshot.revision` across pages. On `409 snapshot_changed`, return to offset zero
and replace the displayed evidence with the new snapshot.

Download `GET .../scans/{scan_id}/artifacts/KEY` using `config`, `report`,
`normalized`, `stdout`, `stderr`, `scanner_log`, `html`, `html_status` or `status`.
No filesystem paths are accepted. Downloads verify saved ownership; HTML is an
attachment, never inline. `rendering.html` independently reports `pending`,
`ready`, `failed` or `not_generated`. HTML-only failure preserves valid JSONL
inference and evidence. The [normalized format](NORMALIZED_FORMAT_DRAFT.md)
describes identity, partial evidence and shared-results mapping.

One in-process worker owns Garak jobs. API restart loses queue/status/history;
interrupted inference does not resume. Persistent database/results volumes retain
shared assessments and terminal files. Terminal publication retry and downloads
can work after restart with valid ownership; ordinary scan/results routes return
`404` for old IDs. Keep both stores together for backup/restore.

## Operator scripts

Scripts resolve the checkout from their own location; an absolute script path
also works from another directory.

| Script | Purpose |
| --- | --- |
| [`scripts/setup_promptstrike.py`](../../../scripts/setup_promptstrike.py) | Prepare dependencies/private configuration; start services separately. |
| [`scripts/verify_garak_live.py`](../../../scripts/verify_garak_live.py) | Explicit diagnostic connectivity/encoding checks. |
| [`scripts/garak_save_recovery.py`](../../../scripts/garak_save_recovery.py) | Unattended failed-save/retry and API-restart testing. |
| [`scripts/garak_recovery.py`](../../../scripts/garak_recovery.py) | Paired backup, isolated restoration and verification. |

On an idle isolated VM with local images and noninteractive Docker access:

```bash
python3 scripts/garak_save_recovery.py
python3 scripts/garak_recovery.py
```

These tests stop/restart shared services. No input is required; zero eligible
cases or missed outage windows cannot pass. Private evidence/backups stay under
ignored `VM/evidence/`. Successful restoration leaves a separate Results review
API on loopback port 18059. Follow the [recovery guide](../../../VM/GARAK_RECOVERY.md)
for repeatability checks and failure handling. Automatic recovery and live
routing changes are outside these tests.

## Development entrypoints and checks

Use `promptstrike.garak.garak_app:app` with one Uvicorn worker for the combined
API and asynchronous routes. `promptstrike.app:app` alone omits those routes;
`backend.phase2_app:app` remains a compatibility alias. The trusted operator
runner `python -m promptstrike.garak.garak_scan` is a separate JSON-file flow.

Core modules separate execution (`garak_service`/`garak_runtime`), profiles and
catalog, report normalization/snapshots, in-memory jobs, publication, and HTTP
artifact access. Tests live under the shared `tests/garak/` tree.

With declared development dependencies installed:

```bash
python -m pytest tests/garak tests/test_vm_setup.py tests/test_vm_runtime.py -q
```

The full suite needs disposable PostgreSQL configuration from the
[project README](../../../README.md). Opt-in Docker tests use local images and
controlled model fixtures. They supplement real Kali/model/resource acceptance.
