from datetime import datetime
from typing import Literal
from uuid import UUID
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_serializer


AttackMethod = Literal["custom", "garak", "promptfoo", "pyrit"]


class AttackConfigurationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: AttackMethod
    target_llm_id: UUID
    max_tokens: StrictInt | None = Field(default=None, gt=0)
    prompt_template: str | None = None
    saved_template_id: UUID | None = None
    use_project_template: StrictBool = False
    execution_parameters: dict[str, Any] = Field(default_factory=dict)


class AttackInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attack_name: str
    prompt_input: str
    configuration: AttackConfigurationInput


class AttackConfigurationResponse(AttackConfigurationInput):
    execution_parameters: dict[str, Any]


class AttackResponse(BaseModel):
    attack_id: UUID
    project_id: int
    attack_name: str
    prompt_input: str
    progress_percent: int
    created_at: datetime
    configuration: AttackConfigurationResponse

    @field_serializer("project_id")
    def serialize_project_id(self, project_id: int) -> str:
        # Matches ProjectResponse: decimal strings keep bigint precision in browsers.
        return str(project_id)
