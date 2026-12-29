from psycopg.rows import dict_row

from .db import get_connection
from .project_information_holder import ProjectInformationHolder
from .project_xml import RESULT_FIELDS


class ProjectRepository:
    """Database operations for projects and associated LLMs."""

    def _with_llms(self, cur, project):
        if project is None:
            return None

        cur.execute(
            """
            SELECT
                l.llm_id,
                l.name,
                l.provider,
                l.model,
                l.connection_url,
                l.connection_status
            FROM project_llms pl
            JOIN llm_connections l
                ON pl.llm_id = l.llm_id
            WHERE pl.project_id = %s
            ORDER BY pl.added_at, l.llm_id
            """,
            (project["project_id"],)
        )

        return {
            **project,
            "llms": cur.fetchall()
        }

    def _attach_new_llm(self, cur, project_id, llm):
        cur.execute(
            """
            INSERT INTO llm_connections
                (name, provider, model, connection_url)
            VALUES (%s, %s, %s, %s)
            RETURNING llm_id
            """,
            (
                llm["name"],
                llm["provider"],
                llm["model"],
                llm["connection_url"],
            )
        )

        llm_id = cur.fetchone()["llm_id"]

        cur.execute(
            """
            INSERT INTO project_llms (project_id, llm_id)
            VALUES (%s, %s)
            """,
            (project_id, llm_id)
        )

        return llm_id

    def _sync_llms(self, cur, project_id, llms):
        """
        Set the project's complete LLM list.

        Existing LLM IDs must already belong to this project.
        New entries without IDs are inserted.
        Omitted associations are removed.

        Unlinked connection records are retained because other
        subsystems may reference them.
        """

        desired_ids = []

        for llm in llms:
            llm_id = llm["llm_id"]

            if llm_id is None:
                llm_id = self._attach_new_llm(cur, project_id, llm)
            else:
                cur.execute(
                    """
                    SELECT
                        l.name,
                        l.provider,
                        l.model,
                        l.connection_url
                    FROM llm_connections l
                    JOIN project_llms pl
                        ON pl.llm_id = l.llm_id
                    WHERE pl.project_id = %s
                      AND l.llm_id = %s
                    FOR UPDATE OF l
                    """,
                    (project_id, llm_id)
                )

                existing = cur.fetchone()

                if existing is None:
                    raise ValueError(
                        "LLM does not belong to this project"
                    )

                changed = any(
                    existing[field] != llm[field]
                    for field in (
                        "name",
                        "provider",
                        "model",
                        "connection_url",
                    )
                )

                if changed:
                    cur.execute(
                        """
                        SELECT COUNT(*) AS total
                        FROM project_llms
                        WHERE llm_id = %s
                        """,
                        (llm_id,)
                    )

                    if cur.fetchone()["total"] > 1:
                        raise ValueError(
                            "Shared LLM connections cannot be edited here"
                        )

                    cur.execute(
                        """
                        UPDATE llm_connections
                        SET name = %s,
                            provider = %s,
                            model = %s,
                            connection_url = %s,
                            connection_status = 'unknown',
                            last_checked_at = NULL
                        WHERE llm_id = %s
                        """,
                        (
                            llm["name"],
                            llm["provider"],
                            llm["model"],
                            llm["connection_url"],
                            llm_id,
                        )
                    )

            desired_ids.append(llm_id)

        # Remove project links no longer included in the form.
        # Other FK relationships may restrict unlinking.
        if desired_ids:
            cur.execute(
                """
                DELETE FROM project_llms
                WHERE project_id = %s
                  AND NOT (llm_id = ANY(%s::uuid[]))
                """,
                (project_id, desired_ids)
            )
        else:
            cur.execute(
                """
                DELETE FROM project_llms
                WHERE project_id = %s
                """,
                (project_id,)
            )

    def _insert_project(self, cur, project):
        cur.execute(
            """
            INSERT INTO projects (
                project_name,
                assessment_name,
                assessment_type,
                description,
                start_date,
                end_date,
                analyst_initials,
                target_environment,
                risk_level,
                attack_mode,
                report_format
            )
            VALUES (%s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                project.project_name,
                project.assessment_name,
                project.assessment_type,
                project.description,
                project.start_date,
                project.end_date,
                project.analyst_initials,
                project.target_environment,
                project.risk_level,
                project.attack_mode,
                project.report_format,
            )
        )

        return cur.fetchone()

    def create_project(self, project: ProjectInformationHolder, llms=None):
        with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            created = self._insert_project(cur, project)
            if llms:
                self._sync_llms(cur, created["project_id"], llms)
            return self._with_llms(cur, created)

    def read_archive(self, project_id):
        with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cur.execute("SELECT * FROM projects WHERE project_id = %s", (project_id,))
            project = self._with_llms(cur, cur.fetchone())
            if project is None:
                return None
            cur.execute("""
                SELECT attack_id, llm_id, utilized_prompt, assessment_output, attack_success,
                       severity, execution_status, assessed_at
                FROM assessment_results
                WHERE project_id = %s
                  AND COALESCE(tool_result->>'input_mode', '') <> 'pyrit_execution'
                ORDER BY assessed_at, assessment_id
            """, (project_id,))
            assessments = cur.fetchall()
            cur.execute("""
                SELECT attack_id, attack_name, prompt_input FROM attacks
                WHERE project_id = %s AND attack_id = ANY(%s::uuid[])
                ORDER BY created_at, attack_id
            """, (project_id, list({row["attack_id"] for row in assessments})))
            return project, cur.fetchall(), assessments

    def import_archive(self, project, llms, attacks, assessments):
        with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            created = self._insert_project(cur, project)
            project_id = created["project_id"]
            model_ids = {
                archive_id: self._attach_new_llm(cur, project_id, model)
                for archive_id, model in llms.items()
            }
            attack_ids = {}
            for archive_id, attack in attacks.items():
                # Historical evidence has an attack identity without runnable settings.
                cur.execute("""
                    INSERT INTO attacks (project_id, attack_name, prompt_input)
                    VALUES (%s, %s, %s) RETURNING attack_id
                """, (project_id, attack["attack_name"], attack["prompt_input"]))
                attack_ids[archive_id] = cur.fetchone()["attack_id"]
            if assessments:
                cur.executemany("""
                    INSERT INTO assessment_results
                        (project_id, attack_id, llm_id, utilized_prompt, assessment_output,
                         attack_success, severity, execution_status, assessed_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, [
                    (project_id, attack_ids[row["attack_id"]], model_ids[row["llm_id"]],
                     *(row[key] for key in RESULT_FIELDS[2:]))
                    for row in assessments
                ])
            return self._with_llms(cur, created)

    def list_projects(self):
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    SELECT *
                    FROM projects
                    ORDER BY created_at DESC
                    """
                )

                rows = cur.fetchall()

                return [
                    self._with_llms(cur, project)
                    for project in rows
                ]

    def get_project(self, project_id: int):
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    SELECT *
                    FROM projects
                    WHERE project_id = %s
                    """,
                    (project_id,)
                )

                project = cur.fetchone()

                return self._with_llms(cur, project)

    def update_project(
        self,
        project_id: int,
        project: ProjectInformationHolder,
        llms=None
    ):
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    UPDATE projects
                    SET project_name = %s,
                        assessment_name = %s,
                        assessment_type = %s,
                        description = %s,
                        start_date = %s,
                        end_date = %s,
                        analyst_initials = %s,
                        target_environment = %s,
                        risk_level = %s,
                        attack_mode = %s,
                        report_format = %s
                    WHERE project_id = %s
                    RETURNING *
                    """,
                    (
                        project.project_name,
                        project.assessment_name,
                        project.assessment_type,
                        project.description,
                        project.start_date,
                        project.end_date,
                        project.analyst_initials,
                        project.target_environment,
                        project.risk_level,
                        project.attack_mode,
                        project.report_format,
                        project_id,
                    )
                )

                updated = cur.fetchone()

                if updated is None:
                    return None

                if llms is not None:
                    self._sync_llms(cur, project_id, llms)

                return self._with_llms(cur, updated)

    def delete_project(self, project_id: int):
        with get_connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    DELETE FROM projects
                    WHERE project_id = %s
                    RETURNING project_id
                    """,
                    (project_id,)
                )

                return cur.fetchone() is not None
