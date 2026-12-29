# PromptStrike SvelteKit frontend

This folder contains the PromptStrike frontend. The combined FastAPI app serves the built UI at `/svelte`; `/` redirects there.

The frontend pins SvelteKit to **2.70.3**, as required by
[SRS 3.2.5.5](../agents/references/PromptStrike_SRS_v1.0_reference.html#design-constraints).
The static adapter uses the compatible 3.x release. Keep the exact SvelteKit pin
when updating dependencies; the Node requirement below also supports Vite 8 and
the Svelte Vite plugin.

## Requirements

- Node.js 22.17 or newer (run `nvm use` in this folder if using nvm)
- npm
- The PromptStrike API on `http://127.0.0.1:8000` for API-backed development

## Run

From this directory:

```sh
npm ci
npm run dev
```

The local `.npmrc` keeps npm's peer resolution consistent with the checked-in
lockfile.

Vite starts on `http://127.0.0.1:5173/svelte`. Requests to `/api`, `/docs`, and `/openapi.json` are proxied to the FastAPI app. Set `PROMPTSTRIKE_API_ORIGIN` to use another backend URL.

## Build

```sh
npm run build
npm run preview
```

The static SPA output is written to `build/`. Docker builds it in a Node 22 stage and copies it into the existing Python app image; FastAPI serves it at `/svelte`. The VM only needs Docker at runtime, not a separate Node process.

## Verify

From this directory, run `npm run build` and `node --test tests/*.test.mjs`.
From the repository root, run `.venv/bin/python -m pytest -q` for API and
persistence checks. Database tests need a local PostgreSQL 18.6 role with
permission to create disposable databases, configured with `TEST_DATABASE_URL`
or `DATABASE_URL`. They use controlled model responses.

After building the frontend, start a dedicated local API and run this from the
repository root with Chrome installed and Node 22.17+:

```sh
node tests/browser_smoke.mjs
```

Set `BROWSER_PATH` or `FRONTEND_URL` to use another Chrome installation or local
server. This read-only smoke check covers the root redirect, Svelte assets,
direct navigation and reload, theme controls, and mobile layout. Check affected
project and assessment workflows in the browser when changing those screens.

## Shared Playwright environment

Use the [browser testing guide](../agents/sops/browser-testing.html) for the
repository-provided environment, desktop/mobile tests, and interactive Codex,
Copilot, OpenClaw, or other MCP client access. Use Node from `.nvmrc`; the tooling
does not change the frontend runtime requirement.

```sh
npm run test:browser
```

The automated suite starts its own Vite server and uses controlled API fixtures;
it does not require a database or model service. Interactive MCP sessions use a
real API when configured. Both modes are described in the guide.

The developer-only `tests/garak-live.mjs` check uses an isolated Docker deployment
running `tests/garak/frontend_server.py` from the repository's test tree. That
fixture requires `GARAK_FRONTEND_TEST=1`, an empty disposable PostgreSQL database,
the current built UI and existing Garak image. It uses controlled Ollama replies
with the real scanner and shared repository. Set `GARAK_FRONTEND_TEST_ORIGIN` to
that deployment's loopback URL and run `node tests/garak-live.mjs` here. It creates
test data and an analyst verdict; never point it at customer or shared data.

For a real database-backed browser CRUD check, build the frontend, then run
`.venv/bin/python tests/run_playwright_crud.py` from the repository root. The
runner creates and drops a disposable PostgreSQL 18.6 database and starts its
own API. See the guide for database permissions and Windows commands.
