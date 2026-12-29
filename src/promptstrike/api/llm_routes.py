from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from psycopg.errors import ForeignKeyViolation, RestrictViolation

from .llm_repository import add_llms, delete_llm, list_llms, parse_csv, test_llm, update_llm

router = APIRouter(prefix="/api/projects/{project_id}/llms", tags=["LLM connections"])


class LLMInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=512)
    provider: str = Field(min_length=1, max_length=512)
    model: str = Field(min_length=1, max_length=512)
    connection_url: str = Field(min_length=1, max_length=2048)


class TestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: str | None = Field(default=None, max_length=4096)


def _make_row(data: LLMInput) -> dict:
    row = data.model_dump()
    for key in row:
        row[key] = row[key].strip()
        if not row[key]:
            raise HTTPException(400, f"{key.replace('_', ' ').capitalize()} cannot be blank")
    try:
        from .llm_repository import _validated_url
        row["connection_url"] = _validated_url(row["connection_url"])
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return row


@router.get("")
def get_llms(project_id: int):
    return list_llms(project_id)


@router.post("", status_code=201)
def create_llm(project_id: int, data: LLMInput):
    try:
        ids = add_llms(project_id, [_make_row(data)])
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    if ids is None:
        raise HTTPException(404, "Project not found")
    # SRS 3.4.3.9: respond with the created LLM resource.
    created_id = str(ids[0])
    created = next(
        (item for item in list_llms(project_id) if str(item["llm_id"]) == created_id),
        None,
    )

    if created is None:
        raise HTTPException(
            status_code=500,
            detail="Created LLM could not be retrieved",
        )

    return created


@router.post("/import-csv", status_code=201)
async def import_csv(project_id: int, request: Request):
    content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
    if content_type not in {"text/csv", "text/plain", "application/csv"}:
        raise HTTPException(415, "Send CSV content as text/csv")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 1024 * 1024:
            raise HTTPException(413, "CSV exceeds the 1 MiB limit")
    try:
        rows = parse_csv(body.decode("utf-8-sig"))
        ids = add_llms(project_id, rows)
    except UnicodeDecodeError as error:
        raise HTTPException(400, "CSV must be UTF-8 encoded") from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    if ids is None:
        raise HTTPException(404, "Project not found")
    return {"created": len(ids), "llm_ids": ids}


@router.put("/{llm_id}")
def edit_llm(project_id: int, llm_id: UUID, data: LLMInput):
    row = _make_row(data)
    try:
        result = update_llm(project_id, llm_id, row)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    if result is None:
        raise HTTPException(404, "LLM not found in this project")
    return result


@router.delete("/{llm_id}", status_code=204)
def remove_llm(project_id: int, llm_id: UUID):
    try:
        deleted = delete_llm(project_id, llm_id)
    except (ForeignKeyViolation, RestrictViolation) as error:
        raise HTTPException(409, "This LLM is used by an assessment and cannot be removed.") from error
    if not deleted:
        raise HTTPException(404, "LLM not found in this project")


@router.post("/{llm_id}/test")
def test_connection(project_id: int, llm_id: UUID, data: TestInput | None = None):
    result = test_llm(project_id, llm_id, data.api_key if data else None)
    if result is None:
        raise HTTPException(404, "LLM not found in this project")
    return result
