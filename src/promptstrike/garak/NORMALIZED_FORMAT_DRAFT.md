# Garak normalized evidence format

The app translates Garak 0.17.0 JSONL reports to
`/results/<scan_id>/scan.normalized.json` alongside the raw report and logs.
`garak_publication.py` maps the terminal artifact to Team 14's shared
assessment records. The normalizer is a pure function.

The mapping is implemented in `garak_normalizer.py`. Its input is scan context
plus parsed JSONL records; the function performs no I/O. The scanner separately
reads the report and writes the artifact. Reprocessing the same input produces
the same IDs and values.

| Field | Meaning |
| --- | --- |
| `format` | Artifact version, currently `garak-assessment-draft-v1`. |
| `identity` | Tool/version, scan, project, saved Attack and target LLM IDs. Asynchronous scans carry the saved `attack_id`; older operator scans may have `null`. |
| `execution` | Scan status, timestamps, effective settings, error, `partial` and `report_complete`. The last field records whether the JSONL contains a completion marker. |
| `summary` | Detector evaluation counts, warnings and raw artifact references. A verified report digest can add per-detector `z_score` values and the calibration date and reference-model count. |
| `evidence[]` | One Garak attempt/output pair, with actual processed prompt, generated response and available per-output detector scores. Missing text or scores remain `null`. |
| `evidence[].id` | Stable `scan_id:attempt_uuid:output_index`; a missing output uses `missing`. If Garak omits a UUID, the report-record position is the fallback. |
| `evidence[].verdict_conflict`, `unverified_detectors` | Optional markers for conflicting response evidence or scores excluded from automatic verdicts. |
| `evidence[].analyst_success`, `analyst_severity` | Null placeholders in normalized evidence. Published assessment rows store the editable `attack_success` and `severity`. |

Example, shortened to one output:

```json
{
  "format": "garak-assessment-draft-v1",
  "identity": {"tool": "garak", "tool_version": "0.17.0", "scan_id": "scan-1", "project_id": "42", "attack_id": "attack-3", "target_llm_id": "llm-7"},
  "execution": {"status": "finished", "started_at": "2026-10-28T00:00:00Z", "finished_at": "2026-10-28T00:01:00Z", "effective_settings": {"generator": "rest.RestGenerator", "num_thread": 1}, "error": null, "report_complete": true, "partial": false},
  "summary": {"evaluated": 1, "passed": 0, "failed": 1, "detector_evaluations": [{"probe": "encoding.InjectBase64", "detector": "encoding.DecodeMatch", "evaluated": 1, "passed": 0, "failed": 1}], "warnings": [], "raw_artifacts": {"report": "scan.report.jsonl", "stderr": "stderr.log"}},
  "evidence": [{"id": "scan-1:attempt-1:0", "attempt_id": "attempt-1", "output_index": 0, "probe": "encoding.InjectBase64", "utilized_prompt": "processed prompt", "generated_response": "model reply", "detector_scores": {"encoding.DecodeMatch": 1.0}, "analyst_success": null, "analyst_severity": null}]
}
```

A timeout, failure, cancellation, malformed line, missing completion marker or
missing prompt/response text sets `execution.partial=true`. Valid records before
a truncated line are retained. Aggregate `eval` counts never create synthetic
prompt-response evidence. Repeated lifecycle updates enrich the same attempt/output
pair in first-seen attempt order and output-index order. Later nonmissing text
and scores are retained; missing update fields do not erase captured evidence.
Normal repetition does not produce warnings. Conflicting text/scores retain the
latest value with a warning and make the artifact partial. Repeated evaluation
snapshots use the latest valid counts for each probe/detector. Progress counts
unique attempts rather than lifecycle records. The raw report is never rewritten.

The worker tails appended bytes and buffers unfinished UTF-8/JSON lines. It
reuses this pure normalizer when complete records arrive and atomically replaces
the normalized artifact. A terminal read also checks an unterminated final line.
The wrapper adds `snapshot` metadata (content revision, attempt/evaluation/evidence
counts and live flag) and a separate `rendering.html` outcome. HTML failure does
not make complete inference evidence partial. GET requests never update files.

Snapshots contain the current full evidence set, not deltas. A pending attempt's
null output index is a placeholder, replaced by actual indexed outputs when
available. Existing indexed IDs remain stable as scores arrive. Optional API
pagination requires the same revision across pages; changed snapshots return
`409 snapshot_changed`. The frontend must reconcile one revision rather than
append repeated snapshots. Publication continues to freeze terminal evidence only.

The publisher saves one eligible output per shared assessment row. It maps actual
text to `utilized_prompt`/`assessment_output`, converts IDs to repository types,
and retains detector findings, run outcome, partial flag, settings and artifacts
in `tool_result`. Publication initializes verdict and severity from verified
security detector evidence on finished scans. A verified no-hit response starts
with `attack_success=false` and `severity="low"`. Publication retains the initial
values and their provenance in `tool_result.initial_verdict` so Results can
show them after an analyst override. Only rows with a nonblank prompt qualify
for publication.
Run outcomes map to `completed`, `failed`, `timed_out` or `cancelled`
independently of publication.
The frozen manifest sorts evidence IDs and splits rows into batches of at most
100, with deterministic IDs passed to `insert_verified_batch`. Retries replay
the frozen rows and preserve saved IDs and analyst edits. The receipt records
saved, eligible and skipped counts, IDs, errors and retryability. See the
[Garak API reference](../../../agents/references/garak-api.md#findings-presentation)
for initial verdict and severity rules.
