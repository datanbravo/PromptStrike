
import json
import importlib
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "src"))

# Keep the existing model import for compatibility with the project test setup.
from promptstrike.prompt_template import PromptTemplate, validate_prompt_content
from promptstrike.prompt_template_manager import PromptTemplateManager


class PromptContentTests(unittest.TestCase):
    def test_valid_content_is_accepted_without_modification(self):
        content = {"template_name": "Example", "content": 'Hello {entrypoint}! "quoted"\n caf\u00e9'}
        original = content.copy()
        validate_prompt_content(content)
        self.assertEqual(content, original)
        validate_prompt_content({**content, "payload": ["Input", "Second"], "template_note": "Review"})
        validate_prompt_content({"content": "Unnamed prompt"})
        validate_prompt_content({"content": "Unnamed prompt", "template_name": None})

    def test_template_name_can_be_omitted(self):
        template = PromptTemplate(content="No placeholders", project_id=1)
        self.assertIsNone(template.template_name)
        self.assertEqual(template.prompt_content, {"content": "No placeholders"})
        self.assertEqual(template.get_content(), "No placeholders")

    def test_template_properties_and_payload_insertion(self):
        content = {"template_name": "Example", "content": "A {{entrypoint}} B {{entrypoint}}",
                   "payload": ["sample", "next"], "template_note": "Review"}
        template = PromptTemplate(
            template_name=content["template_name"],
            content=content["content"],
            payload=content["payload"],
            template_note=content["template_note"],
            project_id=1,
        )
        self.assertEqual((template.template_name, template.content, template.payload, template.template_note),
                         ("Example", content["content"], ["sample", "next"], "Review"))
        self.assertEqual(template.get_content(), "A sample B next")
        self.assertEqual(template.content, content["content"])

    def test_payload_can_be_omitted_until_rendering(self):
        template = PromptTemplate(template_name="Example", content="No placeholders", project_id=1)
        validate_prompt_content(template.prompt_content)
        self.assertEqual(template.payload, [])
        self.assertEqual(template.get_content(), "No placeholders")
        template.content = "A {{entrypoint}} B {{entrypoint}}"
        with self.assertRaises(ValueError):
            template.get_content()

    def test_note_and_category_are_independent_optional_strings(self):
        for note in (None, " Review\n "):
            for category in (None, " Custom "):
                with self.subTest(note=note, category=category):
                    template = PromptTemplate("A {{entrypoint}}", 1, payload=["one\ntwo"],
                                              template_note=note, template_category=category)
                    expected = {"content": "A {{entrypoint}}", "payload": ["one\ntwo"]}
                    if note is not None:
                        expected["template_note"] = note
                    if category is not None:
                        expected["template_category"] = category
                    self.assertEqual((template.template_note, template.template_category), (note, category))
                    self.assertEqual(template.prompt_content, expected)
                    self.assertEqual(template.get_content(), "A one\ntwo")

    def test_invalid_metadata_is_rejected(self):
        for field in ("template_note", "template_category"):
            for value in ("", " \n", [], 12, False, {"note": "old format"}):
                with self.subTest(field=field, value=value):
                    with self.assertRaises(ValueError):
                        PromptTemplate("plain", 1, **{field: value})
                    with self.assertRaises(ValueError):
                        validate_prompt_content({"content": "plain", field: value})

    def test_invalid_content_is_rejected(self):
        for content in (None, "text", [], {}, {"content": ""},
                        {"template_name": "Example"}, {"template_name": " ", "content": "text"},
                        {"template_name": "Example", "content": "  "},
                        {"template_name": "Example", "content": None},
                        {"template_name": "Example", "content": 12},
                        {"template_name": "Example", "content": "text", "payload": []},
                        {"template_name": "Example", "content": "text", "payload": [" "]},
                        {"template_name": "Example", "content": "text", "payload": "text"},
                        {"template_name": "Example", "content": "text", "payloads": ["old"]},
                        {"template_name": "Example", "content": "text", "other": "no"}):
            with self.subTest(content=content), self.assertRaises(ValueError):
                validate_prompt_content(content)


class PromptTemplateRepositoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import psycopg
            from psycopg import sql
            from psycopg.conninfo import make_conninfo
            from dotenv import load_dotenv
        except ModuleNotFoundError as exc:
            raise unittest.SkipTest(f"PostgreSQL integration dependency unavailable: {exc.name}") from exc

        load_dotenv(ROOT / ".env")
        url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
        if not url:
            raise unittest.SkipTest("Set TEST_DATABASE_URL or DATABASE_URL for PostgreSQL integration tests")
        cls.psycopg, cls.sql = psycopg, sql
        cls.admin_url = url
        cls.database = "template_test_" + uuid4().hex
        with psycopg.connect(url, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(cls.database)))
        cls.addClassCleanup(cls.drop_database)
        cls.url = make_conninfo(url, dbname=cls.database)
        with psycopg.connect(cls.url, autocommit=True) as connection:
            connection.execute((ROOT.parent / "schema.sql").read_text(), prepare=False)

        module = importlib.import_module("promptstrike.api.template_repository")
        # Redirect only connection acquisition; all SQL runs against PostgreSQL.
        connection_patch = patch.object(
            module, "get_connection", side_effect=lambda: psycopg.connect(cls.url)
        )
        connection_patch.start()
        cls.addClassCleanup(connection_patch.stop)
        cls.repository_class = module.PromptTemplateRepository

    @classmethod
    def drop_database(cls):
        with cls.psycopg.connect(cls.admin_url, autocommit=True) as connection:
            connection.execute(cls.sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                cls.sql.Identifier(cls.database)))

    def setUp(self):
        with self.psycopg.connect(self.url) as connection:
            connection.execute("TRUNCATE projects CASCADE")
        self.repository = self.repository_class()
        self.content = {"template_name": "Example", "content": 'Hello {{entrypoint}}! "quoted"\n caf\u00e9 {{entrypoint}}',
                        "payload": ["sample", "second"]}

    def project(self):
        with self.psycopg.connect(self.url) as connection:
            return connection.execute(
                """INSERT INTO projects (
                    project_name, assessment_name, assessment_type,
                    start_date, end_date, analyst_initials
                ) VALUES ('Template test', 'Repository check', 'Manual', now(), now(), 'QA')
                RETURNING project_id"""
            ).fetchone()[0]

    def test_create_get_and_list_persist_template(self):
        project_id = self.project()
        created = self.repository.add_template(project_id, **self.content)
        self.assertEqual(created.project_id, project_id)
        self.assertEqual(created.prompt_content, self.content)
        self.assertEqual(created.template_name, "Example")
        self.assertEqual(created.get_content(),
                         'Hello sample! "quoted"\n caf\u00e9 second')
        self.assertIsNotNone(created.created_at)
        self.assertIsNotNone(created.updated_at)
        self.assertEqual(self.repository.get_template(created.template_id, project_id), created)
        self.assertEqual(self.repository.list_templates(project_id), [created])
        with self.psycopg.connect(self.url) as connection:
            stored = connection.execute(
                "SELECT template_name, prompt_content, payload, template_note FROM prompt_templates WHERE template_id = %s",
                (created.template_id,),
            ).fetchone()
        self.assertEqual(stored, ("Example", self.content["content"],
                                  json.dumps(self.content["payload"]), None))

    def test_update_replaces_content_and_preserves_identity(self):
        project_id = self.project()
        created = self.repository.add_template(project_id, **self.content)
        content = {
            "template_name": "Updated",
            "content": "Updated {{entrypoint}} then {{entrypoint}}",
            "payload": ["first", "second"],
        }
        updated = self.repository.update_template(created.template_id, project_id, **content)
        self.assertEqual(updated.template_id, created.template_id)
        self.assertEqual(updated.project_id, project_id)
        self.assertEqual(updated.created_at, created.created_at)
        self.assertGreater(updated.updated_at, created.updated_at)
        self.assertEqual(updated.prompt_content, content)
        self.assertEqual(updated.get_content(), "Updated first then second")
        self.assertEqual(self.repository.get_template(created.template_id, project_id), updated)

    def test_optional_payload_and_template_note_use_separate_columns(self):
        project_id = self.project()
        created = self.repository.add_template(
            project_id, template_name="Plain", content="No entrypoint", template_note="Review"
        )
        self.assertEqual(created.payload, [])
        self.assertEqual(created.template_note, "Review")
        self.assertEqual(created.get_content(), "No entrypoint")
        with self.psycopg.connect(self.url) as connection:
            stored = connection.execute(
                "SELECT payload, template_note FROM prompt_templates WHERE template_id = %s",
                (created.template_id,),
            ).fetchone()
        self.assertIsNone(stored[0])
        self.assertEqual(stored[1], "Review")

        updated = self.repository.update_template(
            created.template_id, project_id, template_name="Plain", content="Still plain"
        )
        self.assertEqual((updated.payload, updated.template_note), ([], None))

    def test_metadata_round_trip_update_and_clear(self):
        project_id = self.project()
        note = '{"category":"literal note"}'
        created = self.repository.add_template(project_id, **self.content,
                                               template_note=note, template_category=" Custom ")
        self.assertEqual((created.template_note, created.template_category), (note, " Custom "))
        self.assertEqual(self.repository.list_templates(project_id), [created])
        with self.psycopg.connect(self.url) as connection:
            stored = connection.execute(
                "SELECT template_note, template_category FROM prompt_templates WHERE template_id=%s",
                (created.template_id,),
            ).fetchone()
        self.assertEqual(stored, (note, " Custom "))
        for note, category in ((None, "Category only"), (" Note\n", None), (None, None)):
            with self.subTest(note=note, category=category):
                updated = self.repository.update_template(
                    created.template_id, project_id, **self.content,
                    template_note=note, template_category=category)
                self.assertEqual((updated.template_note, updated.template_category), (note, category))
                self.assertEqual(updated.created_at, created.created_at)
                self.assertEqual(self.repository.get_template(created.template_id, project_id), updated)

    def test_legacy_database_notes_preserve_text(self):
        project_id = self.project()
        for text in (' old café\n ', 'null', '[1]', '{"other":"text"}', 'broken {json'):
            with self.subTest(text=text):
                with self.psycopg.connect(self.url) as connection:
                    template_id = connection.execute(
                        "INSERT INTO prompt_templates(project_id,prompt_content,template_note) VALUES (%s,%s,%s) RETURNING template_id",
                        (project_id, "plain", text),
                    ).fetchone()[0]
                template = self.repository.get_template(template_id, project_id)
                self.assertEqual(template.template_note, text)
                self.assertIsNone(template.template_category)
                with self.psycopg.connect(self.url) as connection:
                    self.assertEqual(connection.execute(
                        "SELECT template_note FROM prompt_templates WHERE template_id=%s", (template_id,),
                    ).fetchone()[0], text)

    def test_invalid_metadata_does_not_write(self):
        project_id = self.project()
        created = self.repository.add_template(project_id, **self.content,
                                               template_category="Custom")
        for note in ({"category": " "}, {"note": 5}, {"extra": "value"}):
            with self.subTest(note=note):
                with self.assertRaises(ValueError):
                    self.repository.add_template(project_id, **self.content, template_note=note)
                with self.assertRaises(ValueError):
                    self.repository.update_template(created.template_id, project_id,
                                                    **self.content, template_note=note)
        self.assertEqual(self.repository.list_templates(project_id), [created])

    def test_template_name_can_be_omitted_and_cleared(self):
        project_id = self.project()
        created = self.repository.add_template(project_id, content="Plain prompt")
        self.assertIsNone(created.template_name)
        self.assertEqual(created.prompt_content, {"content": "Plain prompt"})
        with self.psycopg.connect(self.url) as connection:
            stored_name = connection.execute(
                "SELECT template_name FROM prompt_templates WHERE template_id = %s",
                (created.template_id,),
            ).fetchone()[0]
        self.assertIsNone(stored_name)

        named = self.repository.update_template(
            created.template_id, project_id, content="Plain prompt", template_name="Named"
        )
        self.assertEqual(named.template_name, "Named")
        unnamed = self.repository.update_template(
            created.template_id, project_id, content="Plain prompt"
        )
        self.assertIsNone(unnamed.template_name)

    def test_delete_removes_template(self):
        project_id = self.project()
        created = self.repository.add_template(project_id, **self.content)
        self.assertTrue(self.repository.delete_template(created.template_id, project_id))
        self.assertIsNone(self.repository.get_template(created.template_id, project_id))
        self.assertEqual(self.repository.list_templates(project_id), [])
        self.assertFalse(self.repository.delete_template(created.template_id, project_id))

    def test_missing_projects_and_templates(self):
        project_id = self.project()
        missing_project, missing_template = 9223372036854775807, uuid4()
        self.assertEqual(self.repository.list_templates(project_id), [])
        self.assertIsNone(self.repository.list_templates(missing_project))
        self.assertIsNone(self.repository.get_template(missing_template, project_id))
        self.assertIsNone(self.repository.update_template(missing_template, project_id, **self.content))
        self.assertFalse(self.repository.delete_template(missing_template, project_id))
        with self.assertRaises(self.psycopg.errors.ForeignKeyViolation):
            self.repository.add_template(missing_project, **self.content)
        self.assertEqual(self.repository.list_templates(project_id), [])

    def test_templates_are_scoped_to_their_project(self):
        project_id, other = self.project(), self.project()
        created = self.repository.add_template(project_id, **self.content)
        self.assertIsNone(self.repository.get_template(created.template_id, other))
        self.assertIsNone(self.repository.update_template(
            created.template_id, other, template_name="Changed", content="Changed"
        ))
        self.assertFalse(self.repository.delete_template(created.template_id, other))
        self.assertEqual(self.repository.list_templates(other), [])
        self.assertEqual(self.repository.get_template(created.template_id, project_id), created)

    def test_invalid_content_does_not_write(self):
        project_id = self.project()
        created = self.repository.add_template(project_id, **self.content)
        for template_name, content in ((" ", "text"), ("Example", " "),
                                       ("Example", 12), (None, " ")):
            with self.subTest(template_name=template_name, content=content):
                with self.assertRaises(ValueError):
                    self.repository.add_template(project_id, content, template_name)
                with self.assertRaises(ValueError):
                    self.repository.update_template(created.template_id, project_id, content, template_name)
        self.assertEqual(self.repository.list_templates(project_id), [created])

    def test_project_delete_cascades_to_template_with_note(self):
        project_id = self.project()
        template = self.repository.add_template(project_id, **self.content, template_note="Analyst note")
        with self.psycopg.connect(self.url) as connection:
            connection.execute("DELETE FROM projects WHERE project_id = %s", (project_id,))
        self.assertIsNone(self.repository.get_template(template.template_id, project_id))

    def test_holder_note_updates_preserve_content_and_project_isolation(self):
        project_id, other = self.project(), self.project()
        manager = PromptTemplateManager(self.repository)
        created = manager.add_template(project_id, **self.content, template_note="Original", template_category="Custom")
        self.assertFalse(manager.add_note(created.template_id, other, "Wrong project"))
        self.assertFalse(manager.add_note(uuid4(), project_id, "Missing template"))
        self.assertFalse(manager.add_note(created.template_id, project_id, {"note": " "}))
        self.assertEqual(self.repository.get_template(created.template_id, project_id), created)
        for note in (" Updated\n", None):
            with self.subTest(note=note):
                self.assertTrue(manager.add_note(created.template_id, project_id, note))
                updated = self.repository.get_template(created.template_id, project_id)
                self.assertEqual(updated.template_note, note)
                self.assertEqual(updated.template_category, "Custom")
                self.assertEqual(updated.content, created.content)
                self.assertEqual(updated.payload, created.payload)
                self.assertEqual(updated.template_name, created.template_name)
                self.assertEqual(updated.created_at, created.created_at)
                self.assertEqual(updated.get_content(), created.get_content())

    def test_manager_delete_requires_confirmation_and_matching_project(self):
        project_id, other = self.project(), self.project()
        manager = PromptTemplateManager(self.repository)
        created = manager.add_template(project_id, **self.content)
        self.assertFalse(manager.delete_template(created.template_id, project_id))
        self.assertFalse(manager.delete_template(created.template_id, other, confirmed=True))
        self.assertEqual(manager.get_template(created.template_id, project_id), created)
        self.assertTrue(manager.delete_template(created.template_id, project_id, confirmed=True))
        self.assertIsNone(manager.get_template(created.template_id, project_id))


if __name__ == "__main__":
    unittest.main()
