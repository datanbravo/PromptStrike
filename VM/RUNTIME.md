# VM runtime reference

Follow the [customer Kali installation](../README.md#customer-kali-installation)
to prepare the VM and start the app. Use the
[authenticated API setup](../README.md#optional-authenticated-api-setup) for
standalone tools that need the local gateway.

## Container layout

`VM/compose.yml` uses VM-specific networking and persistent storage, separately
from the root local-demo deployment. Both build the `full-api` target in the
root [`Dockerfile`](../Dockerfile). That image pins Python 3.14.7,
as specified by SRS 3.2.5.4, with CPU-only PyTorch and Garak 0.17.0 installed
in `/opt/garak`. Application Python, Garak and PyRIT 1.1.0 use separate package
environments in the same image. The Garak venv is part of the image, not a volume;
the application invokes its interpreter directly without shell activation.

The image copies shared `src` and `backend`, installs their declared
requirements, and copies the SvelteKit static files from the shared Node 22 build
stage. Startup uses the canonical shared source and migration package.

| Component | Default address / storage |
| --- | --- |
| Application | `127.0.0.1:18049`, host network, one Uvicorn process |
| PostgreSQL 18.6 | `127.0.0.1:15439`, persistent `pgdata` volume |
| Native customer Ollama | `http://127.0.0.1:11434`, model `smollm2:135m` |
| Garak | `/opt/garak/bin/python` inside the application image |
| PyRIT SDK | `/opt/pyrit/bin/python` inside the application image |
| Scan results | Persistent `garak_results` volume mounted at `/results` |

## Preparation versus startup

`scripts/setup_promptstrike.py` uses the standard library and local Docker CLI.
Before preparation, it checks the Kali release against SRS 3.2.5.7 (2026.2).
A missing or different `/etc/os-release` `VERSION_ID` logs a `WARNING` and
preparation continues. The installer still requires a Kali amd64 guest.
It resolves the checkout from its own location and verifies the required source
files. Keep the checkout on the guest's local disk.

Python checks Docker Engine and CLI against SRS 3.2.5.3 (29.7.2) and requires Compose 2.20+.
Fresh Docker installations pin the official Debian trixie package versions;
an existing client or engine version mismatch logs a `WARNING` and continues.
Python checks or installs Docker/Compose, starts the Docker daemon and existing
Ollama service as needed, prepares a missing model, creates/reuses private
`VM/.env.vm`, and pulls/builds missing images. It validates the image with
short-lived `compose run --rm --no-deps` dependency checks. These import the shared
app, check the configured Garak interpreter and import its selected generator
through `/opt/garak/bin/python`.
It also imports the PyRIT SDK attack and target classes through the isolated
interpreter and verifies the pinned version. The setup summary records both
tool versions, the Python versions of the application, Garak and PyRIT environments,
the generator, and the inference thread budget. A different or missing Python
version logs a `WARNING` and continues; missing version metadata is recorded as
JSON `null`. All SRS version warnings appear in the console and setup log.
Tool execution, dependency imports and private-configuration checks still must pass.
No database/API service is launched by the installer.

The operator's `compose up -d` starts PostgreSQL, prepares result storage for the
image's `scanner` user, runs `python -m promptstrike.migrate`, then starts
`promptstrike.garak.garak_app:app` with one Uvicorn process. The API starts one
in-memory Garak scan thread when the first scan is submitted.
The initializer preserves matching result data and
refuses populated storage owned by another user. It never deletes volumes.

Repeated preparation retains passwords, project identity, ports and data, and
reuses matching source-labeled images. Private configuration and preparation
records under `VM/evidence/` are ignored and excluded from the Docker context.
The installer adds a private operator token to older VM configurations without
rotating database credentials. Register and test the local model, set its UUID
as `PYRIT_ACTIVE_LLM_ID`, and recreate the API before launching PyRIT.
App/database health and real scan results are separate from dependency preparation.
A successful installer run does not claim a running app or a completed scan.

## Profiles and acceptance

Both Compose deployments use `/opt/garak/bin/python` without global diagnostic
budgets. The default standard profile uses the pinned native Ollama connector,
one inference thread from the shared Ollama options helper, normal Garak
detector/default settings and no implicit total scan deadline. The worker bridges
the thread option into Garak 0.17.0's native request options. Effective inference
metadata records `num_thread: 1` with source `shared_default`.
Explicit scan deadlines and cancellation remain available; connector-level
timeouts still apply.

The diagnostic profile is selected per request, including automatically by the
verifier and failed-save recovery test. It retains one generation, 16 tokens,
a three-prompt soft cap, REST `/api/generate`, one inference thread and a
120-second total deadline. These are small diagnostic samples, not full assessments.
They do not impose a native Ollama memory quota or change its systemd service.

Effective per-run YAML is retained as `scan.config.yaml` in the persistent result
folder. Only server-owned profile names are accepted; the project-owned model
and approved endpoint determine the target. These YAML files are reviewed
repository equivalents, not a copy of the customer's unavailable original file.

The pinned runtime's probe metadata supplies the catalog. The scanner entrypoint
`promptstrike.garak.garak_runtime` checks selected probes/detectors, applies offline
dependency flags and permits Python network traffic only to the approved model
endpoint after initialization. Missing packages/assets require operator preparation;
catalog text compatibility does not imply that every probe is provisioned.

The queue/history remain in memory. Restart loses queued/running job state;
interrupted inference is not resumed. Terminal publication retry and shared
Results survive when both database and artifact storage are retained.

While asynchronous scans run, complete report records produce atomic normalized
snapshots in the results volume. The API exposes revision-aware evidence pages
and ownership-checked fixed-key downloads. HTML outcome is independent of
inference/publication. Terminal downloads can remain available after restart;
ordinary scan/results polling still requires the in-memory job.

Use the [Garak guide](../src/promptstrike/garak/README.md) and
[acceptance checklist](GARAK_ACCEPTANCE.md) for checks. Native Kali/resource
acceptance of the current image remains separate from development fixtures.
Both frontend entrypoints still supply explicit small settings until their team adopts
the [profile/default contract](../agents/references/garak-api.md).

Root-versus-VM release selection and shared cross-tool scheduling are still
separate decisions with Teams 13/14 and the customer. Deployment paths,
migrations, storage ownership and operator-run recovery remain unchanged.
