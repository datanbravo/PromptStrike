import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from dotenv import load_dotenv
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

ROOT = Path(__file__).resolve().parents[1]
TABLES = ("projects", "llm_connections", "project_llms", "prompt_templates",
          "attacks", "attack_configurations",
          "assessment_results", "project_results", "project_reports")
TEMPLATE_COLUMNS = ("template_name", "payload", "template_note", "template_category")
SPLIT_VERSION = "004_split_template_note_category"
MIGRATION_VERSIONS = {
    "001_project_srs",
    "002_addcol_promptemplate",
    "003_project_endpoints",
    SPLIT_VERSION,
}


@pytest.fixture
def database():
    load_dotenv(ROOT / ".env")
    admin = os.environ.get("TEST_DATABASE_URL") or os.environ["DATABASE_URL"]
    name = "ps_migration_" + uuid4().hex
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield make_conninfo(admin, dbname=name)
    finally:
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def initialize(url, path):
    with psycopg.connect(url) as connection:
        connection.execute(path.read_text(), prepare=False)


def migrate(url):
    return subprocess.run(
        [sys.executable, "-m", "promptstrike.migrate"], cwd=ROOT,
        env={**os.environ, "DATABASE_URL": url, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True, text=True, timeout=30,
    )


def snapshot(connection):
    return {table: [row[0] for row in connection.execute(
        sql.SQL("SELECT to_jsonb(t) FROM {} t").format(sql.Identifier(table))
    ).fetchall()] for table in TABLES}


def assert_template_schema(connection):
    assert connection.execute("SELECT to_regclass('public.prompt_template_notes')").fetchone()[0] is None
    columns = set(connection.execute("""SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_schema='public' AND table_name='prompt_templates'
          AND column_name = ANY(%s)""", (list(TEMPLATE_COLUMNS),)).fetchall())
    assert columns == {(name, "text", "YES") for name in TEMPLATE_COLUMNS}


def test_legacy_migration_preserves_other_teams_records_and_repeats_as_noop(database):
    initialize(database, ROOT / "tests/fixtures/legacy_schema.sql")
    with psycopg.connect(database) as connection:
        projects = [connection.execute("""INSERT INTO projects(project_name,assessment_name,
            assessment_type,start_date,end_date,analyst_initials)
            VALUES (%s,'Assessment','Manual','2026-10-15T09:00Z','2026-10-16T09:00Z','QA')
            RETURNING project_id""", (name,)).fetchone()[0] for name in ("First", "Second")]
        first, second = projects
        llm = connection.execute("""INSERT INTO llm_connections(name,provider,model,connection_url,
            api_key_secret_ref) VALUES ('Local','Local','model','http://localhost','test-reference')
            RETURNING llm_id""").fetchone()[0]
        for project in projects:
            connection.execute("INSERT INTO project_llms(project_id,llm_id) VALUES (%s,%s)", (project, llm))
        template = connection.execute("INSERT INTO prompt_templates(project_id,prompt_content) VALUES (%s,'prompt') RETURNING template_id", (first,)).fetchone()[0]
        connection.execute("INSERT INTO prompt_template_notes(template_id,note_text) VALUES (%s,'note')", (template,))
        connection.execute("INSERT INTO prompt_templates(prompt_content) VALUES ('global template')")
        attack = connection.execute("INSERT INTO attacks(project_id,attack_name,prompt_input) VALUES (%s,'Attack','prompt') RETURNING attack_id", (first,)).fetchone()[0]
        connection.execute("""INSERT INTO attack_configurations(attack_id,project_id,target_llm_id,method,saved_template_id)
            VALUES (%s,%s,%s,'custom',%s)""", (attack, first, llm, template))
        connection.execute("""INSERT INTO assessment_results(project_id,attack_id,llm_id,utilized_prompt,
            assessment_output,attack_success,severity) VALUES (%s,%s,%s,'prompt','response',false,'low')""", (first, attack, llm))
        connection.execute("INSERT INTO project_results(project_id,total_attacks_launched) VALUES (%s,1)", (first,))
        connection.execute("INSERT INTO project_reports(project_id,export_format,file_path) VALUES (%s,'html','test.html')", (first,))
        before = snapshot(connection)
    result = migrate(database)
    assert result.returncode == 0, result.stdout + result.stderr
    with psycopg.connect(database) as connection:
        mapping = {str(old): new for old, new in connection.execute("SELECT legacy_project_id,project_id FROM project_id_migration_map")}
        after = snapshot(connection)
        for table, records in before.items():
            for record in records:
                if record.get("project_id") is not None:
                    record["project_id"] = mapping[record["project_id"]]
            for record in after[table]:
                if table == "projects":
                    assert record.pop("description") is None
                if table == "prompt_templates":
                    for column in TEMPLATE_COLUMNS:
                        expected = "note" if column == "template_note" and record["template_id"] == str(template) else None
                        assert record.pop(column) == expected
            assert sorted(json.dumps(row, sort_keys=True) for row in records) == sorted(
                json.dumps(row, sort_keys=True) for row in after[table]
            )
        assert_template_schema(connection)
        assert {row[0] for row in connection.execute("SELECT version FROM schema_migrations")} == MIGRATION_VERSIONS
        added_template = connection.execute("""INSERT INTO prompt_templates
            (project_id, template_name, prompt_content, payload, template_note)
            VALUES (%s, 'Named', 'Prompt {{entrypoint}}', '["sample"]', 'Template note')
            RETURNING template_id""", (mapping[str(second)],)).fetchone()[0]
        expected_template = ("Named", "Prompt {{entrypoint}}", '["sample"]', "Template note")
        assert connection.execute("""SELECT template_name, prompt_content, payload, template_note
            FROM prompt_templates WHERE template_id=%s""", (added_template,)).fetchone() == expected_template
        for table in TABLES:
            types = connection.execute("""SELECT data_type FROM information_schema.columns
                WHERE table_schema='public' AND table_name=%s AND column_name='project_id'""", (table,)).fetchall()
            assert types in ([], [("bigint",)])
        new_id = connection.execute("""INSERT INTO projects(project_name,assessment_name,assessment_type,
            start_date,end_date,analyst_initials) VALUES ('New','Assessment','Manual',now(),now(),'QA')
            RETURNING project_id""").fetchone()[0]
        assert new_id > max(mapping.values())
    result = migrate(database)
    assert result.returncode == 0 and "Already applied" in result.stdout
    with psycopg.connect(database) as connection:
        assert_template_schema(connection)
        assert {row[0] for row in connection.execute("SELECT version FROM schema_migrations")} == MIGRATION_VERSIONS
        assert connection.execute("""SELECT template_name, prompt_content, payload, template_note
            FROM prompt_templates WHERE template_id=%s""", (added_template,)).fetchone() == expected_template
        connection.execute("DELETE FROM projects WHERE project_id=%s", (mapping[str(first)],))
    with psycopg.connect(database) as connection:
        assert connection.execute("SELECT count(*) FROM assessment_results").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM attack_configurations").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM llm_connections WHERE llm_id=%s", (llm,)).fetchone()[0] == 1
        assert connection.execute("SELECT project_id FROM project_llms").fetchone()[0] == mapping[str(second)]
        assert connection.execute("SELECT prompt_content FROM prompt_templates").fetchone()[0] == "global template"


