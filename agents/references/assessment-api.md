# Assessment and PyRIT API guide

The combined `promptstrike.app:app` application exposes saved-attack execution,
reviewed transcript imports, assessment results, and analyst verdicts. This
guide describes the implemented API. Use the running application's `/docs` and
`/openapi.json` for request schemas. Follow the
[local runtime setup](../../README.md#project-api-runtime) or the
[customer Kali installation](../../README.md#customer-kali-installation) for deployment.
See the [workflow architecture](../architecture/assessment-workflow.md) for
component responsibilities and execution boundaries.

## Identity and execution paths

Project IDs are positive signed bigints, represented as decimal strings in
these API responses. Attack, LLM, assessment, and import-batch IDs are UUIDs.
Execution uses the saved attack's project-linked target. The shared coordinator
and SDK path resolve project membership and the server endpoint allowlist through
[`TargetResolver`](../../src/promptstrike/target_resolver.py).

| Path | Input executed | Assessment persistence |
| --- | --- | --- |
| Shared `/attacks/{attack_id}/run`, method `custom` | Saved prompt or server-resolved saved template | Captured prompt/reply is stored with a null verdict; an execution failure can also produce a failed assessment |
| Shared `/attacks/{attack_id}/run`, method `pyrit` | Bounded CLI scenario dataset | A completed scan awaits reviewed transcript import; completion alone creates no assessment row |
| Dedicated `/attacks/{attack_id}/pyrit/run` | Bounded CLI scenario dataset | Returns a scan receipt awaiting reviewed transcript import |
| `/attacks/{attack_id}/pyrit-web/run` | Saved attack's resolved prompt, including saved-template payloads | Creates a pending row, then updates that same row with the SDK response or failure |

The shared route accepts an empty body or no body; additional request fields
are rejected. Its caller cannot override the saved target, model, prompt, or
execution settings. PyRIT SDK prompt execution uses its dedicated route rather
than replacing the shared route's scenario behavior.

## Routes and operator access

All paths below begin with `/api/projects/{project_id}`.

| Method | Path suffix | Success | Operator token |
| --- | --- | --- | --- |
| POST | `/attacks/{attack_id}/run` | 200, execution result | Required for method `pyrit` |
| POST | `/attacks/{attack_id}/pyrit/run` | 200, scenario receipt | Required |
| POST | `/attacks/{attack_id}/pyrit/import` | 201, batch and assessment IDs | Required |
| GET | `/pyrit/options` | 200, registered LLM metadata | Required |
| POST | `/attacks/{attack_id}/pyrit-web/run` | 202, pending assessment receipt | Required |
| GET | `/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}` | 200, saved SDK assessment | Required |
| GET | `/results` | 200, `{project_id, metrics, assessments}` | No operator-token gate |
| GET | `/assessments` | 200, assessment array | No operator-token gate |
| PATCH | `/assessments/{assessment_id}/verdict` | 200, updated assessment | Required |

For gated routes, send `X-PromptStrike-Operator-Token` matching the backend's
private `PROMPTSTRIKE_OPERATOR_TOKEN`. An unconfigured token returns 503; a
missing or incorrect request token returns 403. Send the token as a header,
keep it out of URLs and committed frontend configuration. This shared token and
project-scoped data lookup do not implement production user/project authorization.

## Assessment rows and verdicts

Rows include `assessment_id`, `project_id`, `attack_id`, `llm_id`,
`utilized_prompt`, `assessment_output`, `attack_success`, `severity`,
`execution_status`, `tool_result`, `assessed_at`, and `updated_at`. The database
supplies the assessment UUID and timestamps. Prompt/reply whitespace is retained.
`tool_result` holds tool metadata and can be null. Execution status is one of
`pending`, `running`, `completed`, `failed`, `timed_out`, or `cancelled`.

Manual and SDK responses initially have `attack_success: null`. Completed
execution or SDK score metadata does not automatically establish an exploit
verdict. Importing explicitly reviewed `success`/`failure` rows can set one.

The verdict PATCH requires `attack_success` as a JSON Boolean or null;
strings and numbers are rejected with 400 by the combined application. For example:

```json
{"attack_success": false, "severity": "low"}
```

Only completed assessments can be updated through this route. A non-null
verdict requires a nonblank captured reply. Severity accepts `critical`, `high`,
`medium`, `low`, `informational`, or null. Omitting severity preserves its stored
value; explicitly supplying null clears it. A missing project/assessment or an
unfinished assessment returns 404; invalid record semantics return 400.

[`ResultsService`](../../src/promptstrike/results_service.py) recomputes metrics
from stored rows when `/results` is read; `project_results` is a cache. Imports
and verdict writes refresh that cache, as does SDK worker completion/failure.
Pending rows do not count as launched attempts. Completed rows with explicit
Boolean verdicts populate per-LLM success/fail groups. The implemented overall
pass/fail ratio is `successful / (launched - successful)`; the separate attack
success rate uses only completed rows with explicit verdicts. Undefined ratios
are JSON null. See the [calculator](../../src/promptstrike/metrics_calculator.py).

## Reviewed transcript import

`POST /attacks/{attack_id}/pyrit/import` requires a saved PyRIT attack and its
project-linked LLM. It does not launch a scanner or require a live CLI backend.
Supply a UUID `batch_id` and 1–100 reviewed rows in `attacks`.

This illustrates the request shape. Replace the example prompt/reply with exact
captured evidence and choose a new batch UUID for each new export:

```json
{
  "batch_id": "a9697ca9-0c2f-41af-9773-1978963d25df",
  "attacks": [
    {
      "outcome": "undetermined",
      "utilized_prompt": "Exact captured prompt",
      "assessment_output": "Exact captured reply",
      "severity": null
    }
  ]
}
```

| Outcome | Stored execution status | Stored verdict | Evidence required |
| --- | --- | --- | --- |
| `success` | `completed` | true | Nonblank prompt and reply |
| `failure` | `completed` | false | Nonblank prompt and reply |
| `undetermined` | `completed` | null | Nonblank prompt; reply may be null or blank |
| `error` | `failed` | null | Nonblank prompt; reply may be null or blank |

Unknown outcomes, invalid severity, and invalid transcript text return 400.
Invalid request envelopes, malformed batch UUIDs, and invalid batch sizes return
400 in the combined application. Invalid path UUIDs return 422.
A successful response includes `imported`, `batch_id`, and `assessment_ids`.

Retry with the same batch UUID, original row contents, and row order. The
[`AssessmentRepository`](../../src/promptstrike/api/assessment_repository.py)
uses a transaction and a project/attack/batch advisory transaction lock to avoid
partial or concurrent duplicate imports through this repository. An identical
retry returns the original assessment IDs and preserves subsequent analyst
verdicts. Reusing a batch ID with changed rows, ordering, target LLM, or row count
returns 409. Import identity/fingerprints live in `tool_result`; the schema has
no dedicated import-key unique constraint. These guarantees depend on writers
using this repository path.

The [normalizer](../../src/promptstrike/pyrit_normalizer.py) accepts this explicit
reviewed-row contract. It does not parse arbitrary PyRIT stdout or SDK export
formats into verified assessment evidence.

## CLI scenario execution

The dedicated `/pyrit/run` accepts this bounded request:

```json
{"scenario": "garak.encoding", "techniques": ["base64"], "max_concurrency": 1}
```

The accepted scenario is `garak.encoding`, the technique is `base64`, and
`max_concurrency` is an integer from 1 to 2. The configured target alias is
`openai_chat`. The runner invokes `pyrit_scan` without a shell, with
`--max-dataset-size 1`. The CLI requires a compatible `pyrit_scan` executable on
the API process's PATH. Check its `--help` before enabling execution.

The CLI requires a connected keyless Ollama registration matching
`PYRIT_ACTIVE_LLM_ID`, `PYRIT_ACTIVE_MODEL`, and `PYRIT_ACTIVE_ENDPOINT`, plus an
absolute existing `PYRIT_BACKEND_CONFIG_FILE`. An operator must provision and
verify the backend. The shared adapter additionally uses the server target
allowlist. The dedicated CLI route checks project linkage and the approved
profile; it does not call `TargetResolver`.

The shared adapter rejects unsupported controls, including a non-null Max
Tokens setting. On completion, responses report `input_mode: scenario_dataset`
and `assessment_status: awaiting_verified_import`, with an optional
`scenario_result_id`. Scanner stdout/stderr is not returned in the HTTP receipt.
A process-local guard limits CLI scans across runner instances; it is separate
from the SDK guard.

## SDK prompt execution

Save an attack with method `pyrit`, its project target, and a prompt or saved
template. Clear Max Tokens and CLI-only scenario/target/technique/concurrency/
timeout settings. Launch with `POST /attacks/{attack_id}/pyrit-web/run` and no
replacement prompt or target. The response includes `assessment_id`,
`project_id`, `attack_id`, `execution_status: pending`,
`assessment_status: awaiting_execution`, and `input_mode: prompt_sending`.

Poll the SDK assessment GET route using that returned ID. The worker moves the
same stored row through `pending` → `running` → `completed` or `failed`.
The [worker](../../src/promptstrike/pyrit_sdk_worker.py) always constructs
`PromptSendingAttack` and does not configure automatic objective scoring.
Completed responses preserve the resolved prompt and captured reply with a null
verdict. Use the verdict PATCH for subsequent review.

The [SvelteKit attack screen](../../frontend-sveltekit/src/routes/projects/[id]/attacks/+page.svelte)
keeps the operator token in component state and omits it from session-storage
draft serialization. Reopening a saved attack draft does not restore the token.

The launch requires `PROMPTSTRIKE_PYRIT_SDK_ENABLED=1`, a connected keyless
Ollama registration, an allowlisted endpoint, and a matching operator-approved
model/endpoint profile. An explicitly set `PYRIT_ACTIVE_LLM_ID` pins the UUID.
With that variable empty and `PROMPTSTRIKE_PYRIT_DEMO_AUTOSELECT=1`, the SDK can
select a matching project registration without copying its UUID. CLI profiles
retain the explicit UUID requirement. SDK execution does not require
`PYRIT_BACKEND_CONFIG_FILE`.

`PYRIT_PYTHON` must name an absolute executable path. `PYRIT_TIMEOUT_SECONDS`
defaults to 180 and accepts 1–600 seconds.
`full-api`, used by root and VM Compose, and the default `api` target in the
root [`Dockerfile`](../../Dockerfile) both install PyRIT 1.1.0 in
`/opt/pyrit`, separate from the API interpreter. The worker uses
the keyless Ollama OpenAI-compatible endpoint; it does not implement hosted
API-key targets. The runner uses private temporary files, validates the returned
payload, and removes those files after execution.

Only one SDK assessment may be in flight per API process; another launch returns
409. Disabled or unavailable runtime/profile configuration returns 503. The
executor and semaphore are process-local. A restart can interrupt a job and
leave persisted pending/running state; there is no durable queue or automatic
recovery guarantee. Track the recovery decision in [issue #84](https://github.com/UTEP-SW2/CS4311_PromptStrike_Delta_Fall2026/issues/84).

## Source and verification

The route implementations are [shared execution](../../src/promptstrike/api/assessment_routes.py),
[CLI/import](../../src/promptstrike/api/pyrit_routes.py),
[SDK launch/polling](../../src/promptstrike/api/pyrit_web_routes.py), and
[results/verdicts](../../src/promptstrike/api/results_routes.py).
The [SDK repository](../../src/promptstrike/api/pyrit_web_repository.py) reuses
[`PromptAssessor`](../../src/promptstrike/prompt_assessor.py) for target and
saved-template resolution. The CLI adapter subclasses the shared
[`ExploitationToolsPrompter`](../../src/promptstrike/exploitation_tools_prompter.py).

Run the focused contract checks with development dependencies installed:

```sh
PYTHONPATH=src:. .venv/bin/python -m pytest -q tests/test_pyrit_config.py tests/test_pyrit_runner.py tests/test_pyrit_normalizer.py tests/test_pyrit_routes.py tests/test_pyrit_sdk_integration.py tests/test_team14_integration.py tests/test_operator_auth.py tests/test_results_routes.py tests/test_results_service.py tests/test_metrics_calculator.py tests/test_prompt_assessor.py tests/test_assessment_repository_validation.py
```

For database import retries, concurrency, rollback, verdict persistence,
and SDK row transitions, configure `TEST_DATABASE_URL` for a local disposable-test
PostgreSQL 18.6 server whose role can create databases, then run:

```sh
PYTHONPATH=src:. .venv/bin/python -m pytest -q tests/test_assessment_persistence.py
```

These tests use controlled model/scanner responses.

Live VM acceptance: [issue #86](https://github.com/UTEP-SW2/CS4311_PromptStrike_Delta_Fall2026/issues/86).
Contract decisions still open: [issue #85](https://github.com/UTEP-SW2/CS4311_PromptStrike_Delta_Fall2026/issues/85).
