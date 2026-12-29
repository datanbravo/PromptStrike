# Project XML import and export

The dashboard's **Download project XML** action exports a project under
SRS 3.2.4.4. **Import XML** creates a new active project from the file under
SRS 3.2.4.5. Use a project download for import. The XML from the Report page
uses a separate [report export format](reporting.md#exports).

## Format

`GET /api/projects/{project_id}/export-xml` returns a UTF-8 XML attachment.
`POST /api/projects/import-xml` takes the XML as the request body with
`application/xml` or `text/xml` and returns the new project with HTTP 201.
The file limit is 16 MiB. Legacy `version="1.0" scope="metadata-only"` files
are accepted with their original 150,000-character boundary.

New exports use `<promptstrike-project version="2.0" scope="project">`.
Its four child elements appear once each:

| Section | Contents |
| --- | --- |
| `metadata` | Project name, assessment name/type, dates, analyst initials, description and project options |
| `llms` | `llm` records with an `llm_id`, name, provider, model and HTTP(S) connection URL |
| `attacks` | `attack` records with an `attack_id`, name and original prompt input for grouping saved assessments |
| `assessments` | `assessment` records with `attack_id`, `llm_id`, `utilized_prompt`, `assessment_output`, `attack_success`, `severity`, `execution_status` and `assessed_at` |

Record fields are child elements. IDs link records inside the file. Dates use
ISO 8601 with an offset. `attack_success` is `true`, `false`, or `nil="true"`
for an unreviewed assessment. Null text also uses `nil="true"`; an empty
element represents an empty string. A text field with `encoding="base64-utf8"`
contains UTF-8 text with characters that XML 1.0 cannot represent directly.

Import validates the document and its references, then writes all records in
one transaction. Archives may contain at most 20 LLM records, matching normal
project creation and updates. An oversized archive returns HTTP 400 before
any records are written. The new project gets fresh IDs and its LLM connections
start as unverified. The archive contains saved assessment history. Credentials,
secret references, runnable attack configuration, and tool-specific data are
outside the archive. Saved prompts and responses are exported verbatim and may
contain sensitive assessment evidence.

Connection URLs must exclude credentials, queries, and fragments. If an older
registration contains any of these, correct the URL before exporting. XML
document type declarations, custom entities, and stylesheet instructions are
rejected on import.
