"""REST results read API and analyst-verdict updates for Team 14."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Response
from pydantic import BaseModel, ConfigDict, StrictBool

from .assessment_repository import AssessmentRepository
from ..results_service import ResultsService, assessment_for_api

router = APIRouter(prefix="/api/projects/{project_id}", tags=["Results"])
ProjectID = Annotated[int, Path(gt=0, le=9223372036854775807)]
repository = AssessmentRepository()
service = ResultsService(repository)


class VerdictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attack_success: StrictBool | None
    severity: Literal["critical", "high", "medium", "low", "informational"] | None = None


@router.get("/results")
def get_project_results(project_id: ProjectID):
    result = service.get_project_results(project_id)
    if result is None:
        raise HTTPException(404, "Project not found")
    return result


@router.get("/assessments")
def list_project_assessments(project_id: ProjectID):
    if not repository.project_exists(project_id):
        raise HTTPException(404, "Project not found")
    return [assessment_for_api(row) for row in repository.list_assessments(project_id)]


@router.patch("/assessments/{assessment_id}/verdict")
def update_verdict(project_id: ProjectID, assessment_id: UUID, data: VerdictInput):
    if not repository.project_exists(project_id):
        raise HTTPException(404, "Project not found")
    try:
        changes = {"attack_success": data.attack_success}
        if "severity" in data.model_fields_set:
            changes["severity"] = data.severity
        updated = repository.set_verdict(
            project_id, assessment_id, **changes,
        )
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    if updated is None:
        raise HTTPException(404, "Completed assessment not found")
    # Refresh the cached metrics after the analyst modifies a verdict.
    service.refresh_saved_metrics(project_id)
    return assessment_for_api(updated)


@router.delete("/assessments/{assessment_id}", status_code=204)
def delete_failed_assessment(project_id: ProjectID, assessment_id: UUID):
    if not repository.project_exists(project_id):
        raise HTTPException(404, "Project not found")
    deleted = repository.delete_failed_assessment(project_id, assessment_id)
    if not deleted:
        if repository.assessment_exists(project_id, assessment_id):
            raise HTTPException(409, "Only failed or errored assessments can be deleted")
        raise HTTPException(404, "Assessment not found")
    service.refresh_saved_metrics(project_id)
    return Response(status_code=204)