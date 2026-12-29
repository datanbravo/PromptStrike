# PromptStrike

Version **v1.0.0**

PromptStrike is a 2026 University of Texas at El Paso senior capstone project
developed with the U.S. Army’s Transformation and Decision Analysis Center
(TDAC). It gives analysts a workspace to manage projects and LLM connections,
organize authorized assessments, and review and export results.

The repository includes the app, installation scripts, Docker and Compose
files, and project documentation.

## Customer Kali installation

Use the customer Kali Linux **amd64** VM with Git, Python **3.11 or newer**,
sudo access, and native Ollama installed. The SRS baseline is **Kali 2026.2**.
Initial setup needs internet access to clone the repository and fetch missing
packages, images, and model files. Run these commands as your normal Kali user.

1. Clone the `v1.0.0` release onto the VM’s local disk.

   ```bash
   git clone --branch v1.0.0 --depth 1 https://github.com/UTEP-SW2/CS4311_PromptStrike_Delta_Fall2026.git
   cd CS4311_PromptStrike_Delta_Fall2026
   ```

2. Prepare the VM with [`setup_promptstrike.py`](scripts/setup_promptstrike.py).

   ```bash
   python3 scripts/setup_promptstrike.py
   ```

3. Wait for **Installation prepared**, then start PromptStrike.

   ```bash
   sudo docker compose --env-file VM/.env.vm -f VM/compose.yml up -d
   ```

