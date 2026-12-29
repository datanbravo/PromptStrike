
import os
from types import SimpleNamespace

import psycopg

from promptstrike.api.attack_repository import AttackRepository
import promptstrike.api.promptfoo_result_repository as repository_module
from promptstrike.api.promptfoo_result_repository import PromptfooResultRepository


PROJECT_ID = 3
PARENT_ID = "e806acc6-5c38-406a-ae50-4c10a402f09a"
TEST_INDEX = 99998


class FailingCursor:
    def __init__(self, cursor):
        self.cursor = cursor

    def execute(self, query, params=None):
        if "INSERT INTO assessment_results" in query:
            raise psycopg.errors.CheckViolation(
                "Simulated assessment insertion failure"
            )
        return self.cursor.execute(query, params)

    def __getattr__(self, name):
        return getattr(self.cursor, name)

    def __enter__(self):
        self.cursor.__enter__()
        return self

    def __exit__(self, *args):
        return self.cursor.__exit__(*args)


class FailingConnection:
    def __init__(self, connection):
        self.connection = connection

    def cursor(self, *args, **kwargs):
        return FailingCursor(
            self.connection.cursor(*args, **kwargs)
        )

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def __enter__(self):
        self.connection.__enter__()
        return self

    def __exit__(self, *args):
        return self.connection.__exit__(*args)


parent = AttackRepository().get_attack(PROJECT_ID, PARENT_ID)
assert parent is not None

target = SimpleNamespace(
    llm_id=parent.get_configuration().get_target_llm()
)

original_get_connection = repository_module.get_connection


def failing_connection():
    return FailingConnection(
        psycopg.connect(os.environ["DATABASE_URL"])
    )


repository_module.get_connection = failing_connection

try:
    try:
        PromptfooResultRepository().save_evaluation(
            parent_attack=parent,
            target=target,
            index=TEST_INDEX,
            evaluation={
                "prompt": "Rollback verification prompt",
                "response": "Rollback verification response",
                "status": "completed",
                "plugin_id": "policy",
                "assertion_passed": False,
                "score": 0.0,
                "grading": {},
                "token_usage": {},
                "error": None,
            },
        )
    except psycopg.errors.CheckViolation:
        print("Expected assessment insertion failure.")
    else:
        raise AssertionError("Expected a database failure")
finally:
    repository_module.get_connection = original_get_connection


with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(*)
            FROM attack_configurations
            WHERE project_id = %s
              AND execution_parameters->>'parent_attack_id' = %s
              AND execution_parameters->>'generated_test_index' = %s
            """,
            (PROJECT_ID, PARENT_ID, str(TEST_INDEX)),
        )
        count = cur.fetchone()[0]

assert count == 0, f"Orphaned records found: {count}"

print("PASS: Transaction rolled back successfully.")
