---
name: browser-testing
description: Verify PromptStrike frontend workflows using the shared Playwright tests or an interactive MCP browser. Use when changing SvelteKit screens or reproducing browser behavior.
---

# PromptStrike browser testing

Read [the browser testing guide](../../sops/browser-testing.html) for setup and
client connections. Use the Node version in `frontend-sveltekit/.nvmrc`; do not
change application runtime versions to suit an agent shell.

Run `npm --prefix frontend-sveltekit run test:browser` for repeatable checks.
These tests start their own Vite server on port 5174 and intercept API requests
with controlled fixtures. Passing them establishes frontend behavior; it does
not establish database persistence, live model connectivity, or scanner results.

For a real persistence check, build the frontend and run
`.venv/bin/python tests/run_playwright_crud.py` from the repository root. It uses
a disposable PostgreSQL 18.6 database and dedicated API through the existing API
test lifecycle; see the guide for prerequisites.

For interactive investigation, start the documented browser app and MCP server.
The checked-in Codex, Copilot CLI, and VS Code configurations connect to the same
local endpoint. OpenClaw uses the documented saved-server registration. If the
current shell has no MCP tools, run the same npm test commands instead.

When investigating integration behavior, use a dedicated local API and disposable
database, and set `PROMPTSTRIKE_API_ORIGIN` before starting Vite. Interactive pages
use that API; the automated suite's fixtures do not apply to MCP sessions. Record
whether the check used fixtures or a real backend.

Store screenshots and traces under `frontend-sveltekit/test-results/`, which is
ignored by Git. Report the workflow, checks, results, and unavailable prerequisites.
