# Working on PromptStrike with an AI assistant

This file is the shared rulebook for every AI coding tool used on this repo. It
follows the [agents.md](https://agents.md) convention, which most assistants read
on their own. Read it before making changes.

If your tool expects its rules in a different file, point that file here rather
than copying the rules into it — one rulebook, so nothing drifts.
`.github/copilot-instructions.md` is an example.

## Start every task

Read this file from the checkout being changed, check the working tree and
branch, then inspect the relevant source, tests, and current setup guide before
planning edits. Reuse existing implementations and documentation. Do not infer
current behavior from a previous chat, handoff, or generated status report.
For a shared ChatGPT Project, put a pointer to this file in Project instructions
and ensure the chat can access the repository. If repository access is missing,
state that limitation before proposing changes based on unverified assumptions.

## Hard rules

1. **Never push to `main`.** Every change goes through a pull request.
2. **Prefer one commit per PR branch.** Amend that commit for follow-up edits
   while the PR is open. Merge with **"Squash and merge"**, so `main` also gets
   one commit per PR.
3. **Never commit secrets.** No `.env` files, API keys, tokens, or credentials.
4. **Stay in your subsystem.** Don't edit another team's folder under `Documents/`
   unless the task says to.
5. **Ask before adding a dependency.** This includes Python requirements and npm
   packages. Explain any approved dependency additions in the PR description.
6. **Retain SRS-defined versions.** The SRS is the source of truth for versions
   it specifies. Read [the required-version policy](agents/required-versions.md)
   before changing dependencies, runtime images, or deployment configuration.
7. **Keep temporary agent work out of Git.** Do not commit unsolicited session
   handoffs, progress reports, implementation diaries, test-run summaries,
   copied patches, generated evidence, or source-bundle manifests. Use the
   ignored `.localagent/` directory or a temporary directory for scratch work.

## Where documentation belongs

- **GitHub issues:** actionable bugs, proposed features, unresolved design
  questions, acceptance work, and follow-up tasks. Verify they still apply to
  current code and search existing issues/PRs before proposing or filing them.
  Include the affected behavior, evidence, and acceptance criteria; do not paste
  an entire agent session or turn obsolete TODOs into new work.
- **PR descriptions and attachments:** change summaries, review handoffs,
  tested revisions, test results, screenshots, and logs for that change.
- **Tracked documentation:** maintained setup instructions, API/format contracts,
  approved design decisions, and explicitly requested deliverables. Update the
  existing authoritative guide instead of creating a parallel integration report.

Session reports are historical context, not project instructions. They do not
override the SRS, this file, or current source. Before committing, review staged
filenames for temporary artifacts and check links after removing documentation.
Do not broadly ignore Markdown, `docs/`, or course deliverables. Ignore rules
are a guardrail: they do not remove tracked files or prevent force-adds.

## Coding conventions

Keep comments simple and sparse. Explain the non-obvious reason for a choice;
skip comments that only restate what the code already shows.

Comments must make sense to someone reading the file without knowing the
conversation that produced it. Do not narrate user requests, chat clarifications,
or revisions in source comments. Put that context in commit messages or PR
descriptions.

## Where things live

| Path | What it is |
| --- | --- |
| `agents/` | AI tooling, procedures, and reference documents. No application code. |
| `agents/skills/` | Task instructions for assistants, one folder per skill |
| `agents/sops/` | Human-readable procedures (HTML, open in a browser) |
| `agents/architecture/` | Maintained implementation architecture and component boundaries |
| `agents/team-contracts/` | Cross-team contract comparisons and unresolved interface decisions |
| `agents/references/` | Maintained API guides, SRS/SDD and README HTML snapshots, and slide style guide |
| `agents/templates/` | Starting points for new skills |
| `Documents/` | Course deliverables, one folder per subsystem team |
| `src/promptstrike/app.py` | Shared FastAPI application and frontend serving; Garak routes are added by `garak_app.py` |
| `src/promptstrike/api/` | Project, LLM, attack, template, assessment, results, report, and PyRIT routes, schemas, and persistence |
| `src/promptstrike/` | Python application package, including LLM prompting code |
| `src/promptstrike/garak/` | Garak application entry point, scanner API, queue, service, and format guidance |
| `src/promptstrike/promptfoo/` | Promptfoo CLI integration, configuration, plugin catalog, and assessment profiles |
| `src/promptstrike/migrations/` | Numbered SQL migrations and migration instructions |
| `frontend-sveltekit/` | SvelteKit frontend workspace and static build |
| `tests/` | Python API, migration, unit, and browser checks, including Garak checks under `tests/garak/` |
| `frontend-sveltekit/tests/` | Frontend contract, unit, and Playwright browser checks |
| `schema.sql` | Database schema for fresh installations |
| `Dockerfile` | Image targets `api` (default shared API), `full-api` (root and VM Compose), and `garak-worker` (standalone worker) |
| `docker-compose.yml` | Local app, PostgreSQL, bundled Ollama, and model-init services |
| `VM/` | Customer Kali deployment configuration and runtime guides |
| `scripts/` | Setup helpers and live Garak verification tools |
| `backend/` | Compatibility entry point (`backend.phase2_app`) |
| `.env.example` | Private-environment template; set database credentials and the required Compose operator token |
| `README.md` | Project overview, install, usage, and LLM connection guide |

Keep AI tooling in `agents/` and application code out of it. Nothing in
`agents/` is imported or executed by the project.

## Run locally

Follow [README.md](README.md) for runtime versions, dependencies, and private
environment setup, or use the [initial setup guide](agents/sops/initial-project-setup.html)
for a fresh installation. From the repository root, start the API and frontend with:

```sh
.venv/bin/python -m uvicorn promptstrike.garak.garak_app:app --app-dir src --host 127.0.0.1 --port 8000
```

This entry point includes the shared routes and Garak API. See
[Project API runtime](README.md#project-api-runtime) for local scanner worker
requirements and the runtimes bundled in root Compose.

The built SvelteKit UI is served at `/svelte`; `/` redirects there. Build it before
starting a local Python server; see [frontend-sveltekit/README.md](frontend-sveltekit/README.md) for development
setup and the build.

Use the live source files for current setup and code paths. HTML documents under
`agents/references/` are reference snapshots. Markdown API guides there are
maintained documentation, as are the guides under `agents/architecture/` and
`agents/team-contracts/`.

## Testing

Test the observable behavior affected by a change. For bug fixes, add a regression
test when practical. Cover relevant invalid inputs and failure paths; avoid
tests that merely repeat the implementation or assert incidental wording.

Start with the relevant tests, then run the full Python suite for shared API or
persistence changes. With development dependencies installed and PostgreSQL
configured, run this from the repository root:

```sh
.venv/bin/python -m pytest -q
```

Database tests create and drop disposable databases. The configured test role
needs permission to create databases. Use a local development or test PostgreSQL
server, configured through `TEST_DATABASE_URL` or `DATABASE_URL`. The Python
suite uses fake Ollama responses and does not require downloaded models.

For SvelteKit changes, run `npm run build` and `node --test tests/*.test.mjs`
from `frontend-sveltekit/`, then check the affected workflow in the browser.
For the shared Playwright environment and agent connections, follow the
[browser testing guide](agents/sops/browser-testing.html).
The browser smoke command is `node tests/browser_smoke.mjs` from the root;
it requires Chrome, Node 22.17+, a built UI, and a running API. It checks the
SvelteKit entry point, navigation, themes, and mobile layout without writing
records. Use a dedicated local instance for manual checks that create or delete
records. See [frontend-sveltekit/README.md](frontend-sveltekit/README.md#verify)
for prerequisites and coverage.

For documentation-only changes, check links and any embedded script syntax.
Report which checks passed, failed, or were not run; distinguish unavailable
prerequisites from code failures. For manual checks against existing data, follow
the [migration guide](src/promptstrike/migrations/README.md) when a schema upgrade
is required.

## Skills

A skill is a Markdown file of instructions for a repeatable team task. Before
doing one of these tasks, read the matching skill first:

| Task | Read |
| --- | --- |
| Verify frontend behavior | [`agents/skills/browser-testing/SKILL.md`](agents/skills/browser-testing/SKILL.md) |
| Test the Assessment Workspace or frontend STIG checks | [`agents/skills/attack-workspace-testing/SKILL.md`](agents/skills/attack-workspace-testing/SKILL.md) |
| Build a slide deck | [`agents/skills/slide-deck/SKILL.md`](agents/skills/slide-deck/SKILL.md) |

## Procedures for people

| Topic | Document |
| --- | --- |
| Shared browser testing and agent access | [`agents/sops/browser-testing.html`](agents/sops/browser-testing.html) |
| Initial project setup | [`agents/sops/initial-project-setup.html`](agents/sops/initial-project-setup.html) |
| Git setup and raising a pull request | [`agents/sops/pull-requests.html`](agents/sops/pull-requests.html) |

## Adding to the package

See [`agents/README.md`](agents/README.md). Add new skills and SOPs through a
pull request like any other change, and add a row to the tables above so other
assistants can find them.
