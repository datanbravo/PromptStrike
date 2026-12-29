---
name: attack-workspace-testing
description: Test Team 10's Assessment Workspace (custom, PyRIT, Garak and Promptfoo runs, Garak evidence, execution status vs analyst verdict, drafts) and the frontend STIG browser checks for V-222554, V-222601 and V-222602 with Playwright. Use when another team needs to check the attack workflow, after changing the workspace or a credential field, or when STIG browser evidence is needed.
---

# Attack workspace testing

Checks for the project Assessment Workspace (`/svelte/projects/<id>/attacks`) and
the frontend STIG controls owned by Team 10. Read the shared
[browser testing skill](../browser-testing/SKILL.md) first for setup and agent
connections; this file only covers what to run and what to look for here.

## When to use this

- You changed `frontend-sveltekit/src/routes/projects/[id]/attacks/+page.svelte`,
  `src/lib/api/{attacks,runStatus,toolRuns,garak}.js` or any credential input.
- Another team wants to confirm the attack workflow still works with their change.
- Someone asks for browser evidence for V-222554, V-222601 or V-222602.
- Not for Results, Report or project CRUD screens; those have their own specs.

## Inputs

A checkout of the branch under test with `npm ci` done in `frontend-sveltekit/`
(Node from `frontend-sveltekit/.nvmrc`). Nothing else for the automated checks:
they use a fixture API and never reach a real backend, model or credential.

## Steps

1. From `frontend-sveltekit/`, run the specs that cover this area:

   ```sh
   npx playwright test tests/browser/run-status.spec.js tests/browser/attack-integration.spec.js \
     tests/browser/garak-workflow.spec.js tests/browser/garak-findings.spec.js tests/browser/stig-frontend.spec.js
   ```

   Every test runs on the `desktop` and `mobile` projects. Add `--project=desktop`
   for a quicker pass while iterating, then run both before reporting.
2. Run the rest of the frontend checks before calling a change done:
   `node --test tests/*.test.mjs`, `npm run build` and `npm run test:browser`.
3. Read failures by spec:
   - `run-status.spec.js`: each run shows one execution phase (Queued, Running,
     Finished, Partial, Failed, Timed out, Cancelled, Status unavailable) plus
     "Saved to Results" and "Analyst verdict" as separate fields. A finished run
     must never show a verdict; the verdict comes only from `attack_success`.
     Drafts survive reload; the PyRIT operator token never does.
   - `attack-integration.spec.js`: Garak save status and retry, Promptfoo and
     PyRIT request shapes.
   - `garak-workflow.spec.js` and `garak-findings.spec.js`: Garak settings,
     probe checklist, live evidence snapshots, cancellation and retries, and
     saved Results where detector findings stay separate from analyst verdicts.
   - `stig-frontend.spec.js`: tests are tagged `[V-ID][PS-ID]` in the title.
     V-222602 stores inert markup (`data-stig-canary`) in project, model,
     template, attack and result fields and checks it stays text on every view;
     V-222554 checks every credential field is a masked, non-autocompleting input
     that can't be copied; V-222601 checks dummy `DUMMY-STIG-*` values go only into
     their intended request and are not left in markup, storage, cookies or the URL.
4. If you add or remove a credential (`type="password"`) field, update the
   masking test and the inventory list in `stig-frontend.spec.js`. The source
   scan test fails until you do, on purpose.
5. To drive the workspace yourself, start `npm run browser:app` and
   `npm run browser:mcp` as the browser testing skill describes, then open
   `http://127.0.0.1:5174/svelte/projects/<id>/attacks`. Without a running API there
   is no data; for a real check set `PROMPTSTRIKE_API_ORIGIN` to a dedicated local
   API with a disposable database and an Ollama model registered on the project.
   Then check: Test Connection, a custom attack (Finished, Saved to Results: Yes,
   Analyst verdict: Not reviewed), a failure with the model stopped (Failed, with
   the saved attack ID), and a Garak scan (Queued, then Finished; findings are
   not verdicts).
6. For STIG evidence, run the STIG spec with machine-readable reporters and keep
   the output outside the repository:

   ```sh
   PLAYWRIGHT_JSON_OUTPUT_NAME=<evidence-dir>/stig-frontend-results.json \
   PLAYWRIGHT_JUNIT_OUTPUT_NAME=<evidence-dir>/stig-frontend-results.junit.xml \
   npx playwright test tests/browser/stig-frontend.spec.js --reporter=json,junit
   ```

   Record the commit, the SHA-256 of each file, Node, Playwright and Chromium
   versions, and the run time. The JSON reporter output contains local absolute
   paths; share a sanitized copy with its own hash if needed.

## Output

A short report naming the commit, the commands run, pass/fail counts per spec
and project, and whether the check used fixtures or a real backend. Screenshots
and traces go under `frontend-sveltekit/test-results/`, which Git ignores.

## Rules

- A passing STIG test is frontend evidence for that procedure, not a STIG
  decision. Final status stays with the STIG reviewer.
- Use only generated dummy values in credential fields, never real keys or tokens.
- Don't commit reporter output, screenshots or evidence files (AGENTS.md rule 7).
- Don't loosen a status, verdict or masking assertion to make a change pass; fix
  the UI or explain the behavior change in the PR.

## Reference

- [Browser testing skill](../browser-testing/SKILL.md) and
  [SOP](../../sops/browser-testing.html) for setup and MCP clients
- [Assessment workflow](../../architecture/assessment-workflow.md) and
  [assessment API](../../references/assessment-api.md) for the routes the
  workspace calls
