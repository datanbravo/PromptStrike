from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_serializer


class LLMInput(BaseModel):
    llm_id: UUID | None = None
    name: str
    provider: str
    model: str
    connection_url: str


class ProjectInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_name: str
    start_date: str
    analyst_initials: str
    assessment_name: str
    assessment_type: str
    end_date: str
    description: str | None = None
    target_environment: Literal["Production", "Testing", "Development"] = "Production"
    risk_level: Literal["Low", "Medium", "High"] = "Medium"
    attack_mode: Literal["Conservative", "Moderate", "Aggressive"] = "Moderate"
    report_format: Literal["PDF", "HTML", "PDF and HTML", "XML"] = "PDF and HTML"
    llms: list[LLMInput] | None = Field(default=None, max_length=20)


class LLMResponse(LLMInput):
    llm_id: UUID
    connection_status: str


class ProjectResponse(ProjectInput):
    project_id: int
    start_date: datetime
    end_date: datetime
    created_at: datetime
    llms: list[LLMResponse]

    @field_serializer("project_id")
    def serialize_project_id(self, project_id: int) -> str:
        # Decimal strings preserve bigint precision in browser clients.
        return str(project_id)
