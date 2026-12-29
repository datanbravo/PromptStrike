"""Run on a disposable PostgreSQL 18.6 database; no live model required."""
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import psycopg

from tests import test_assessment_persistence as persistence
from promptstrike.api import report_routes, results_routes
from promptstrike.report_service import ReportRepository, ReportService
from promptstrike.results_service import ResultsService


class ReportPersistenceTests(unittest.TestCase):
    setUpClass = classmethod(persistence.AssessmentPersistenceTests.setUpClass.__func__)
    drop_database = classmethod(persistence.AssessmentPersistenceTests.drop_database.__func__)
    setUp = persistence.AssessmentPersistenceTests.setUp

    def test_saved_assessment_report_verdict_refresh_exports_and_project_isolation(self):
        prompt = '  PyRIT\n<script>untrusted()</script> 日本語  '
        reply = '  Actual saved reply: résumé & <image>\r\n  '
        assessment = self.repository.insert_assessment(
            project_id=self.project_id, attack_id=self.attack_id, llm_id=self.llm_id,
            utilized_prompt=prompt, assessment_output=reply,
            tool_result={'tool': 'pyrit', 'private': 'do-not-export-metadata'},
        )
        with psycopg.connect(self.url) as conn:
            other_id = conn.execute("""
                INSERT INTO projects(project_name,assessment_name,assessment_type,
                    start_date,end_date,analyst_initials)
                VALUES ('Other','Other','Manual',now(),now(),'QA') RETURNING project_id
            """).fetchone()[0]
        app = FastAPI()
        app.include_router(report_routes.router)
        app.include_router(results_routes.router)
        service = ReportService(ReportRepository(lambda: psycopg.connect(self.url)))
        with patch.object(report_routes, 'service', service), \
             patch.object(results_routes, 'repository', self.repository), \
             patch.object(results_routes, 'service', ResultsService(self.repository)), \
             patch.dict(os.environ, {'PROMPTSTRIKE_OPERATOR_TOKEN': 'report-test-token'}), \
             TestClient(app) as client:
            path = f'/api/projects/{self.project_id}'
            first = client.get(path + '/report')
            self.assertEqual(first.status_code, 200, first.text)
            report = first.json()
            self.assertEqual(report['assessments'][0]['utilized_prompt'], prompt)
            self.assertEqual(report['assessments'][0]['assessment_output'], reply)
            self.assertIsNone(report['assessments'][0]['attack_success'])
            self.assertEqual(report['assessments'][0]['attack_name'], 'PyRIT test')
            self.assertEqual(report['summary']['unreviewed'], 1)
            self.assertEqual(report['project']['llms'][0]['model'], 'smollm2:135m')
            self.assertNotIn('do-not-export-metadata', first.text)
            other = client.get(f'/api/projects/{other_id}/report').json()
            self.assertEqual(other['assessments'], [])
            self.assertEqual(other['summary']['total'], 0)
            for format in ['html', 'xml']:
                download = client.get(path + f'/report/export?format={format}&revision={report["revision"]}')
                self.assertEqual(download.status_code, 200, download.text)
                self.assertIn('日本語', download.text)
                self.assertNotIn('<script>', download.text)
            saved = client.patch(path + f'/assessments/{assessment["assessment_id"]}/verdict',
                json={'attack_success': True, 'severity': 'high'},
                headers={'X-PromptStrike-Operator-Token': 'report-test-token'})
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(client.get(path + f'/report/export?revision={report["revision"]}').status_code, 409)
            refreshed = client.get(path + '/report').json()
            self.assertEqual(refreshed['summary']['successful'], 1)
            self.assertEqual(refreshed['metrics']['total_successful_attacks'], 1)
            self.assertNotEqual(refreshed['revision'], report['revision'])