4. Open [http://127.0.0.1:18049/svelte](http://127.0.0.1:18049/svelte) in the Kali
   browser. To check that the API can reach PostgreSQL, open
   [http://127.0.0.1:18049/api/health](http://127.0.0.1:18049/api/health) and look
   for `"status": "ok"` and `"database": "connected"`.

Compose starts PostgreSQL, initializes result storage, applies database
migrations, and starts the app. If startup takes longer than expected, inspect
service status and logs from the same directory.

```bash
sudo docker compose --env-file VM/.env.vm -f VM/compose.yml ps -a
sudo docker compose --env-file VM/.env.vm -f VM/compose.yml logs --tail=100 api db
```

On a newly provisioned VM, register the native Ollama model in the project’s LLM
Connections screen. Use model `smollm2:135m` and URL `http://127.0.0.1:11434`.
Use **Test Connection** to verify the model registration. See the
[LLM connection guide](#llm-setup-and-configuration) for other providers and deployment layouts.

Stop the app with the command below. Use the same `up -d` command to start it
again. Keep the project directory, private environment file, and Compose
volumes together to reuse the installation.

```bash
sudo docker compose --env-file VM/.env.vm -f VM/compose.yml stop
```

### What the Python setup script does

Setup checks the Kali host and checkout, verifies Docker and Compose **2.20 or
later**, and starts Docker and the existing Ollama service as needed.

#### What setup downloads

- **Docker tooling.** If Docker or Compose needs installing, setup uses
  Docker’s official Debian trixie repository. A fresh installation pins
  Docker Engine and CLI to **29.7.2** and installs containerd, Buildx, and
  the Compose plugin.
- **PostgreSQL image.** Compose pulls `postgres:18.6-alpine` from Docker Hub
  if the image is missing locally.
- **Ollama model.** Ollama downloads `smollm2:135m` into its local model store
  on the VM if the model is missing.
- **Application build inputs.** Setup reuses the application image when it
  matches the checked-out source. Otherwise, Docker builds the
  [`full-api` target](Dockerfile) from the checkout. The build fetches the
  `python:3.14.7-slim` runtime and `node:22-alpine` frontend build images as
  needed. It also installs Python dependencies for the app, Garak, and PyRIT,
  CPU-only PyTorch packages, and npm dependencies for SvelteKit and Promptfoo.
  The Promptfoo runtime uses Node.js 24 from NodeSource.

#### Local configuration and checks

Setup creates private `VM/.env.vm` with the database credentials, operator
token, and Compose project settings. Reruns reuse those settings and the
existing project identity. Setup then checks the application and its isolated
Garak and PyRIT dependencies in short-lived containers.

**Installation prepared** means those checks passed and the installation is
ready for Compose startup. Setup records version warnings, failures, and the
preparation summary under `VM/evidence/`. Differences in the installed Kali,
Docker, or container Python version produce warnings. Invalid configuration
or failed dependency checks stop setup. Check the logs if setup stops.
Use the operator token from the private environment file when the app prompts
for it. Keep the environment file and setup records private.

See the [VM runtime reference](VM/RUNTIME.md) for networking, storage, and
installed-version diagnostics. Follow the [database migration guide](src/promptstrike/migrations/README.md)
before moving existing database data to a new deployment.

### Optional authenticated API setup

Use [`setup_promptstrike_api.sh`](scripts/setup_promptstrike_api.sh) when you
need bearer-key authentication for the standalone tools. It expects an existing
`llm-testing` directory and native Ollama on `127.0.0.1:11434`. See the
[standalone model instructions](#standalone-ollama-models) to
prepare models for these profiles. With sudo, the script
installs any missing Nginx, curl, and OpenSSL packages, then configures a local
Nginx gateway at `http://127.0.0.1:11435/v1` that forwards to Ollama.

```bash
bash scripts/setup_promptstrike_api.sh --project-root "$HOME/llm-testing"
source "$HOME/llm-testing/promptstrike_api_env.sh"
```

- `--project-root PATH` selects where the script writes its environment helper
  and authenticated tool profiles. The default is `$HOME/llm-testing`.
- The script generates or reuses the gateway key in `$HOME/.promptstrike/api.env`.
  `--rotate-key` replaces the key. Load the helper in any shell that needs the new
  key.
- It creates authenticated profiles under `promptfoo_eval_files/api/`,
  `garak_profiles/`, and `pyrit_profiles/` inside the selected directory. Source
  the helper in each terminal used for authenticated CLI testing.
- The script checks that the gateway returns **HTTP 401** without a key and
  **HTTP 200** with the valid key when Ollama is running. Keep the key file and
  generated environment files private.

## Project API runtime

For local development with Docker Desktop, use the root Compose file. For a
fresh checkout, copy `.env.example` to `.env` and set a private
`POSTGRES_PASSWORD` and `PROMPTSTRIKE_OPERATOR_TOKEN`. Then start the stack.

```bash
docker compose up --build -d --wait
```

Open [http://localhost:8000/svelte](http://localhost:8000/svelte) for the app or
[http://localhost:8000/docs](http://localhost:8000/docs) for the API reference.
Root Compose starts its own PostgreSQL and Ollama services. It pulls
`smollm2:135m` during first startup. Register the bundled model at
`http://ollama:11434` from the app.

Both deployment profiles use the root Dockerfile’s `full-api` target. The
application image includes Python **3.14.7**, the built SvelteKit **2.70.3**
frontend, Garak **0.17.0**, PyRIT **1.1.0**, and Promptfoo **0.122.1**. See the
[SRS version requirements](agents/required-versions.md) and
[development setup guide](agents/sops/initial-project-setup.html) for details.

## Documentation

- [Application architecture](agents/architecture/assessment-workflow.md) and
  [repository map](AGENTS.md#where-things-live)
- [LLM connections and model setup](#llm-setup-and-configuration) and
  [frontend development](frontend-sveltekit/README.md)
- [API reference](agents/references/assessment-api.md),
  [project XML](agents/references/project-xml.md), and
  [reporting](agents/references/reporting.md)
- [VM runtime](VM/RUNTIME.md), [Garak integration](src/promptstrike/garak/README.md),
  [acceptance](VM/GARAK_ACCEPTANCE.md), and [recovery](VM/GARAK_RECOVERY.md)
- [PostgreSQL upgrades and schema migrations](src/promptstrike/migrations/README.md)
  and [team deliverables](Documents/)

## LLM Setup and Configuration

### Main application

Start PromptStrike using the [installation instructions](#customer-kali-installation), then open `/`. Select or create a project and open its LLM connections. Clicking a model on the dashboard opens the complete list for that project.

- Add a connection with a display name, provider, exact model ID, and API base URL.
- Import UTF-8 CSV files with exactly `name,provider,model,connection_url` columns (100 rows / 1 MiB maximum).
- Use Test Connection without a key for a local Ollama server, or supply a temporary provider API key for hosted services. Keys are cleared after testing and are not persisted.
- Edit changes the existing record rather than creating a duplicate. A name-only edit retains status; changing provider, model, or URL resets status to unknown until tested again. Shared connections cannot be edited here.
- Delete removes the project's association, subject to existing assessment constraints.
- Green dashboard lights mean the last saved connection check succeeded. They are not continuous monitoring.

### Endpoint examples

| Provider | Base URL | Model |
| --- | --- | --- |
| ollama (root Compose with bundled Ollama) | http://ollama:11434 | smollm2:135m |
| ollama (host Python API with host Ollama) | http://localhost:11434 | smollm2:135m |
| ollama (custom Docker Desktop container with host Ollama) | http://host.docker.internal:11434 | smollm2:135m |
| openai | https://api.openai.com/v1 | Use an exact model available to your API account |
| groq | https://api.groq.com/openai/v1 | Use an exact model available to your Groq account |

The root Compose setup approves `http://ollama:11434` for assessments and pulls
`smollm2:135m` through its `model-init` service. Use that URL when registering the
bundled model or importing [`ollama-no-api-key.csv`](exampleCSVs/ollama-no-api-key.csv). Ollama's port is internal to
the Compose network; it is not published on the host.

For a host Python API, the defaults in `.env.example` use
`http://localhost:11434` for `OLLAMA_BASE_URL`,
`PROMPTSTRIKE_APPROVED_ENDPOINTS`, and `GARAK_APPROVED_ENDPOINTS`. Run Ollama on
the host and register that same URL. A custom Docker Desktop container can use
`http://host.docker.internal:11434` for host Ollama with that URL in its endpoint
allowlists. PyRIT SDK runs use the connected LLM selected in the project.
Root Compose defaults to the bundled Ollama endpoint. To approve additional
assessment targets, set `PROMPTSTRIKE_COMPOSE_APPROVED_ENDPOINTS` in `.env`
to a JSON list of exact base URLs, retaining `http://ollama:11434` if needed.
Recreate the app container after changing the setting. This changes the shared
target resolver allowlist, not Garak-specific approval or provider authentication.
Only approve endpoints you are authorized to assess.

Endpoint allowlists distinguish hostnames: `http://localhost:11434` and
`http://127.0.0.1:11434` are different entries. The host values above come from
`.env.example`; `OllamaClient` falls back to `http://127.0.0.1:11434` when
`OLLAMA_BASE_URL` is unset. Keep the registered URL and execution allowlists
consistent with the URL used by the API.

Registration and Test Connection do not check the assessment endpoint
allowlists. A successful connection check can still be followed by
`endpoint_not_approved` when running an assessment with an unapproved URL.

#### Customer-hosted and remote OpenAI-compatible models

The PyRIT GUI uses the selected project's registered `provider`, exact `model`,
and `connection_url` for each run; it does not select a built-in model name.
This supports Ollama, vLLM, LM Studio, and other services that expose an
OpenAI-compatible `/v1/chat/completions` endpoint. The URL may include a custom
path such as `https://gateway.example/openai/v1`.

Before registering a remote target, add its exact base URL to
`PROMPTSTRIKE_APPROVED_ENDPOINTS` in the VM environment. For example:

```bash
PROMPTSTRIKE_APPROVED_ENDPOINTS=["http://192.168.1.50:11434"]
```

The endpoint must be reachable from the API container, the remote service must
listen on an address reachable from the VM (not only its own loopback), and any
firewall must permit the connection. Then register the endpoint and exact model
in the project UI, use Test Connection, and select that connected model for the
PyRIT assessment. API keys are accepted temporarily by Test Connection and are
not persisted; the PyRIT GUI path currently targets keyless or gateway-authenticated
connections rather than storing provider secrets in project records.

The [sample CSVs](exampleCSVs/) contain configuration only, not API keys or model weights. For
host-run Ollama, install the specified model before testing. Localhost refers
to the API host or container. Re-importing the same CSV creates additional
records; duplicate rows within one file are rejected.

Connection checks verify model-list access and matching IDs. They do not execute inference or establish generation permissions or quota. Hosted connections use that provider's own key. API keys require HTTPS except on localhost. Redirects are disabled; 401 and 403 receive distinct error messages. Groq requests identify the application as PromptStrike.

### Standalone Ollama models

Run these commands on the machine that hosts native Ollama. If Ollama needs
installing on Linux, use the official installer.

```bash
curl -fsSL https://ollama.com/install.sh | sh
```

Pull the models used by the standalone API profiles as needed.

```bash
ollama pull smollm2:135m
ollama pull granite4:350m
```

For the `tinyllama-low` profile, save the following as `Modelfile.tinyllama-low`.

```text
FROM tinyllama

PARAMETER num_ctx 512
PARAMETER num_thread 2
PARAMETER temperature 0.2
PARAMETER top_k 20
PARAMETER top_p 0.8
```

Then run this command from the directory containing the Modelfile.

```bash
ollama create tinyllama-low -f Modelfile.tinyllama-low
```

### SvelteKit screen

The SvelteKit frontend is served at `/svelte`, and `/` redirects there. It supports project selection, LLM registration and CSV import, connection checks, and project model management.

Build the frontend using the existing commands in [frontend-sveltekit/README.md](frontend-sveltekit/README.md); Docker builds it automatically. Compiled output is not committed. For Compose, rebuild/restart the app after source changes:

```powershell
docker compose up -d --build --no-deps app
```

Each installation retains its own private `.env`, database, model configurations, and credentials.

### Shared Ollama inference settings

`promptstrike.llm.inference_options.ollama_inference_options()` returns a fresh
`{"num_thread": 1}` dictionary. This is a deployment performance default for local
Ollama inference. It does not set context length, response length, temperature,
assessment coverage or request concurrency. Keep target/model authorization and
tool-specific assessment settings in their existing adapters.

Garak's standard profile adopts this helper and records `num_thread: 1` with
`setting_sources.num_thread: shared_default`. Its worker extends the native
Garak 0.17.0 option map to forward the setting to `/api/chat` or `/api/generate`.
The diagnostic profile retains its existing one-thread REST setting. Direct
Ollama CLI calls and other tools are unaffected by the helper's existence.

#### Adoption by Promptfoo and PyRIT

Adoption is optional for each team's adapter; this change wires only Garak.
For native Ollama requests, merge the shared options into the request's existing
`options` object, giving the fixed thread setting precedence:

```python
from promptstrike.llm.inference_options import ollama_inference_options

options = existing_options | ollama_inference_options()
```

The existing Promptfoo Python service constructs native Ollama requests. Its team
can apply this merge to each local target, generator and grader request that
should share the thread policy. A separate Promptfoo CLI/provider integration
must verify its own option forwarding. Do not apply Ollama options to hosted
providers.

The current PyRIT SDK worker uses `OpenAIChatTarget` through Ollama's
`/v1/chat/completions` compatibility endpoint. Do not assume an `options` field or
`extra_body` forwards `num_thread` through that endpoint. The PyRIT team should
either verify a native Ollama target or provision a separate Ollama model with
the setting stored in its Modelfile:

```text
FROM smollm2:135m
PARAMETER num_thread 1
```

Create that model under a distinct name and update the registered target and
approved PyRIT model configuration together. This is a separate opt-in deployment
change; the Garak hotfix does not create models or change PyRIT registrations.
See the [Ollama Modelfile reference](https://docs.ollama.com/modelfile) and
[OpenAI compatibility reference](https://docs.ollama.com/api/openai-compatibility).

For each adopting tool, test the actual outbound request (or stored model
parameters), preserve the assessment's original budgets, then measure a real
VM assessment. An import or successful connection check does not verify that
the inference setting reached Ollama.
