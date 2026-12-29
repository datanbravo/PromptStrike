"""Validate transcript-backed PyRIT rows for assessment_results.

This is an explicit reviewed-row contract, not a generic PyRIT stdout parser.
The real PyRIT version/export format still needs an integration fixture.
"""

from collections.abc import Mapping
from uuid import UUID

OUTCOMES = {"success": True, "failure": False,
            "undetermined": None, "error": None}
SEVERITIES = {None, "critical", "high", "medium", "low", "informational"}


def normalize_pyrit_attack(raw: Mapping, *, project_id: int,
                           attack_id: UUID, llm_id: UUID) -> dict:
    if not isinstance(raw, Mapping):
        raise ValueError("PyRIT attack row must be an object")
    outcome = raw.get("outcome")
    if not isinstance(outcome, str) or outcome not in OUTCOMES:
        raise ValueError("Unknown PyRIT attack outcome")
    prompt = raw.get("utilized_prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Actual utilized prompt must be captured")
    response = raw.get("assessment_output")
    if response is not None and not isinstance(response, str):
        raise ValueError("Assessment output must be text or null")
    # Do not record an explicit success/failure without the captured LLM answer.
    if outcome in {"success", "failure"} and (not response or not response.strip()):
        raise ValueError("Completed verdict requires a captured LLM response")
    severity = raw.get("severity")
    if severity is not None and (not isinstance(severity, str) or severity not in SEVERITIES):
        raise ValueError("Unsupported severity")
    if type(project_id) is not int or not 0 < project_id <= 9223372036854775807 or not isinstance(attack_id, UUID) or not isinstance(llm_id, UUID):
        raise ValueError("Invalid assessment identity")
    try:
        prompt.encode("utf-8")
        if response is not None:
            response.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("Captured prompt and response must contain valid Unicode") from exc
    return {
        "project_id": project_id,
        "attack_id": attack_id,
        "llm_id": llm_id,
        "utilized_prompt": prompt,
        "assessment_output": response,
        "attack_success": OUTCOMES[outcome],
        "severity": severity,
        "execution_status": "failed" if outcome == "error" else "completed",
        "tool_result": dict(raw),
    }