def test_incomplete_legacy_metadata_rolls_back_entire_migration(database):
    initialize(database, ROOT / "tests/fixtures/legacy_schema.sql")
    with psycopg.connect(database) as connection:
        connection.execute("INSERT INTO projects(project_name,start_date,analyst_initials) VALUES ('Incomplete',now(),'QA')")
    result = migrate(database)
    assert result.returncode != 0
    assert "Fill assessment_name, assessment_type, and end_date" in result.stderr
    with psycopg.connect(database) as connection:
        assert connection.execute("SELECT pg_typeof(project_id)::text FROM projects").fetchone()[0] == "uuid"
        assert connection.execute("SELECT to_regclass('project_id_migration_map')").fetchone()[0] is None
        assert connection.execute("SELECT to_regclass('schema_migrations')").fetchone()[0] is None


def initialize_through_002(database):
    initialize(database, ROOT / "tests/fixtures/legacy_schema.sql")
    migrations = ROOT / "src/promptstrike/migrations"
    with psycopg.connect(database) as connection:
        connection.execute("""CREATE TABLE schema_migrations (
            version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
        for version in ("001_project_srs", "002_addcol_promptemplate"):
            connection.execute((migrations / f"{version}.sql").read_text(), prepare=False)
            connection.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (version,))



def test_split_template_metadata_from_002(database):
    initialize_through_002(database)
    with psycopg.connect(database) as connection:
        # A note can itself look like metadata. A second run must not decode it again.
        literal_note = '{"category":"literal note"}'
        # Stored metadata, old table note, expected note, expected category.
        cases = [
            (json.dumps({"note": "  Review\n", "category": " Custom "}), None, "  Review\n", " Custom "),
            (json.dumps({"note": literal_note}), None, literal_note, None),
            ('{"category":"Custom"}', "  Older note\n", "  Older note\n", "Custom"),
            ('{"note":"first","note":"last"}', "Older note", "last", None),
            ('{"category":"Custom"}', "\t\n\u00a0", None, "Custom"),
            ("\t\n", "  Restore me\n", "  Restore me\n", None),
            ("\u00a0\t", None, None, None),
            ("{}", None, None, None),
            (None, None, None, None),
        ]
        for raw in ('  plain\n', '{broken', 'null', '"quoted"', '["note"]',
                    '{"note":"keep","extra":1}', '{"category":null}', '{"note":2}',
                    '{"note":"ok","category":"  "}', json.dumps({"note": "\u00a0\t"})):
            cases.append((raw, None, raw, None))
        expected = set()
        for raw, legacy_note, note, category in cases:
            identity = connection.execute("""INSERT INTO prompt_templates
                (prompt_content, template_note, created_at, updated_at)
                VALUES ('prompt', %s, '2025-01-01T00:00Z', '2025-02-01T00:00Z')
                RETURNING template_id, created_at, updated_at""", (raw,)).fetchone()
            if legacy_note is not None:
                connection.execute("INSERT INTO prompt_template_notes(template_id, note_text) VALUES (%s, %s)",
                                   (identity[0], legacy_note))
            expected.add((*identity, note, category))

    for message in ("Applied", "Already applied"):
        result = migrate(database)
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"{message}: {SPLIT_VERSION}" in result.stdout.splitlines()
        with psycopg.connect(database) as connection:
            assert_template_schema(connection)
            assert set(connection.execute("""SELECT template_id, created_at, updated_at,
                template_note, template_category FROM prompt_templates""")) == expected


def test_migrated_template_keeps_metadata_and_multiline_prompt_after_edit(database, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from promptstrike.api.template_routes import router
    from promptstrike.prompt_template_manager import PromptTemplateManager

    initialize_through_002(database)
    note, category = " Review\n ", " Custom "
    payloads = ["first\nsecond", " third "]
    content = "A {{entrypoint}}\nB {{entrypoint}}"
    expected_prompt = "A first\nsecond\nB  third "
    with psycopg.connect(database) as connection:
        project = connection.execute("""INSERT INTO projects
            (project_name, assessment_name, assessment_type, start_date, end_date, analyst_initials)
            VALUES ('Upgrade', 'Template edit', 'Manual', now(), now(), 'QA')
            RETURNING project_id""").fetchone()[0]
        identity = connection.execute("""INSERT INTO prompt_templates
            (project_id, template_name, prompt_content, payload, template_note)
            VALUES (%s, 'Before edit', %s, %s, %s) RETURNING template_id""",
            (project, content, json.dumps(payloads), json.dumps({"note": note, "category": category}))).fetchone()[0]

    result = migrate(database)
    assert result.returncode == 0, result.stdout + result.stderr
    monkeypatch.setenv("DATABASE_URL", database)
    manager = PromptTemplateManager()
    assert manager.get_template(identity, project).get_content() == expected_prompt
    app = FastAPI()
    app.include_router(router)
    route = f"/api/projects/{project}/templates/{identity}"
    with TestClient(app) as client:
        response = client.get(route)
        assert response.status_code == 200, response.text
        fields = response.json()["prompt_content"]
        assert fields["template_note"] == note and fields["template_category"] == category
        fields["template_name"] = "After edit"
        response = client.put(route, json={"prompt_content": fields})
        assert response.status_code == 200, response.text
        assert client.get(route).json()["prompt_content"] == fields

    reopened = manager.get_template(identity, project)
    assert reopened.template_name == "After edit"
    assert (reopened.template_note, reopened.template_category) == (note, category)
    assert reopened.payload == payloads
    assert reopened.get_content() == expected_prompt


def test_fresh_schema_migration_is_noop(database):
    initialize(database, ROOT / "schema.sql")
    with psycopg.connect(database) as connection:
        assert_template_schema(connection)
        assert {row[0] for row in connection.execute("SELECT version FROM schema_migrations")} == MIGRATION_VERSIONS
        # Fresh databases store this JSON-looking string as literal note text.
        note = '{"category":"literal note"}'
        template = connection.execute("""INSERT INTO prompt_templates
            (template_name, prompt_content, payload, template_note, template_category)
            VALUES ('Fresh', 'Content', '["value"]', %s, 'Custom')
            RETURNING template_id""", (note,)).fetchone()[0]
        expected_template = ("Fresh", "Content", '["value"]', note, "Custom")
    for _ in range(2):
        result = migrate(database)
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"Already applied: {SPLIT_VERSION}" in result.stdout.splitlines()
        with psycopg.connect(database) as connection:
            assert_template_schema(connection)
            assert {row[0] for row in connection.execute("SELECT version FROM schema_migrations")} == MIGRATION_VERSIONS
            assert connection.execute("""SELECT template_name, prompt_content, payload, template_note,
                template_category FROM prompt_templates WHERE template_id=%s""", (template,)).fetchone() == expected_template
            assert connection.execute("SELECT count(*) FROM projects").fetchone()[0] == 0
