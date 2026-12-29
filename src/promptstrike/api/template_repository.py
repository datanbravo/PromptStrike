import json
from uuid import UUID
from psycopg.rows import dict_row
from .db import get_connection
from promptstrike.prompt_template import PromptTemplate
from promptstrike.prompt_template_holder import PromptTemplateHolder



class PromptTemplateRepository:
    """Project-scoped CRUD using the template's separate SQL columns."""

    @staticmethod
    def _to_template(row) -> PromptTemplate | None:
        if row is None:
            return None
        return PromptTemplate(
            template_name=row['template_name'],
            content=row['prompt_content'],
            payload=json.loads(row['payload']) if row['payload'] is not None else [],
            template_note=row['template_note'],
            template_category=row['template_category'],
            project_id=row['project_id'],
            template_id=row['template_id'],
            created_at=row['created_at'],
            updated_at=row['updated_at'],
        )

    def add_template(self, project_id: int, content: str,
                     template_name: str | None = None, payload: list[str] | None = None,
                     template_note: str | None = None, template_category: str | None = None):
        template = PromptTemplate(
            content=content, project_id=project_id, template_name=template_name,
            payload=[] if payload is None else payload, template_note=template_note,
            template_category=template_category,
        )
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute('''
                    INSERT INTO prompt_templates
                        (project_id, template_name, prompt_content, payload, template_note, template_category)
                    VALUES (%s, %s, %s, %s, %s, %s) RETURNING *
                ''', (project_id, template.template_name, template.content,
                      json.dumps(template.payload) if payload is not None else None,
                      template.template_note, template.template_category))
                return self._to_template(cur.fetchone())

    def list_templates(self, project_id: int):
        """Return None for a missing project, otherwise its templates."""
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute('SELECT 1 FROM projects WHERE project_id = %s', (project_id,))
                if cur.fetchone() is None:
                    return None
                cur.execute('''
                    SELECT * FROM prompt_templates WHERE project_id = %s
                    ORDER BY created_at DESC, template_id
                ''', (project_id,))
                return [self._to_template(row) for row in cur.fetchall()]

    def get_template(self, template_id: UUID, project_id: int):
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute('''
                    SELECT * FROM prompt_templates
                    WHERE template_id = %s AND project_id = %s
                ''', (template_id, project_id))
                return self._to_template(cur.fetchone())

    def update_template(self, template_id: UUID, project_id: int, content: str,
                        template_name: str | None = None, payload: list[str] | None = None,
                        template_note: str | None = None, template_category: str | None = None):
        template = PromptTemplate(
            content=content, project_id=project_id, template_name=template_name,
            payload=[] if payload is None else payload, template_note=template_note,
            template_category=template_category,
        )
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute('''
                    UPDATE prompt_templates
                    SET template_name = %s, prompt_content = %s, payload = %s,
                        template_note = %s, template_category = %s, updated_at = now()
                    WHERE template_id = %s AND project_id = %s RETURNING *
                ''', (template.template_name, template.content,
                      json.dumps(template.payload) if payload is not None else None,
                      template.template_note, template.template_category,
                      template_id, project_id))
                return self._to_template(cur.fetchone())

    def update_template_note(self, template_id: UUID, project_id: int,
                             template_note: str | None) -> bool:
        note = PromptTemplateHolder.normalize_note(template_note)
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute('''
                    UPDATE prompt_templates
                    SET template_note = %s, updated_at = now()
                    WHERE template_id = %s AND project_id = %s RETURNING template_id
                ''', (note, template_id, project_id))
                return cur.fetchone() is not None

    def delete_template(self, template_id: UUID, project_id: int) -> bool:
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute('''
                    DELETE FROM prompt_templates
                    WHERE template_id = %s AND project_id = %s RETURNING template_id
                ''', (template_id, project_id))
                return cur.fetchone() is not None
