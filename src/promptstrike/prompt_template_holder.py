"""C9: template-linked analyst notes """
from uuid import UUID


def validate_template_metadata(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'prompt_content.{field} must be a non-empty string')
    if "\x00" in value:
        raise ValueError(f'prompt_content.{field} cannot contain NUL characters')
    return value


class PromptTemplateHolder:
    def __init__(self, repository=None):
        if repository is None:
            from .api.template_repository import PromptTemplateRepository
            repository = PromptTemplateRepository()
        self.repository = repository

    @staticmethod
    def normalize_note(note: str | None) -> str | None:
        return validate_template_metadata(note, 'template_note')

    def get_template_note(self, template_id: UUID, project_id: int) -> str | None:
        """Return the note, raising LookupError if the template does not exist."""
        template = self.repository.get_template(template_id, project_id)
        if template is None:
            raise LookupError('Template not found')
        return self.normalize_note(template.template_note)

    def get_template_note_associations(self, project_id: int) -> dict[UUID, str | None] | None:
        """Map project template IDs to notes, or return None for a missing project."""
        templates = self.repository.list_templates(project_id)
        if templates is None:
            return None
        return {
            template.template_id: self.normalize_note(template.template_note)
            for template in templates
        }

    def add_note(self, template_id: UUID, project_id: int,
                 template_note: str | None) -> bool:
        """Replace the note or clear it with None."""
        try:
            note = self.normalize_note(template_note)
        except ValueError:
            return False
        return self.repository.update_template_note(template_id, project_id, note)
