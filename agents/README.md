# PromptStrike AI tooling

Shared instructions, procedures and style guides for working on PromptStrike
with an AI assistant. Tool-neutral on purpose: everything here is plain Markdown
or HTML, with no dependency on any particular assistant or vendor, so it keeps
working when the team changes tools.

The team's rules live in [`../AGENTS.md`](../AGENTS.md). This folder holds the
material those rules point at. Read [the required-version policy](required-versions.md)
before changing dependencies or runtimes; the SRS defines the required versions.

```
agents/
├── README.md              this file
├── index.html             browsable list of the documents below
├── required-versions.md    SRS version requirements and change policy
├── architecture/          current implementation boundaries
│   ├── assessment-workflow.md
│   └── garak-deployment.md
├── team-contracts/        cross-team interface mappings and open decisions
│   └── c4-c5.md
├── mcp/                   client configuration fragments
├── skills/                task instructions for assistants
│   ├── attack-workspace-testing/SKILL.md
│   ├── browser-testing/SKILL.md
│   └── slide-deck/
│       └── SKILL.md
├── sops/                  procedures for people, written as web pages
│   ├── browser-testing.html
│   ├── initial-project-setup.html
│   └── pull-requests.html
├── references/            maintained API guides and HTML reference snapshots
│   ├── assessment-api.md
│   ├── assessment-security.md
│   ├── garak-api.md
│   ├── manual-prompting.md
│   ├── project-xml.md
│   ├── reporting.md
│   ├── PromptStrike_SRS_v1.0_reference.html
│   ├── Team14_SDD_reference.html
│   ├── PromptStrike_README_reference.html
│   └── team14-slide-style-guide.html
└── templates/             starting points
    └── SKILL.md.example
```

No application code goes in here, and nothing here is imported or run by the
project.

The HTML references are snapshots. Use the live root `README.md` for current
setup instructions and the [SvelteKit guide](../frontend-sveltekit/README.md)
for frontend builds and browser checks. The app redirects `/` to the built UI
at `/svelte/`. Keep the SRS and SDD image assets with their HTML files.

See the [shared browser testing guide](sops/browser-testing.html) for Playwright
checks and Codex, Copilot, OpenClaw, or other MCP client connections.

The maintained [assessment and PyRIT API guide](references/assessment-api.md)
covers saved-attack execution, transcript import/retries, SDK polling, results,
and verdicts.

The [Garak API guide](references/garak-api.md) covers scan profiles, live
evidence, publication, artifacts and frontend behavior. The
[Garak deployment guide](architecture/garak-deployment.md) describes runtime
isolation, persistence and recovery. The [reporting guide](references/reporting.md)
covers cumulative assessment snapshots and exports.

The [project XML guide](references/project-xml.md) covers project archives,
import validation and remapping saved evidence to fresh record identities.

The [manual prompting guide](references/manual-prompting.md) covers standalone
manual and template requests, model selection and error behavior.

The [assessment security guide](references/assessment-security.md) documents
the scoped security checks, JUnit collection and JSON evidence contract.

The [assessment workflow architecture](architecture/assessment-workflow.md)
explains component responsibilities, shared and dedicated execution paths,
target/credential boundaries, and storage/process lifetime.

The [C4/C5 contract comparison](team-contracts/c4-c5.md) maps the current shared
tool and Garak adapters to Team 10 SDD Contracts 45/46, with unresolved owner
decisions distinguished from implemented behavior.

## Using a skill

Point your assistant at the file. The instructions are written to be read, not
executed:

> Read `agents/skills/slide-deck/SKILL.md` and build a deck for the Subsystem 1
> design review.

Some assistants discover skills on their own if the files sit in a folder they
look for. If yours does, link this folder there instead of copying it, so there
is still one copy of each skill:

```bash
ln -s ../agents/skills <that-folder>
```

Keep the link out of the repo — add the tool's folder to `.gitignore` so
teammates on other tools aren't affected.

## Adding a skill

1. Copy the template into a new folder named after the task:
   ```bash
   mkdir -p agents/skills/my-task
   cp agents/templates/SKILL.md.example agents/skills/my-task/SKILL.md
   ```
2. Fill in the frontmatter. `name` must match the folder name, and `description`
   is what tells an assistant when to use the skill, so say what it produces and
   when it applies.
3. Write the steps as instructions to the assistant. Be specific about output
   format, file locations and naming.
4. Add a row to the skills table in [`../AGENTS.md`](../AGENTS.md) and a link in
   [`index.html`](index.html).
5. Open a pull request.

## Adding an SOP

SOPs are standalone HTML pages so anyone can open them in a browser or share
them without a Markdown renderer. Put the file in `sops/`, keep it to one
procedure, then link it from `../AGENTS.md` and `index.html`.

## Keeping it honest

A skill that doesn't match how the team actually works is worse than no skill.
If you work around one of these documents, fix the document in the same PR.
