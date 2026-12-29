"""Business service for results aggregation; no UI or tool-specific logic."""

from .metrics_calculator import calculate_metrics
from .api.assessment_repository import AssessmentRepository


def assessment_for_api(row: dict) -> dict:
    result = {**row, "project_id": str(row["project_id"])} if "project_id" in row else dict(row)
    tool_result = result.get("tool_result") or {}
    if tool_result.get("tool") == "pyrit" and tool_result.get("input_mode") in {"pyrit_attack", "scenario_dataset"}:
        scenario = tool_result.get("scenario") or "PyRIT"
        technique = tool_result.get("technique") or "attack"
        result.setdefault(
            "attack_name",
            f"{scenario} / {technique} · {str(tool_result.get('attack_result_id', ''))[:8]}",
        )
    return result


class ResultsService:
    def __init__(self, repository=None):
        self.repository = repository or AssessmentRepository()

    def get_project_results(self, project_id: int) -> dict | None:
        if not self.repository.project_exists(project_id):
            return None
        rows = self.repository.list_assessments(project_id)
        return {
            "project_id": str(project_id),
            "metrics": calculate_metrics(rows),
            "assessments": [assessment_for_api(row) for row in rows],
        }

    def refresh_saved_metrics(self, project_id: int) -> dict | None:
        result = self.get_project_results(project_id)
        if result is None:
            return None
        self.repository.save_project_metrics(project_id, result["metrics"])
        return result
