from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request, Response
from psycopg.errors import ForeignKeyViolation, RestrictViolation, CheckViolation
from starlette.concurrency import run_in_threadpool

from .project_manager import ProjectManager
from .project_schemas import ProjectInput, ProjectResponse
from .project_xml import MAX_BYTES, export_project_xml, parse_project_xml


router = APIRouter(
    prefix="/api/projects",
    tags=["Projects"]
)

manager = ProjectManager()
ProjectID = Annotated[int, Path(gt=0, le=9223372036854775807)]
XML_MEDIA_TYPE = "application/xml"


def _import_xml(data):
    return manager.import_archive(*parse_project_xml(data))


@router.post("/import-xml", status_code=201, response_model=ProjectResponse,
             openapi_extra={"requestBody": {"required": True, "content": {
                 XML_MEDIA_TYPE: {"schema": {"type": "string"}},
             }}})
async def import_project_xml(request: Request):
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in {XML_MEDIA_TYPE, "text/xml"}:
        raise HTTPException(415, "Send a project XML file as application/xml")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Project XML exceeds the 16 MiB limit")
        data.extend(chunk)
    try:
        return await run_in_threadpool(_import_xml, data)
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "Project XML must be UTF-8") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (ForeignKeyViolation, CheckViolation) as exc:
        raise HTTPException(400, "Project XML contains inconsistent records") from exc


@router.get("/{project_id}/export-xml", response_class=Response,
            responses={200: {"content": {XML_MEDIA_TYPE: {"schema": {"type": "string"}}}}})
def download_project_xml(project_id: ProjectID):
    snapshot = manager.read_archive(project_id)
    if snapshot is None:
        raise HTTPException(404, "Project not found")
    try:
        payload = export_project_xml(*snapshot)
    except ValueError as exc:
        raise HTTPException(422, "Review the project's LLM URLs before exporting") from exc
    if len(payload) > MAX_BYTES:
        raise HTTPException(413, "Project XML exceeds the 16 MiB limit")
    return Response(payload, media_type=XML_MEDIA_TYPE, headers={
        "Content-Disposition": f'attachment; filename="PromptStrike-{project_id}-Project.xml"',
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


@router.post("", status_code=201, response_model=ProjectResponse)
def create_project(data: ProjectInput):
    try:
        return manager.create_project(data.model_dump(mode="json", exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except CheckViolation:
        raise HTTPException(400, "Invalid project data")


@router.get("", response_model=list[ProjectResponse])
def list_projects():
    return manager.list_projects()


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(project_id: ProjectID):
    project = manager.get_project(project_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    return project


@router.put("/{project_id}", response_model=ProjectResponse)
def update_project(project_id: ProjectID, data: ProjectInput):
    try:
        project = manager.update_project(project_id, data.model_dump(mode="json", exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except (ForeignKeyViolation, RestrictViolation):
        raise HTTPException(409, "An LLM is referenced by another record and cannot be removed")
    except CheckViolation:
        raise HTTPException(400, "Invalid project data")
    if project is None:
        raise HTTPException(404, "Project not found")
    return project


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: ProjectID):
    try:
        deleted = manager.delete_project(project_id)
    except (ForeignKeyViolation, RestrictViolation):
        raise HTTPException(409, "Related records prevent project deletion")
    if not deleted:
        raise HTTPException(404, "Project not found")
    return Response(status_code=204)
