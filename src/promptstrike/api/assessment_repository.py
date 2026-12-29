"""Team 14 persistence for assessed prompts and calculated project summaries."""

import json
from hashlib import sha256
from uuid import UUID

from psycopg.rows import dict_row

from .db import get_connection

_ALLOWED_STATUSES = frozenset({
    "pending", "running", "completed", "failed", "timed_out", "cancelled"
})
_ALLOWED_SEVERITIES = frozenset({
    "critical", "high", "medium", "low", "informational"
})
_UNSET = object()


class AssessmentBatchConflict(ValueError):
    pass


def _validate_identity(project_id, attack_id, llm_id):
    if type(project_id) is not int or not 0 < project_id <= 9223372036854775807:
        raise ValueError("Invalid project ID")
    if not isinstance(attack_id, UUID) or not isinstance(llm_id, UUID):
        raise ValueError("Attack and LLM IDs must be UUIDs")


def _validate_json_text(value):
    if isinstance(value, str):
        value.encode("utf-8")
        if "\x00" in value:
            raise ValueError("JSON text cannot contain null characters")
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("JSON object keys must be text")
            _validate_json_text(key)
            _validate_json_text(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _validate_json_text(item)


def _validate_record(prompt, output, verdict, severity, status, tool_result):
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("An actual utilized prompt is required")
    if output is not None and not isinstance(output, str):
        raise ValueError("Assessment output must be text or null")
    if "\x00" in prompt or (output is not None and "\x00" in output):
        raise ValueError("Assessment text cannot contain null characters")
    if verdict is not None and type(verdict) is not bool:
        raise ValueError("Assessment verdict must be Boolean or null")
    if not isinstance(status, str) or status not in _ALLOWED_STATUSES:
        raise ValueError("Invalid execution status")
    if status != "completed" and verdict is not None:
        raise ValueError("Only completed assessments can have a verdict")
    if verdict is not None and (not output or not output.strip()):
        raise ValueError("A verdict requires a captured LLM response")
    if severity is not None and (not isinstance(severity, str) or severity not in _ALLOWED_SEVERITIES):
        raise ValueError("Invalid severity")
    if tool_result is not None and not isinstance(tool_result, dict):
        raise ValueError("Tool result must be a JSON object or null")
    try:
        prompt.encode("utf-8")
        if output is not None:
            output.encode("utf-8")
        _validate_json_text(tool_result)
        payload = json.dumps(tool_result, allow_nan=False, ensure_ascii=False)
        payload.encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ValueError("Assessment must contain valid text and JSON data") from exc
    return payload if tool_result is not None else None


class AssessmentRepository:
    def __init__(self, connection_factory=None):
        self.connection_factory = connection_factory or get_connection

    def project_exists(self, project_id: int) -> bool:
        with self.connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM projects WHERE project_id = %s", (project_id,))
                return cur.fetchone() is not None

    def list_assessments(self, project_id: int) -> list[dict]:
        with self.connection_factory() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("""
                    SELECT assessment_id, project_id, attack_id, llm_id,
                           utilized_prompt, assessment_output, attack_success,
                           severity, execution_status, tool_result,
                           assessed_at, updated_at
                    FROM assessment_results
                    WHERE project_id = %s
                      AND COALESCE(tool_result->>'input_mode', '') <> 'pyrit_execution'
                    ORDER BY assessed_at, assessment_id
                """, (project_id,))
                return cur.fetchall()

    def insert_assessment(self, *, project_id: int, attack_id: UUID,
                          llm_id: UUID, utilized_prompt: str,
                          assessment_output: str | None = None,
                          attack_success: bool | None = None,
                          severity: str | None = None,
                          execution_status: str = "completed",
                          tool_result: dict | None = None) -> dict:
        _validate_identity(project_id, attack_id, llm_id)
        payload = _validate_record(utilized_prompt, assessment_output, attack_success,
                                   severity, execution_status, tool_result)
        with self.connection_factory() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("""
                    INSERT INTO assessment_results
                        (project_id, attack_id, llm_id, utilized_prompt,
                         assessment_output, attack_success, severity,
                         execution_status, tool_result)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                    RETURNING *
                """, (project_id, attack_id, llm_id, utilized_prompt,
                      assessment_output, attack_success, severity,
                      execution_status,
                      payload))
                return cur.fetchone()

    def set_verdict(self, project_id: int, assessment_id: UUID, *,
                    attack_success: bool | None, severity=_UNSET) -> dict | None:
        if attack_success is not None and not isinstance(attack_success, bool):
            raise ValueError("Verdict must be a Boolean or null")
        if severity is not _UNSET and severity is not None and (not isinstance(severity, str) or severity not in _ALLOWED_SEVERITIES):
            raise ValueError("Invalid severity")
        with self.connection_factory() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("""
                    SELECT execution_status, assessment_output, severity
                    FROM assessment_results
                    WHERE project_id = %s AND assessment_id = %s
                    FOR UPDATE
                """, (project_id, assessment_id))
                row = cur.fetchone()
                if row is None or row["execution_status"] != "completed":
                    return None
                if severity is _UNSET:
                    severity = row["severity"]
                output = row["assessment_output"]
                if attack_success is not None and (not output or not output.strip()):
                    raise ValueError("A verdict requires a captured LLM response")
                cur.execute("""
                    UPDATE assessment_results
                    SET attack_success = %s, severity = %s,
                        tool_result = CASE
                            WHEN tool_result->>'tool' = 'garak'
                             AND jsonb_typeof(tool_result->'initial_verdict') = 'object'
                            THEN tool_result || '{"verdict_source":"analyst"}'::jsonb
                            ELSE tool_result
                        END,
                        updated_at = now()
                    WHERE project_id = %s AND assessment_id = %s
                      AND execution_status = 'completed'
                    RETURNING *
                """, (attack_success, severity, project_id, assessment_id))
                return cur.fetchone()

    def delete_failed_assessment(self, project_id: int, assessment_id: UUID) -> bool:
        """Remove an assessment only when its execution failed or recorded an error."""
        with self.connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    DELETE FROM assessment_results
                    WHERE project_id = %s
                      AND assessment_id = %s
                      AND (
                          execution_status IN ('failed', 'timed_out', 'cancelled')
                          OR tool_result ? 'error'
                      )
                    RETURNING assessment_id
                """, (project_id, assessment_id))
                return cur.fetchone() is not None

    def assessment_exists(self, project_id: int, assessment_id: UUID) -> bool:
        with self.connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT 1 FROM assessment_results
                    WHERE project_id = %s AND assessment_id = %s
                """, (project_id, assessment_id))
                return cur.fetchone() is not None

    def save_project_metrics(self, project_id: int, metrics: dict) -> None:
        """Save a cache; metrics are always recomputed from assessments first."""
        with self.connection_factory() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO project_results (
                        project_id, total_attacks_launched,
                        total_successful_attacks, summary_metrics,
                        severity_results, attack_metrics, calculated_at
                    ) VALUES (%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,now())
                    ON CONFLICT (project_id) DO UPDATE SET
                        total_attacks_launched=EXCLUDED.total_attacks_launched,
                        total_successful_attacks=EXCLUDED.total_successful_attacks,
                        summary_metrics=EXCLUDED.summary_metrics,
                        severity_results=EXCLUDED.severity_results,
                        attack_metrics=EXCLUDED.attack_metrics,
                        calculated_at=now()
                """, (
                    project_id,
                    metrics["total_attacks_launched"],
                    metrics["total_successful_attacks"],
                    json.dumps({
                        "ratio_attack_pass_fail": metrics["ratio_attack_pass_fail"],
                        "ratio_exploited_llms": metrics["ratio_exploited_llms"],
                    }),
                    json.dumps(metrics["severity_counts_by_llm"]),
                    json.dumps(metrics["attack_counts_by_llm"]),
                ))


    def insert_verified_batch(self, *, project_id: int, attack_id: UUID,
                              llm_id: UUID, batch_id: UUID,
                              assessments: list[dict]) -> list[dict]:
        """Atomically import reviewed rows, idempotent by attack/batch/row index.

        Uses an advisory transaction lock because existing schema.sql has no
        dedicated PyRIT import key/unique index. Re-importing an identical
        batch returns the same rows; a changed batch with the same key fails.
        Long-term production design should use a schema-level unique key.
        """
        _validate_identity(project_id, attack_id, llm_id)
        if not isinstance(batch_id, UUID):
            raise ValueError("Invalid assessment or import identity")
        if not isinstance(assessments, list) or not 1 <= len(assessments) <= 100:
            raise ValueError("Import must contain 1 to 100 assessments")

        prepared = []
        for index, item in enumerate(assessments):
            if not isinstance(item, dict) or item.get("project_id") != project_id or \
                    item.get("attack_id") != attack_id or item.get("llm_id") != llm_id:
                raise ValueError("Assessment does not match the selected attack")
            prompt, output, verdict = (item.get("utilized_prompt"),
                                       item.get("assessment_output"), item.get("attack_success"))
            status, severity = item.get("execution_status"), item.get("severity")
            data = item.get("tool_result")
            if not isinstance(data, dict):
                raise ValueError("Tool result must be a JSON object")
            _validate_record(prompt, output, verdict, severity, status, data)
            fingerprint = sha256(json.dumps(
                [prompt, output, verdict, severity, status, data],
                sort_keys=True, allow_nan=False, ensure_ascii=False,
            ).encode("utf-8")).hexdigest()
            meta = {"batch_id": str(batch_id), "index": index, "fingerprint": fingerprint}
            tool_result = {**data, "_promptstrike_import": meta}
            serialized = _validate_record(prompt, output, verdict, severity, status, tool_result)
            prepared.append((prompt, output, verdict, severity, status, serialized))

        saved = []
        # Python psycopg transaction commits only if every item succeeds.
        with self.connection_factory() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                            (f"pyrit:{project_id}:{attack_id}:{batch_id}",))
                cur.execute("""
                    SELECT * FROM assessment_results
                    WHERE project_id = %s AND attack_id = %s
                      AND tool_result->'_promptstrike_import'->>'batch_id' = %s
                    ORDER BY (tool_result->'_promptstrike_import'->>'index')::int
                """, (project_id, attack_id, str(batch_id)))
                existing_rows = cur.fetchall()
                if existing_rows and len(existing_rows) != len(prepared):
                    raise AssessmentBatchConflict("Batch ID was already imported with different rows")
                for index, (prompt, output, verdict, severity, status, payload) in enumerate(prepared):
                    existing = existing_rows[index] if existing_rows else None
                    if existing is not None:
                        imported_meta = existing["tool_result"].get("_promptstrike_import", {})
                        same = (existing["llm_id"] == llm_id and
                                existing["utilized_prompt"] == prompt and
                                existing["assessment_output"] == output and
                                existing["attack_success"] == verdict and
                                existing["severity"] == severity and
                                existing["execution_status"] == status and
                                existing["tool_result"] == json.loads(payload))
                        if imported_meta.get("fingerprint") is not None:
                            # A later analyst verdict must survive retries of the original import.
                            same = existing["llm_id"] == llm_id and imported_meta == json.loads(payload)["_promptstrike_import"]
                        if not same:
                            raise AssessmentBatchConflict("Batch ID was already imported with different rows")
                        saved.append(existing)
                        continue
                    cur.execute("""
                        INSERT INTO assessment_results
                            (project_id, attack_id, llm_id, utilized_prompt,
                             assessment_output, attack_success, severity,
                             execution_status, tool_result)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                        RETURNING *
                    """, (project_id, attack_id, llm_id, prompt, output,
                          verdict, severity, status, payload))
                    saved.append(cur.fetchone())
        return saved


