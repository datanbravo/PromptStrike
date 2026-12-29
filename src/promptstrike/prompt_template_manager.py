"""C10: reusable template collection operations"""
from uuid import UUID

from .prompt_template import validate_prompt_content
from .prompt_template_holder import PromptTemplateHolder


class PromptTemplateManager:
    def __init__(self, repository=None):
        if repository is None:
            from .api.template_repository import PromptTemplateRepository
            repository = PromptTemplateRepository()
        self.repository = repository
        self.holder = PromptTemplateHolder(repository)

    def _validated_fields(self, content, template_name, payload, template_note, template_category):
        if payload is not None and not isinstance(payload, list):
            raise ValueError("payload must be a list of strings or None")
        fields = {"content": content, "template_name": template_name,
                  "template_note": template_note, "template_category": template_category}
        # An omitted or empty payload retains the repository's existing behavior.
        if payload:
            fields["payload"] = payload
        validate_prompt_content(fields)
        if content.count("{{entrypoint}}") != len(payload or []):
            raise ValueError("The number of payloads must match the number of entrypoints")
        fields["payload"] = payload
        return fields

    def add_template(self, project_id: int, content: str,
                     template_name: str | None = None, payload: list[str] | None = None,
                     template_note: str | None = None, template_category: str | None = None):
        fields = self._validated_fields(content, template_name, payload, template_note, template_category)
        # Content and notes are persisted together in one repository operation.
        return self.repository.add_template(project_id, **fields)

    def list_templates(self, project_id: int):
        return self.repository.list_templates(project_id)

    def get_template(self, template_id: UUID, project_id: int):
        return self.repository.get_template(template_id, project_id)

    def update_template(self, template_id: UUID, project_id: int, content: str,
                        template_name: str | None = None, payload: list[str] | None = None,
                        template_note: str | None = None, template_category: str | None = None):
        fields = self._validated_fields(content, template_name, payload, template_note, template_category)
        return self.repository.update_template(template_id, project_id, **fields)

    def delete_template(self, template_id: UUID, project_id: int,
                        confirmed: bool = False) -> bool:
        """Delete only after the application confirms the analyst's decision."""
        if confirmed is not True:
            return False
        return self.repository.delete_template(template_id, project_id)

    def get_template_note(self, template_id: UUID, project_id: int) -> str | None:
        return self.holder.get_template_note(template_id, project_id)

    def add_note(self, template_id: UUID, project_id: int,
                 template_note: str | None) -> bool:
        return self.holder.add_note(template_id, project_id, template_note)
