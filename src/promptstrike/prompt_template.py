from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID, uuid4

from .prompt_template_holder import validate_template_metadata


PromptContentValue = str | list[str] | None


def validate_prompt_content(content: dict[str, PromptContentValue]) -> None:
    """Validate the required content and optional template fields."""
    if not isinstance(content, dict):
        raise ValueError('prompt_content must be an object')

    required = {'content'}
    allowed = required | {'template_name', 'payload', 'template_note', 'template_category'}
    missing = required - content.keys()
    extra = content.keys() - allowed
    if missing:
        raise ValueError(f'Missing prompt_content keys: {sorted(missing)}')
    if extra:
        raise ValueError(f'Unexpected prompt_content keys: {sorted(extra)}')

    for key in required | {'template_name'}:
        if key not in content:
            continue
        value = content[key]
        if value is None and key != 'content':
            continue
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'prompt_content.{key} must be a non-empty string')

    for key in ('template_note', 'template_category'):
        validate_template_metadata(content.get(key), key)

    if 'payload' in content:
        payload = content['payload']
        if (not isinstance(payload, list) or not payload or
                any(not isinstance(value, str) or not value.strip() for value in payload)):
            raise ValueError('prompt_content.payload must be a non-empty list of strings')



@dataclass
class PromptTemplate:
    """C8: reusable content and payload rendering """
    content: str
    project_id: int | None
    template_name: str | None = None
    payload: list[str] = field(default_factory=list)
    template_note: str | None = None
    template_category: str | None = field(default=None, kw_only=True)
    template_id: UUID = field(default_factory=uuid4)
    created_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    updated_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    def __post_init__(self) -> None:
        validate_prompt_content(self.prompt_content)

    @property
    def prompt_content(self) -> dict[str, PromptContentValue]:
        """Return prompt fields, omitting absent optional values."""
        result: dict[str, PromptContentValue] = {"content": self.content}
        if self.template_name is not None:
            result["template_name"] = self.template_name
        if self.payload:
            result["payload"] = self.payload
        if self.template_note is not None:
            result["template_note"] = self.template_note
        if self.template_category is not None:
            result["template_category"] = self.template_category
        return result

    def get_content(self) -> str:
        """Fill each {{entrypoint}} with the corresponding stored payload."""
        parts = self.content.split("{{entrypoint}}")
        if len(parts) - 1 != len(self.payload):
            raise ValueError("The number of payloads must match the number of entrypoints")

        result = parts[0]
        for payload, following_text in zip(self.payload, parts[1:]):
            result += payload + following_text
        return result
