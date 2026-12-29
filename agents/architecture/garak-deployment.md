# Garak deployment

Garak runs through the combined application entrypoint and saves terminal evidence
through the shared assessment repository. Root Compose bundles Ollama; VM
Compose connects to a native Ollama service.

| Profile | API | Ollama | Persistent Garak artifacts |
| --- | --- | --- | --- |
| Root Compose | Combined app, loopback port 8000 by default | Compose service `ollama:11434` | `garak_local_results` mounted at `/results` |
| VM Compose | Combined API, loopback port 18049 by default | Native `127.0.0.1:11434` | Installation-owned `garak_results` mounted at `/results` |

Both profiles use the root Dockerfile's `full-api` target, one Uvicorn worker, and
the existing shared PostgreSQL schema. Garak 0.17.0 runs in `/opt/garak`, separate from application
Python and PyRIT's `/opt/pyrit` environment. The application image also includes
the Promptfoo CLI and its Python API dependencies.

## Entrypoints and persisted state

Use `promptstrike.garak.garak_app:app` for the shared API plus asynchronous Garak
routes. `promptstrike.app:app` provides the shared routes without adding that
router. The `backend.phase2_app:app` compatibility alias remains available.
The isolated scanner entrypoint is `promptstrike.garak.garak_runtime scan --config`;
it checks prerequisites before invoking Garak's CLI. Recovery identifies its exact
scan-specific configuration path and retains recognition of older Garak commands.

The queue, active jobs and scan history belong to one in-memory manager. An API
restart clears them and does not resume interrupted inference. Saved shared
assessments and terminal artifacts remain persistent. Publication status and
explicit retry can use terminal artifacts after restart without rerunning Garak.

Keep PostgreSQL and the artifact volume together when backing up/restoring.
The artifact initializer preserves `.volume-initialized` and rejects populated
storage owned by another user. Never rerun fresh `schema.sql` over populated
storage; use the [canonical migrations](../../src/promptstrike/migrations/README.md).

## Operator recovery and boundaries

The [two-script recovery guide](../../VM/GARAK_RECOVERY.md) describes explicitly
invoked failed-save/restart testing and paired isolated restoration. These tests
pause or restart shared services and require an idle isolated installation.
Recovery runs only when explicitly invoked.
Recovery containers override inherited Compose labels with a separate namespace.
Older recovery resources must pass exact installation/run/role/name ownership
checks before exclusion from source discovery or recovery cleanup. Foreign or
ambiguous containers remain an error; original configuration and volumes stay
under the existing source checks.

Garak's single worker does not serialize PyRIT/Promptfoo
execution. Deployment owners must provision the models required by each tool;
Garak-only diagnostics do not establish full-stack acceptance of other tools.

Use the [VM setup](../../README.md#customer-kali-installation),
[runtime guide](../../VM/RUNTIME.md),
[Garak guide](../../src/promptstrike/garak/README.md),
[Garak API contract](../references/garak-api.md) and
[acceptance checklist](../../VM/GARAK_ACCEPTANCE.md) for operator procedures.
