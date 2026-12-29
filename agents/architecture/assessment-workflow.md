# Assessment workflow architecture

This guide describes the implemented project, attack, template, scanner, and
results boundaries. For request schemas and error behavior, use the
[assessment and PyRIT API guide](../references/assessment-api.md) and the running
application's OpenAPI documentation. For setup, see the
[repository README](../../README.md#project-api-runtime) and the
[customer Kali installation](../../README.md#customer-kali-installation).

## Application composition

[`promptstrike.app:app`](../../src/promptstrike/app.py) registers project, LLM,
attack, template, manual-prompt, shared assessment, results, and PyRIT routers.
It serves the built SvelteKit UI at `/svelte/`; `/` redirects there.
The [Garak entry point](../../src/promptstrike/garak/garak_app.py) imports this
same app and adds the Garak router. The root
[`docker-compose.yml`](../../docker-compose.yml) and
[`VM/compose.yml`](../../VM/compose.yml) use that entry point with the
`full-api` target in the root [`Dockerfile`](../../Dockerfile), which includes separate
Garak (`/opt/garak`) and PyRIT (`/opt/pyrit`) interpreters alongside application
Python. The default `api` target provides the shared API with PyRIT.

## Shared saved-attack flow

```mermaid
flowchart TD
    A[Saved project, LLM, attack and configuration] --> B[Shared run route]
    B --> C[PromptAssessor]
    C --> D[TargetResolver: project linkage and endpoint allowlist]
    D --> E[Selected tool adapter]
    E --> F{Execution result}
    F -->|Captured manual evidence| G[AssessmentRepository]
    F --> H[Completed scanner batch: await reviewed import]
    G --> I[ResultsService and metrics]
    J[Reviewed PyRIT transcript import] --> G
    K[Analyst verdict update] --> G
```

1. A project links registered LLMs. A saved attack identifies its project target,
   method, prompt/template selection, and execution settings.
2. `POST /api/projects/{project_id}/attacks/{attack_id}/run` loads that saved
   attack. Its body cannot override the target, endpoint, model, prompt, or settings.
3. [`PromptAssessor`](../../src/promptstrike/prompt_assessor.py) resolves the
   project-owned target, selects the `custom`, `garak`, or `pyrit` adapter, and
   supplies the saved execution parameters. It resolves template content for
   `custom` execution; scanner adapters run their configured datasets/probes.
4. Manual evidence is inserted into the assessment repository with an initially
   null verdict. Failed manual attempts can also be recorded. If persistence
   fails, the response reports that failure; replaying inference is not a save retry.
5. Scanner publication saves individual evidence rows. The asynchronous Garak
   publisher can initialize each verified response's verdict and severity from
   its detector evidence. Details retains that initial judgment separately from
   the editable saved fields.
6. Results read stored assessment rows and calculate current metrics. Analyst
   verdict changes update those rows and refresh the metrics cache.

## Component responsibilities

| Area | Implemented responsibility | Source |
| --- | --- | --- |
| Attack and configuration | Saved method, target, template selection, and execution settings; tool-specific options round-trip in `execution_parameters` JSONB alongside the separate token-limit field | [AttackConfiguration](../../src/promptstrike/api/attack_configuration.py), [AttackRepository](../../src/promptstrike/api/attack_repository.py) |
| Shared adapter base | Copied named options, supported-setting validation, connection state, authentication hooks, and structured `ToolExecutionResult`/failure handling | [ExploitationToolsPrompter](../../src/promptstrike/exploitation_tools_prompter.py) |
| Manual adapter | Selected Ollama endpoint/model, optional token limit, prompt/reply capture, and transient server-supplied bearer support | [ManualToolPrompter](../../src/promptstrike/manual_tool_prompter.py) |
| Garak adapter | Inherits the shared base; validates supported probes/options and delegates synchronous execution to the service | [GarakInterfacer](../../src/promptstrike/garak_interfacer.py), [GarakService](../../src/promptstrike/garak/garak_service.py) |
| PyRIT CLI adapter | Inherits the shared base; checks the approved backend profile and invokes the bounded scenario runner | [PyritPrompter](../../src/promptstrike/pyrit_prompter.py), [PyritRunner](../../src/promptstrike/pyrit_runner.py) |
| Coordinator and target resolution | Saved-attack lookup, project/LLM membership, endpoint approval, adapter selection, and manual evidence handoff | [PromptAssessor](../../src/promptstrike/prompt_assessor.py), [TargetResolver](../../src/promptstrike/target_resolver.py) |
| Templates | Project-scoped lookup, ordered `{{entrypoint}}` substitution, and separate name/content/payload/note storage | [PromptTemplate](../../src/promptstrike/prompt_template.py), [PromptTemplateRepository](../../src/promptstrike/api/template_repository.py) |
| Assessment persistence | Identity and record validation, exact transcript storage, retry-safe reviewed imports, and completed-assessment verdict updates | [AssessmentRepository](../../src/promptstrike/api/assessment_repository.py) |
| Results and metrics | Fresh aggregation from stored rows and updates to the optional `project_results` cache | [ResultsService](../../src/promptstrike/results_service.py), [metrics calculator](../../src/promptstrike/metrics_calculator.py) |

The [C4/C5 contract comparison](../team-contracts/c4-c5.md) maps
Contracts 45/46 to the current adapters. Read the Team 10 design under
[`Documents/Subsystem3_Team10/`](../../Documents/Subsystem3_Team10/) and the
[Team 14 design reference](../references/Team14_SDD_reference.html) for design
context. Contract decisions still open: [issue #85](https://github.com/UTEP-SW2/CS4311_PromptStrike_Delta_Fall2026/issues/85).

## Dedicated scanner paths

The shared coordinator is one execution path. The frontend also has dedicated
scanner APIs with different lifecycle and persistence boundaries:

- **PyRIT SDK:** the SDK repository reuses the coordinator's target and saved-template
  resolution, creates a pending assessment, and updates that row after prompt-level
  execution. Its worker uses a separate interpreter. Launch and polling require
  the operator token. The CLI scenario route remains separate. See the
  [API guide](../references/assessment-api.md#sdk-prompt-execution).
- **Queued Garak:** `POST /api/projects/{project_id}/garak/scans` uses
  [`GarakBridge`](../../src/promptstrike/garak/garak_bridge.py) to resolve a saved
  Garak attack and its project target, then enqueues work in
  [`GarakJobs`](../../src/promptstrike/garak/garak_jobs.py). The worker rechecks
  the target before running the service. Polling, cancellation, and normalized
  scan results use the Garak route group. This queue is separate from the
  synchronous `GarakInterfacer` path. See the
  [Garak guide](../../src/promptstrike/garak/README.md).

Garak scan artifacts and detector evaluations remain separate from the shared
assessment rows used by Results. Reviewed PyRIT transcript imports use an
explicit row contract rather than guessing a parser for arbitrary scanner output.

## Target and credential boundary

The shared coordinator and SDK use a server-resolved target; callers must not
treat a constructed `AuthorizedTarget` value as proof of authorization.
`TargetResolver` checks project linkage and `PROMPTSTRIKE_APPROVED_ENDPOINTS`
(falling back to `GARAK_APPROVED_ENDPOINTS` when the former is unset).
Root and `/v1` URLs are distinct allowlist entries. Manual and Garak adapters
require an Ollama root endpoint; the SDK can expand an approved root or `/v1`
endpoint into the OpenAI-compatible chat path.

The dedicated CLI route instead checks project linkage and an operator-approved
backend profile; Garak's dedicated bridge uses `GARAK_APPROVED_ENDPOINTS`.
These route-specific checks should not be confused with user/project authentication.
Operator-token gates cover the PyRIT routes and verdict writes; results reads
and the Garak router do not have that gate. Keep shared deployment access within
the current prototype's supported boundary until application authorization is supplied.

Manual adapter bearer credentials are transient inputs to Python callers. The
shared HTTP run body does not accept a credential override, and those credentials
are not saved in its result metadata. Garak and PyRIT adapters reject unsupported
API-key authentication. These hooks do not implement a general credential store.

## Storage and process lifetime

Project identifiers are bigint values serialized as decimal strings in project
API responses; attack, LLM, template, and assessment identifiers remain UUIDs.
Current schema and upgrade instructions live in
[`schema.sql`](../../schema.sql) and the
[migration guide](../../src/promptstrike/migrations/README.md). Existing databases
use the migration runner; fresh databases initialize the current schema.

Each shared template stores its note and category in separate nullable text
columns, `prompt_templates.template_note` and `prompt_templates.template_category`.
Migration 004 splits recognized legacy metadata objects and preserves literal
note text. The holder can clear a note independently of the category. Rendering
substitutes payloads in order and preserves whitespace, including line breaks
inside an individual payload. 

The shared execution guards, CLI scan guard, SDK executor, and Garak queue are
process-local and separate. They do not provide one global scan limit across
multiple API processes. SDK restart recovery is unresolved in
[issue #84](https://github.com/UTEP-SW2/CS4311_PromptStrike_Delta_Fall2026/issues/84).
Garak job history resets when the API restarts; saved report files can remain in
the configured results volume. A browser timeout should not be treated as proof
that work stopped or as a reason to repeat a scan automatically.

For repeatable verification, use the focused checks in the API/Garak guides and
the database tests in `tests/test_integration_fallback.py`,
`tests/test_template_repository.py`, and `tests/test_assessment_persistence.py`.
Live VM acceptance: [issue #86](https://github.com/UTEP-SW2/CS4311_PromptStrike_Delta_Fall2026/issues/86).
