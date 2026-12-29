
"""Run saved Promptfoo attacks with execution-time credentials."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, HTTPException, Path
from pydantic import BaseModel, ConfigDict, SecretStr

from ..api.attack_repository import AttackRepository
from ..api.assessment_routes import active, active_lock, tool_capacity
from ..exploitation_tools_prompter import ToolExecutionError
from ..prompt_assessor import PromptAssessor

router = APIRouter(
    prefix="/api/projects/{project_id}/promptfoo",
    tags=["Promptfoo"],
)

ProjectID = Annotated[int, Path(gt=0, le=9223372036854775807)]


class PromptfooRunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: SecretStr | None = None


@router.post("/attacks/{attack_id}/run")
def run_promptfoo(
    project_id: ProjectID,
    attack_id: UUID,
    data: Annotated[PromptfooRunInput | None, Body()] = None,
):
    attack = AttackRepository().get_attack(project_id, str(attack_id))

    if attack is None:
        raise HTTPException(404, "Attack not found")

    if attack.get_configuration().get_method() != "promptfoo":
        raise HTTPException(400, "Attack is not configured for Promptfoo")

    key = (project_id, attack_id)

    with active_lock:
        if key in active:
            raise HTTPException(409, "This attack is already running")
        active.add(key)

    acquired = False
    try:
        acquired = tool_capacity.acquire(blocking=False)
        if not acquired:
            raise HTTPException(429, "An assessment tool is already running")

        api_key = (
            data.api_key.get_secret_value()
            if data and data.api_key is not None
            else ""
        )

        result = PromptAssessor().run_assessment(
            attack,
            api_key=api_key,
        )

        if result.get("persistence_error"):
            raise HTTPException(503, result)

        if result.get("execution_status") in {
            "failed", "timed_out", "cancelled"
        }:
            error = result.get("error") or {}
            status = 504 if result["execution_status"] == "timed_out" else {
                "endpoint_not_approved": 403,
                "model_unavailable": 409,
                "unsupported_provider": 400,
                "unsupported_auth": 400,
                "invalid_settings": 400,
                "tool_unavailable": 503,
                "target_unreachable": 503,
                "runtime_unavailable": 503,
            }.get(error.get("code"), 502)

            explicit_status = error.get("status_code")
            if (
                type(explicit_status) is int
                and 400 <= explicit_status <= 599
            ):
                status = explicit_status

            raise HTTPException(status, result)

        return result

    except ToolExecutionError as error:
        raise HTTPException(
            error.status_code,
            {"code": error.code, "message": error.message},
        ) from None
    finally:
        if acquired:
            tool_capacity.release()
        with active_lock:
            active.discard(key)
