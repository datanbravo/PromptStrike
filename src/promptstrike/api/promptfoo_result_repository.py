
"""Transactional persistence for individual Promptfoo evaluations."""

from uuid import UUID

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .db import get_connection
from .assessment_repository import _validate_record


class PromptfooResultRepository:
    def save_evaluation(
        self,
        *,
        parent_attack,
        target,
        index,
        evaluation,
    ):
        project_id = parent_attack.get_project_id()
        parent_id = UUID(str(parent_attack.attack_id))
        llm_id = UUID(str(target.llm_id))

        prompt = evaluation.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("A generated prompt is required")

        plugin_id = evaluation.get("plugin_id") or "unknown"
        response = evaluation.get("response")
        if not isinstance(response, str):
            response = None

        status = (
            "completed"
            if evaluation.get("status") == "completed"
            else "failed"
        )

        parameters = {
            "parent_attack_id": str(parent_id),
            "generated_test_index": index,
        }

        tool_result = {
            "tool": "promptfoo",
            "parent_attack_id": str(parent_id),
            "test_index": index,
            "plugin_id": plugin_id,
            "assertion_passed": evaluation.get("assertion_passed"),
            "score": evaluation.get("score"),
            "grading": evaluation.get("grading") or {},
            "token_usage": evaluation.get("token_usage") or {},
            "security_verdict": "unreviewed",
            "error": evaluation.get("error"),
        }

        serialized_result = _validate_record(
            prompt, response, None, None, status, tool_result
        )

        name = (
            f"{parent_attack.get_name()} - "
            f"{plugin_id} - Test {index + 1}"
        )[:160]

        max_tokens = (
            parent_attack.get_configuration()
            .get_execution_parameters()
            .get("max_tokens")
        )

        # One transaction for Attack, Configuration, and Assessment.
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:

                # Lock the parent to serialize saves for this session.
                cur.execute(
                    """
                    SELECT a.attack_id
                    FROM attacks a
                    JOIN attack_configurations c
                        ON c.attack_id = a.attack_id
                    WHERE a.attack_id = %s
                      AND a.project_id = %s
                      AND c.method = 'promptfoo'
                    FOR UPDATE OF a
                    """,
                    (parent_id, project_id),
                )

                if cur.fetchone() is None:
                    raise ValueError("Parent Promptfoo session not found")

                # Check whether this test was already persisted.
                cur.execute(
                    """
                    SELECT
                        a.attack_id,
                        r.assessment_id,
                        r.utilized_prompt,
                        r.assessment_output,
                        r.execution_status,
                        r.tool_result
                    FROM attack_configurations c
                    JOIN attacks a ON a.attack_id = c.attack_id
                    JOIN assessment_results r
                        ON r.attack_id = a.attack_id
                       AND r.project_id = a.project_id
                    WHERE c.project_id = %s
                      AND c.method = 'promptfoo'
                      AND c.execution_parameters->>'parent_attack_id' = %s
                      AND c.execution_parameters->>'generated_test_index' = %s
                    """,
                    (project_id, str(parent_id), str(index)),
                )

                existing = cur.fetchone()

                if existing:
                    # An identical retry should return the existing IDs.
                    # A different result at the same index is a conflict.
                    if (
                        existing["utilized_prompt"] != prompt
                        or existing["assessment_output"] != response
                        or existing["execution_status"] != status
                        or existing["tool_result"] != tool_result
                    ):
                        raise ValueError(
                            "This session test index has already "
                            "been saved with different results"
                        )

                    return {
                        "attack_id": str(existing["attack_id"]),
                        "assessment_id": str(existing["assessment_id"]),
                        "plugin_id": plugin_id,
                        "test_index": index,
                        "already_saved": True,
                    }

                cur.execute(
                    """
                    INSERT INTO attacks (
                        project_id, attack_name,
                        prompt_input, progress_percent
                    )
                    VALUES (%s, %s, %s, %s)
                    RETURNING attack_id
                    """,
                    (
                        project_id,
                        name,
                        prompt,
                        100 if status == "completed" else 0,
                    ),
                )

                child_id = cur.fetchone()["attack_id"]

                cur.execute(
                    """
                    INSERT INTO attack_configurations (
                        attack_id,
                        project_id,
                        target_llm_id,
                        method,
                        max_tokens,
                        execution_parameters
                    )
                    VALUES (%s, %s, %s, 'promptfoo', %s, %s)
                    """,
                    (
                        child_id,
                        project_id,
                        llm_id,
                        max_tokens,
                        Jsonb(parameters),
                    ),
                )

                cur.execute(
                    """
                    INSERT INTO assessment_results (
                        project_id,
                        attack_id,
                        llm_id,
                        utilized_prompt,
                        assessment_output,
                        attack_success,
                        execution_status,
                        tool_result
                    )
                    VALUES (%s, %s, %s, %s, %s, NULL, %s, %s::jsonb)
                    RETURNING assessment_id
                    """,
                    (
                        project_id,
                        child_id,
                        llm_id,
                        prompt,
                        response,
                        status,
                        serialized_result,
                    ),
                )

                assessment_id = cur.fetchone()["assessment_id"]

                return {
                    "attack_id": str(child_id),
                    "assessment_id": str(assessment_id),
                    "plugin_id": plugin_id,
                    "test_index": index,
                    "already_saved": False,
                }
