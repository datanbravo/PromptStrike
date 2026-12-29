"""Project archive round trip on a disposable PostgreSQL 18.6 database."""

import unittest
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4
from xml.etree import ElementTree as ET

from fastapi import FastAPI
from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.errors import CheckViolation

from promptstrike.api import project_routes
from tests import test_assessment_persistence as persistence


class ProjectXmlPersistenceTests(unittest.TestCase):
    setUpClass = classmethod(persistence.AssessmentPersistenceTests.setUpClass.__func__)
    drop_database = classmethod(persistence.AssessmentPersistenceTests.drop_database.__func__)
    setUp = persistence.AssessmentPersistenceTests.setUp

    def test_import_accepts_twenty_models_and_rejects_twenty_one_without_writes(self):
        self.repository.insert_assessment(
            project_id=self.project_id, attack_id=self.attack_id, llm_id=self.llm_id,
            utilized_prompt="Saved prompt", assessment_output="Saved response",
        )
        tables = ("projects", "llm_connections", "project_llms", "attacks",
                  "attack_configurations", "assessment_results")

        def counts():
            with psycopg.connect(self.url) as conn:
                return {table: conn.execute(sql.SQL("SELECT count(*) FROM {}").format(
                    sql.Identifier(table))).fetchone()[0] for table in tables}

        app = FastAPI()
        app.include_router(project_routes.router)
        with patch('promptstrike.api.project_repository.get_connection', lambda: psycopg.connect(self.url)), TestClient(app) as client:
            exported = client.get(f'/api/projects/{self.project_id}/export-xml')
            self.assertEqual(exported.status_code, 200, exported.text)
            original = ET.fromstring(exported.content)
            for model_count, status in ((20, 201), (21, 400)):
                with self.subTest(model_count=model_count):
                    root = deepcopy(original)
                    models = root.find('llms')
                    for index in range(1, model_count):
                        model = deepcopy(models[0])
                        model.find('llm_id').text = str(uuid4())
                        model.find('name').text = f'Model {index}'
                        model.find('model').text = f'fixture-{index}'
                        models.append(model)
                    before = counts()
                    response = client.post('/api/projects/import-xml', content=ET.tostring(root),
                                           headers={'Content-Type': 'application/xml'})
                    self.assertEqual(response.status_code, status)
                    if status == 201:
                        self.assertEqual(len(response.json()['llms']), 20)
                        imported_id = response.json()['project_id']
                        self.assertEqual(len(client.get(f'/api/projects/{imported_id}').json()['llms']), 20)
                    else:
                        self.assertEqual(response.json()['detail'], 'A project can contain at most 20 LLM entries')
                        self.assertEqual(counts(), before)

    def test_export_and_import_remap_project_models_and_archived_assessments(self):
        evidence = self.repository.insert_assessment(
            project_id=self.project_id, attack_id=self.attack_id, llm_id=self.llm_id,
            utilized_prompt='  Saved prompt with Unicode 世界\r\n', assessment_output='  Saved response & text  ',
            attack_success=False, severity='low', tool_result={'private': 'not-exported'},
        )
        with psycopg.connect(self.url) as conn:
            conn.execute("UPDATE llm_connections SET connection_status='connected', api_key_secret_ref='fixture' WHERE llm_id=%s",
                         (self.llm_id,))

        app = FastAPI()
        app.include_router(project_routes.router)
        with patch('promptstrike.api.project_repository.get_connection', lambda: psycopg.connect(self.url)), TestClient(app) as client:
            exported = client.get(f'/api/projects/{self.project_id}/export-xml')
            self.assertEqual(exported.status_code, 200, exported.text)
            self.assertNotIn('not-exported', exported.text)
            headers = {'Content-Type': 'application/xml'}
            malformed = ET.fromstring(exported.content)
            malformed.find('assessments/assessment/llm_id').text = str(self.attack_id)
            rejected = client.post('/api/projects/import-xml', content=ET.tostring(malformed), headers=headers)
            self.assertEqual(rejected.status_code, 400, rejected.text)
            self.assertEqual(len(client.get('/api/projects').json()), 1)

            repository = project_routes.manager.repository
            attach = repository._attach_new_llm

            def fail_after_write(*args):
                attach(*args)
                raise CheckViolation('Simulated failure after inserting the project and LLM')

            with patch.object(repository, '_attach_new_llm', side_effect=fail_after_write):
                failed = client.post('/api/projects/import-xml', content=exported.content, headers=headers)
            self.assertEqual(failed.status_code, 400, failed.text)
            self.assertEqual(len(client.get('/api/projects').json()), 1)
            with psycopg.connect(self.url) as conn:
                self.assertEqual(conn.execute('SELECT count(*) FROM llm_connections').fetchone()[0], 1)

            imported = client.post('/api/projects/import-xml', content=exported.content, headers=headers)
            self.assertEqual(imported.status_code, 201, imported.text)
            project = imported.json()
            new_id = int(project['project_id'])
            self.assertNotEqual(new_id, self.project_id)
            self.assertEqual(project['project_name'], 'Results test')
            self.assertEqual(project['llms'][0]['connection_status'], 'unknown')
            self.assertNotEqual(project['llms'][0]['llm_id'], str(self.llm_id))

            reexported = client.get(f'/api/projects/{new_id}/export-xml')
            root = ET.fromstring(reexported.content)
            self.assertEqual(root.findtext('attacks/attack/attack_name'), 'PyRIT test')
            self.assertEqual(root.findtext('llms/llm/connection_url'), 'http://127.0.0.1:11434/v1')

        restored, = self.repository.list_assessments(new_id)
        self.assertNotEqual(restored['assessment_id'], evidence['assessment_id'])
        self.assertNotEqual(restored['attack_id'], self.attack_id)
        self.assertEqual(str(restored['llm_id']), project['llms'][0]['llm_id'])
        for key in ('utilized_prompt', 'assessment_output', 'attack_success', 'severity', 'execution_status', 'assessed_at'):
            self.assertEqual(restored[key], evidence[key])
        with psycopg.connect(self.url) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM attack_configurations WHERE project_id=%s', (new_id,)).fetchone()[0], 0)
            self.assertIsNone(conn.execute('SELECT api_key_secret_ref FROM llm_connections WHERE llm_id=%s', (restored['llm_id'],)).fetchone()[0])
