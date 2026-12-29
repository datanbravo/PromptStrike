from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .attack import Attack
from .attack_configuration import AttackConfiguration
from .db import get_connection


SELECT_ATTACKS = """
    SELECT
        a.attack_id,
        a.project_id,
        a.attack_name,
        a.prompt_input,
        a.progress_percent,
        a.created_at,
        c.method,
        c.target_llm_id,
        c.max_tokens,
        c.prompt_template_text,
        c.saved_template_id,
        c.use_project_template,
        c.execution_parameters
    FROM attacks a
    JOIN attack_configurations c
        ON c.attack_id = a.attack_id
"""


class AttackRepository:
    """Database operations for attacks and their configurations."""

    def _to_attack(self, row):
        configuration = AttackConfiguration(
            method=row["method"],
            target_llm=str(row["target_llm_id"]),
            max_tokens=row["max_tokens"],
            prompt_template=row["prompt_template_text"],
            saved_template=(
                str(row["saved_template_id"])
                if row["saved_template_id"] else None
            ),
            use_project_template=row["use_project_template"],
            execution_parameters=row["execution_parameters"],
        )

        return Attack(
            row["attack_name"],
            row["project_id"],
            row["prompt_input"],
            configuration,
            attack_id=str(row["attack_id"]),
            progress=row["progress_percent"],
            created_at=row["created_at"],
        )

    def _project_exists(self, cur, project_id):
        cur.execute(
            "SELECT 1 FROM projects WHERE project_id = %s",
            (project_id,)
        )

        return cur.fetchone() is not None

    def create_attack(self, attack: Attack):
        """Persist a new attack and its configuration.

        Returns None when the project does not exist.
        """
        configuration = attack.get_configuration()
        templates = configuration.get_template_inputs()
        project_id = attack.get_project_id()

        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    SELECT 1 FROM projects
                    WHERE project_id = %s
                    FOR KEY SHARE
                    """,
                    (project_id,)
                )

                if cur.fetchone() is None:
                    return None

                cur.execute(
                    """
                    SELECT 1 FROM project_llms
                    WHERE project_id = %s
                      AND llm_id = %s
                    FOR KEY SHARE
                    """,
                    (project_id, configuration.get_target_llm())
                )

                if cur.fetchone() is None:
                    raise ValueError(
                        "Target LLM is not associated with this project"
                    )

                if templates.saved_template is not None:
                    cur.execute(
                        """
                        SELECT 1 FROM prompt_templates
                        WHERE template_id = %s
                          AND (project_id IS NULL OR project_id = %s)
                        """,
                        (templates.saved_template, project_id)
                    )

                    if cur.fetchone() is None:
                        raise ValueError(
                            "Saved template is not available to this project"
                        )

                cur.execute(
                    """
                    INSERT INTO attacks
                        (project_id, attack_name, prompt_input, progress_percent)
                    VALUES (%s, %s, %s, %s)
                    RETURNING attack_id
                    """,
                    (
                        project_id,
                        attack.get_name(),
                        attack.get_prompt_input(),
                        attack.get_progress(),
                    )
                )

                attack_id = cur.fetchone()["attack_id"]

                cur.execute(
                    """
                    INSERT INTO attack_configurations (
                        attack_id,
                        project_id,
                        target_llm_id,
                        method,
                        max_tokens,
                        prompt_template_text,
                        saved_template_id,
                        use_project_template,
                        execution_parameters
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        attack_id,
                        project_id,
                        configuration.get_target_llm(),
                        configuration.get_method(),
                        configuration.get_execution_parameters()["max_tokens"],
                        templates.prompt_template,
                        templates.saved_template,
                        templates.use_project_template,
                        Jsonb({key: value for key, value in configuration.get_execution_parameters().items()
                               if key != "max_tokens"}),
                    )
                )

                cur.execute(
                    SELECT_ATTACKS + " WHERE a.attack_id = %s",
                    (attack_id,)
                )

                return self._to_attack(cur.fetchone())

    def list_attacks(self, project_id: int):
        """Return the project's attacks, or None when the project does not exist."""
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                if not self._project_exists(cur, project_id):
                    return None

                cur.execute(
                    SELECT_ATTACKS + """
                    WHERE a.project_id = %s
                    ORDER BY a.created_at, a.attack_id
                    """,
                    (project_id,)
                )

                return [self._to_attack(row) for row in cur.fetchall()]

    def get_attack(self, project_id: int, attack_id: str):
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    SELECT_ATTACKS + """
                    WHERE a.project_id = %s
                      AND a.attack_id = %s
                    """,
                    (project_id, attack_id)
                )

                row = cur.fetchone()

                return self._to_attack(row) if row else None
