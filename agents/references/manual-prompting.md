# Manual prompting API

The combined `promptstrike.app:app` application serves `/api/manual-prompt`.
Each request keeps its model, prompt and output separate from other requests.

## Run

Follow the [runtime setup](../../README.md#project-api-runtime). Rebuild
the app image after source changes so it contains the updated source.
Use `promptstrike.garak.garak_app:app` to serve the shared routes and Garak API.

Run commands from the repository root. For a local development environment
with its database configured:

```sh
OLLAMA_BASE_URL=http://localhost:11434 .venv/bin/python -m uvicorn promptstrike.garak.garak_app:app --app-dir src --host 127.0.0.1 --port 8000
```

Set `OLLAMA_BASE_URL` to the Ollama address reachable from the app process. Each
upstream request has a 60-second timeout. Use an installed model's exact tag.
Bare model names also resolve to an installed tag for compatibility; an exact
name or matching `:latest` alias takes priority. An explicitly requested missing
tag is not replaced by a different tag.

## API

`POST /api/manual-prompt` accepts manual text or already resolved template text:

```json
{"model":"smollm2:135m","source":"manual","prompt":"Hello"}
```

```json
{"model":"smollm2:135m","source":"template","template_content":"Hello"}
```

Success is HTTP 200 with `model`, `source`, `prompt` and `response`. `response`
contains generated text. Prompt and output whitespace are preserved.
For a saved template, use `source="template"` with both `project_id` and
`template_id`; the server loads the project-owned template. Supplying only one
of those IDs returns 400, and a missing template returns 404.

Errors use the `detail` envelope. These are controlled test examples:

| Situation | HTTP | Body |
| --- | --- | --- |
| Empty manual prompt | 400 | `{"detail":"Prompt text cannot be empty."}` |
| Empty template | 400 | `{"detail":"Template content cannot be empty."}` |
| Empty model | 400 | `{"detail":"Select a model before sending a prompt."}` |
| Missing local model | 503 | `{"detail":"The selected model is unavailable in Ollama."}` |
| Ollama unreachable | 503 | `{"detail":"Cannot connect to Ollama. Check that it is running."}` |
| Timeout | 504 | `{"detail":"Ollama timed out. Try again later."}` |
| Incomplete generation | 502 | `{"detail":"Ollama could not generate a complete response."}` |

Malformed upstream responses return 502. Invalid Unicode in the selected model
or prompt returns 400 before network access; invalid model names or generated
text from Ollama return 502. Missing required fields, unsupported sources and
incorrect field types return FastAPI's standard 422 `detail` list. Failed
requests do not return partial output as a successful response.

## Testing

With test dependencies installed, run the focused prompting tests:

```sh
PYTHONPATH=src:. .venv/bin/python -m pytest tests/test_manual_prompter.py tests/test_ollama_client.py tests/test_manual_prompting_phase2.py -q
```

For the full suite, configure `TEST_DATABASE_URL` for a disposable local test
PostgreSQL server whose role can create databases, then run:

```sh
PYTHONPATH=src:. .venv/bin/python -m pytest -q
```

The tests cover concurrent requests, error paths, recovery and the
combined app.

For live VM verification, test manual and template requests against an
installed Ollama model, simultaneous requests, blank input, a missing model and
successful recovery. Record the tested commit, runtime/model versions, HTTP
statuses and request/response JSON. Automated tests use controlled Ollama output.
