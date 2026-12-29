from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, HTTPException, Path, Response
from psycopg.errors import CheckViolation, ForeignKeyViolation, RestrictViolation
from ..prompt_template_manager import PromptTemplateManager
from .template_schemas import TemplateInput, TemplateResponse


router = APIRouter(prefix='/api/projects/{project_id}/templates', tags=['Prompt Templates'])
manager = PromptTemplateManager()
ProjectID = Annotated[int, Path(gt=0, le=9223372036854775807)]


@router.post('', status_code=201, response_model=TemplateResponse)
def create_template(project_id: ProjectID, data: TemplateInput):
    try:
        return manager.add_template(
            project_id=project_id,
            content=data.prompt_content.content,
            template_name=data.prompt_content.template_name,
            payload=data.prompt_content.payload,
            template_note=data.prompt_content.template_note,
            template_category=data.prompt_content.template_category,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except CheckViolation as exc:
        raise HTTPException(400, 'Invalid template data') from exc
    except ForeignKeyViolation as exc:
        raise HTTPException(404, 'Project not found') from exc


@router.get('', response_model=list[TemplateResponse])
def list_templates(project_id: ProjectID):
    templates = manager.list_templates(project_id)
    if templates is None:
        raise HTTPException(404, 'Project not found')
    return templates


@router.get('/{template_id}', response_model=TemplateResponse)
def get_template(project_id: ProjectID, template_id: UUID):
    template = manager.get_template(template_id, project_id)
    if template is None:
        raise HTTPException(404, 'Template not found')
    return template


@router.put('/{template_id}', response_model=TemplateResponse)
def update_template(project_id: ProjectID, template_id: UUID, data: TemplateInput):
    try:
        template = manager.update_template(
            template_id=template_id,
            project_id=project_id,
            content=data.prompt_content.content,
            template_name=data.prompt_content.template_name,
            payload=data.prompt_content.payload,
            template_note=data.prompt_content.template_note,
            template_category=data.prompt_content.template_category,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except CheckViolation as exc:
        raise HTTPException(400, 'Invalid template data') from exc
    if template is None:
        raise HTTPException(404, 'Template not found')
    return template


@router.delete('/{template_id}', status_code=204)
def delete_template(project_id: ProjectID, template_id: UUID):
    try:
        # The UI confirms before sending DELETE; no additional request field is required.
        deleted = manager.delete_template(template_id, project_id, confirmed=True)
    except (ForeignKeyViolation, RestrictViolation) as exc:
        raise HTTPException(409, 'Related records prevent template deletion') from exc
    if not deleted:
        raise HTTPException(404, 'Template not found')
    return Response(status_code=204)
