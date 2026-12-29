"""Read and export a consistent project report without changing assessments."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import HTMLResponse

from .results_routes import ProjectID
from ..report_service import ReportService, render_html, render_xml


router = APIRouter(prefix="/api/projects/{project_id}", tags=["Reports"])
service = ReportService()
PRIVATE_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def load_report(project_id, revision=None):
    report = service.generate(project_id)
    if report is None:
        raise HTTPException(404, "Project not found")
    if revision is not None and revision != report["revision"]:
        raise HTTPException(409, "Project evidence changed. Refresh the report before exporting.")
    return report


@router.get("/report")
def get_report(project_id: ProjectID, response: Response):
    response.headers.update(PRIVATE_HEADERS)
    return load_report(project_id)


@router.get("/report/export")
def export_report(
    project_id: ProjectID,
    format: Literal["html", "xml"] = "html",
    revision: str | None = Query(default=None, pattern=r"^[a-f0-9]{64}$"),
):
    report = load_report(project_id, revision)
    headers = {**PRIVATE_HEADERS,
               "Content-Disposition": f'attachment; filename="PromptStrike-{project_id}-Report.{format}"'}
    if format == "xml":
        return Response(render_xml(report), media_type="application/xml", headers=headers)
    headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
    return HTMLResponse(render_html(report), headers=headers)
