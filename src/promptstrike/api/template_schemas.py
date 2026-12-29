"""Request and response shapes for the prompt template API."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StrictStr, ValidationInfo, field_serializer, field_validator

from ..prompt_template_holder import validate_template_metadata


class PromptContentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_name: StrictStr | None = None
    content: StrictStr
    payload: list[StrictStr] | None = None
    template_note: StrictStr | None = None
    template_category: StrictStr | None = None

    @field_validator("template_name", "content")
    @classmethod
    def not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must be a non-empty string")
        return value

    @field_validator("template_note", "template_category")
    @classmethod
    def valid_metadata(cls, value: str | None, info: ValidationInfo) -> str | None:
        return validate_template_metadata(value, info.field_name)

    @field_validator("payload", mode="before")
    @classmethod
    def normalize_empty_payload(cls, value):
        return None if isinstance(value, list) and not value else value

    @field_validator("payload")
    @classmethod
    def payload_not_blank(cls, values: list[str] | None) -> list[str] | None:
        if values is not None and any(not value.strip() for value in values):
            raise ValueError("payload must contain non-empty strings")
        return values


class TemplateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt_content: PromptContentInput


class TemplateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    template_id: UUID
    project_id: int | None
    prompt_content: PromptContentInput
    created_at: datetime
    updated_at: datetime

    @field_serializer("project_id")
    def serialize_project_id(self, project_id: int | None) -> str | None:
        # Decimal strings preserve BIGINT precision in browser clients.
        return str(project_id) if project_id is not None else None
