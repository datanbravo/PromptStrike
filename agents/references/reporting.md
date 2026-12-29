# Assessment reports

The project Report page presents a cumulative snapshot of saved assessment
evidence. It reads the shared repository and metrics; it does not launch
scanners or assign verdicts.

The report contains an executive summary, project and target metadata,
generation time, analyst, classification, shared metrics, severity counts,
and exact prompt/response evidence. Execution status and stored verdicts are
displayed separately. A missing verdict remains unreviewed.

Pie charts show overall outcomes, confirmed severity and outcomes per model.
They use the report snapshot and include exact counts in their legends. Only
successful assessments with assigned severity contribute to confirmed severity.
Charts use inline SVG in the page and standalone HTML, including offline and
printed reports.

## Exports

Download standalone HTML or XML from the Report page. PDF uses the browser's
Print / Save as PDF dialog and report-specific print styles. There is no
server-side PDF endpoint or automatic PDF download.

Report content escapes model text. Downloads exclude connection URLs, API
credentials and arbitrary `tool_result` metadata; the tool name is retained.
Exact prompts and responses are included and can contain sensitive assessment
material. Responses use `Cache-Control: no-store`; HTML exports cannot run
scripts or load external resources.

## API and snapshot consistency

`GET /api/projects/{project_id}/report` returns:

```text
report_id, revision, generated_at, classification, executive_summary,
project {project_id, project_name, assessment metadata, llms},
summary {total, successful, unsuccessful, unreviewed, execution_counts}, charts,
metrics {shared calculate_metrics output}, assessments [...], formats
```

Project IDs are decimal strings in JSON. The repository reads project metadata,
target metadata and assessment evidence in one repeatable-read, read-only
transaction. Reports are generated snapshots rather than stored issued reports.
The content-based `report_id` is not a `project_reports` row ID.

`GET /api/projects/{project_id}/report/export?format=html|xml&revision=<sha256>`
returns an attachment. Export regenerates the snapshot and returns HTTP 409
when the supplied revision differs from the current content. The revision covers
project metadata, target names and models, evidence, verdicts and metrics;
generation time is excluded. A missing project returns HTTP 404.

The routes follow the Results read-access boundary. Deployment authorization
must protect project data and exports.

XML represents null as `nil="true"` and Boolean verdicts as `true`/`false`.
Dictionary keys use `entry key="..."` attributes. Carriage returns are escaped
to preserve CRLF. Text containing XML 1.0-invalid controls is UTF-8 base64 with
`encoding="base64-utf8"`; consumers must decode it. This export is not a project
metadata import format.

## Checking the workflow

Use a development deployment with saved assessments:

1. Open Results and Report for the same project. Compare exact evidence, model,
   tool, execution status, stored verdict and severity.
2. Download HTML and XML. Open the HTML offline and check long Unicode evidence,
   the five report sections and charts. Use Print / Save as PDF to inspect
   pagination.
3. Change an eligible stored verdict through the authorized Results workflow.
   Exporting the old revision must require a refresh. Refresh Report and check
   the updated metrics, verdict, severity and content ID.
4. Check an empty project and projects with pending or failed assessments.
   Unreviewed and failed executions must not become unsuccessful verdicts.
5. Check desktop/mobile layouts and a failed refresh. The page clears stale
   evidence before fetching; an error must not retain the previous report.

From the repository root with development dependencies installed:

```sh
.venv/bin/python -m pytest -q tests/test_reports.py tests/test_report_persistence.py
```

The persistence test creates a disposable PostgreSQL database through
`TEST_DATABASE_URL` or `DATABASE_URL`; the role needs database-create permission.
It exercises saved evidence rather than live scanner inference. Frontend build
and browser commands are in the [SvelteKit guide](../../frontend-sveltekit/README.md).
Record validation results for each tested revision in its PR.
