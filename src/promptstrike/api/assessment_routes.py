"""Execute a saved attack through C7 using its project-owned target."""
from threading import BoundedSemaphore, Lock
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, HTTPException, Path
from pydantic import BaseModel, ConfigDict

from .attack_repository import AttackRepository
from ..exploitation_tools_prompter import ToolExecutionError
from ..prompt_assessor import PromptAssessor

router = APIRouter(prefix="/api/projects/{project_id}/attacks", tags=["Assessment execution"])
ProjectID = Annotated[int, Path(gt=0, le=9223372036854775807)]
active = set()
active_lock = Lock()
tool_capacity = BoundedSemaphore(1)


class RunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


@router.post("/{attack_id}/run")
def run_attack(
    project_id: ProjectID,
    attack_id: UUID,
    data: Annotated[RunInput | None, Body()] = None,
):
    attack = AttackRepository().get_attack(project_id, str(attack_id))
    if attack is None:
        raise HTTPException(404, "Attack not found")
    method = attack.get_configuration().get_method()
    key = (project_id, attack_id)
    with active_lock:
        if key in active:
            raise HTTPException(409, "This attack is already running")
        active.add(key)
    acquired = False
    try:
        if method != "custom":
            acquired = tool_capacity.acquire(blocking=False)
            if not acquired:
                raise HTTPException(429, "An assessment tool is already running")
        result = PromptAssessor().assess(project_id, str(attack_id))
        if result.get("persistence_error"):
            raise HTTPException(503, result)
        if result.get("execution_status") in {"failed", "timed_out", "cancelled"}:
            error = result.get("error") or {}
            status = 504 if result["execution_status"] == "timed_out" else {
                "endpoint_not_approved": 403,
                "model_unavailable": 409,
                "unsupported_provider": 400,
                "unsupported_auth": 400,
                "invalid_settings": 400,
                "tool_unavailable": 503,
                "garak_unavailable": 503,
                "target_unreachable": 503,
                "runtime_unavailable": 503,
            }.get(error.get("code"), 502)
            if type(error.get("status_code")) is int and 400 <= error["status_code"] <= 599:
                status = error["status_code"]
            raise HTTPException(status, result)
        return result
    except ToolExecutionError as error:
        raise HTTPException(error.status_code, {"code": error.code, "message": error.message}) from None
    finally:
        if acquired:
            tool_capacity.release()
        with active_lock:
            active.discard(key)
