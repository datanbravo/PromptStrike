"""Prototype PyRIT route integration for the registered project/attack model.

A successful scanner subprocess is NOT proof of exploitation. The operator
must import reviewed attack-level transcripts separately.
"""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from .attack_repository import AttackRepository
from .assessment_repository import AssessmentRepository, AssessmentBatchConflict
from .project_repository import ProjectRepository
from ..pyrit_config import PyritScanConfig, select_pyrit_model_profile
from ..pyrit_normalizer import normalize_pyrit_attack
from ..pyrit_runner import PyritRunner, PyritBusyError
from ..results_service import ResultsService

router = APIRouter(prefix="/api/projects/{project_id}/attacks/{attack_id}/pyrit",
                   tags=["PyRIT"])
ProjectID = Annotated[int, Path(gt=0, le=9223372036854775807)]
attacks = AttackRepository()
projects = ProjectRepository()
assessments = AssessmentRepository()
runner = PyritRunner()
results = ResultsService(assessments)


class PyritRunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: Literal["garak.encoding"] = "garak.encoding"
    techniques: list[Literal["base64"]] = Field(default_factory=lambda: ["base64"], min_length=1, max_length=3)
    max_concurrency: StrictInt = Field(default=1, ge=1, le=2)


class PyritImportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: UUID  # Reuse the SAME UUID for retries; choose a new one for a new export.
    attacks: list[dict] = Field(min_length=1, max_length=100)


def checked_attack(project_id: int, attack_id: UUID):
    attack = attacks.get_attack(project_id, str(attack_id))
    if attack is None:
        raise HTTPException(404, "Attack not found")
    config = attack.get_configuration()
    if config.get_method() != "pyrit":
        raise HTTPException(409, "Attack was not configured for PyRIT")
    return config


def registered_llm(project_id: int, llm_id: UUID) -> dict:
    """Temporary bridge via Team 14's existing ProjectRepository response.

    Replace/verify with Team 13's approved connection interface after PR #36.
    No API secrets are exposed or sent from this route.
    """
    project = projects.get_project(project_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    for llm in project["llms"]:
        if str(llm["llm_id"]) == str(llm_id):
            return llm
    raise HTTPException(409, "Selected LLM is not registered to this project")


@router.post("/run")
def run_scan(project_id: ProjectID, attack_id: UUID, request: PyritRunInput):
    """Run the operator-provisioned SINGLE-model backend; not a generic connector."""
    attack_config = checked_attack(project_id, attack_id)
    try:
        llm_id = UUID(attack_config.get_target_llm())
        # C17: fail closed if active backend model and selected connection differ.
        selected_profile = select_pyrit_model_profile(registered_llm(project_id, llm_id))
        config = PyritScanConfig(
            project_id=project_id, attack_id=attack_id, llm_id=llm_id,
            scenario=request.scenario, target=selected_profile.target,
            techniques=tuple(request.techniques), max_concurrency=request.max_concurrency,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    try:
        scan = runner.run(config)
    except PyritBusyError as exc:
        raise HTTPException(409, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    return {
        "project_id": str(project_id),
        "attack_id": str(attack_id),
        "scan_status": "completed",
        "assessment_status": "awaiting_verified_import",
        "input_mode": "scenario_dataset",
        "scenario_result_id": str(scan.scenario_result_id) if scan.scenario_result_id else None,
        "message": "Import reviewed attack-level prompts, replies, and verdicts; CLI exit 0 is not an assessment verdict",
    }


@router.post("/import", status_code=201)
def import_verified_results(project_id: ProjectID, attack_id: UUID,
                            request: PyritImportInput):
    """Atomic, retry-safe import of operator-reviewed transcript rows."""
    attack_config = checked_attack(project_id, attack_id)
    try:
        llm_id = UUID(attack_config.get_target_llm())
        registered_llm(project_id, llm_id)
        normalized = [
            normalize_pyrit_attack(row, project_id=project_id,
                                   attack_id=attack_id, llm_id=llm_id)
            for row in request.attacks
        ]
        created = assessments.insert_verified_batch(
            project_id=project_id, attack_id=attack_id, llm_id=llm_id,
            batch_id=request.batch_id, assessments=normalized,
        )
    except AssessmentBatchConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    # Persisted metrics are a cache; GET /results recomputes from base records.
    results.refresh_saved_metrics(project_id)
    return {"imported": len(created),
            "batch_id": str(request.batch_id),
            "assessment_ids": [str(row["assessment_id"]) for row in created]}
