from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from promptstrike.prompt_template_manager import PromptTemplateManager

from promptstrike.manual_prompting import ManualPrompter, PromptingError


app = FastAPI()
router = APIRouter(tags=["Manual Prompter"])


def get_prompter() -> ManualPrompter:
    return ManualPrompter()


def get_template_manager() -> PromptTemplateManager:
    return PromptTemplateManager()


class PromptRequest(BaseModel):
    model: str
    source: Literal["manual", "template"]
    prompt: str | None = None
    template_content: str | None = None
    project_id: int | None = Field(default=None, gt=0, le=9223372036854775807)
    template_id: UUID | None = None


@app.get("/health")
def health():
    return {"status": "ok"}


@router.post("/manual-prompt")
def manual_prompt(
    request: PromptRequest,
    prompter: ManualPrompter = Depends(get_prompter),
    template_manager: PromptTemplateManager = Depends(get_template_manager),
):
    if request.source == "template":
        if request.project_id is not None or request.template_id is not None:
            if request.project_id is None or request.template_id is None:
                raise HTTPException(
                    status_code=400,
                    detail="project_id and template_id are required together.",
                )
            template = template_manager.get_template(request.template_id, request.project_id)
            if template is None:
                raise HTTPException(status_code=404, detail="Template not found.")
            try:
                prompt = template.get_content()
            except ValueError as error:
                raise HTTPException(status_code=400, detail=str(error)) from error
        else:
            prompt = request.template_content
        empty_message = "Template content cannot be empty."
    else:
        prompt = request.prompt
        empty_message = "Prompt text cannot be empty."
    if prompt is None or not prompt.strip():
        raise HTTPException(status_code=400, detail=empty_message)

    try:
        response = prompter.send(request.model, prompt)
    except PromptingError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message) from None

    return {
        "model": request.model,
        "source": request.source,
        "prompt": prompt,
        "response": response,
    }


app.include_router(router)
