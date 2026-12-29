import copy
import json
import unittest
from uuid import uuid4
from promptstrike.api.assessment_repository import AssessmentRepository, AssessmentBatchConflict


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self.current = None
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def execute(self, query, args):
        if 'pg_advisory_xact_lock' in query:
            return
        if 'SELECT * FROM assessment_results' in query:
            self.current = [row for (batch_id, _), row in sorted(self.db.items())
                            if batch_id == args[2] and row['project_id'] == args[0]
                            and row['attack_id'] == args[1]]
            return
        if 'INSERT INTO assessment_results' in query:
            project_id, attack_id, llm_id, prompt, response, verdict, severity, status, payload = args
            meta = json.loads(payload)['_promptstrike_import']
            row = dict(assessment_id=uuid4(), project_id=project_id,
                       attack_id=attack_id, llm_id=llm_id,
                       utilized_prompt=prompt, assessment_output=response,
                       attack_success=verdict, severity=severity,
                       execution_status=status, tool_result=json.loads(payload))
            self.db[(meta['batch_id'], meta['index'])] = row
            self.current = row
            return
        raise AssertionError('Unexpected SQL')
    def fetchone(self): return self.current
    def fetchall(self): return self.current


class FakeConnection:
    def __init__(self, db): self.db = db
    def __enter__(self): self.original = copy.deepcopy(self.db); return self
    def __exit__(self, ex_type, ex, tb):
        if ex_type:
            self.db.clear(); self.db.update(self.original)
        return False
    def cursor(self, **kwargs): return FakeCursor(self.db)


class RepositoryValidationTests(unittest.TestCase):
    def setUp(self):
        self.rows = {}
        self.repo = AssessmentRepository(connection_factory=lambda: FakeConnection(self.rows))
        self.ids = {'project_id': 1, 'attack_id': uuid4(), 'llm_id': uuid4(),
                    'utilized_prompt': 'test prompt'}
        self.batch = uuid4()

    def test_reject_unknown_status(self):
        with self.assertRaises(ValueError):
            self.repo.insert_assessment(**self.ids, execution_status='invalid')

    def test_reject_invalid_severity(self):
        with self.assertRaises(ValueError):
            self.repo.insert_assessment(**self.ids, severity='urgent')

    def test_reject_success_for_unfinished_scan(self):
        with self.assertRaises(ValueError):
            self.repo.insert_assessment(**self.ids, execution_status='running', attack_success=True)

    def test_reject_string_verdict(self):
        with self.assertRaises(ValueError):
            self.repo.insert_assessment(**self.ids, attack_success='true')

    def test_atomic_batch_contract_and_retry_is_idempotent(self):
        data = [{**self.ids, 'assessment_output': 'response', 'attack_success': True,
                 'severity': 'high', 'execution_status': 'completed', 'tool_result': {'outcome': 'success'}}]
        args = dict(project_id=1, attack_id=self.ids['attack_id'], llm_id=self.ids['llm_id'],
                    batch_id=self.batch, assessments=data)
        first = self.repo.insert_verified_batch(**args)
        second = self.repo.insert_verified_batch(**args)
        self.assertEqual(first[0]['assessment_id'], second[0]['assessment_id'])
        self.assertEqual(len(self.rows), 1)

    def test_changed_retry_is_rejected(self):
        row = {**self.ids, 'execution_status': 'completed', 'tool_result': {'outcome': 'undetermined'}}
        args = dict(project_id=1, attack_id=self.ids['attack_id'], llm_id=self.ids['llm_id'],
                    batch_id=self.batch, assessments=[row])
        self.repo.insert_verified_batch(**args)
        with self.assertRaises(ValueError):
            self.repo.insert_verified_batch(**{**args, 'assessments': [{**row, 'utilized_prompt': 'changed'}]})
        self.assertEqual(len(self.rows), 1)

    def test_batch_retry_rejects_a_different_llm(self):
        row = {**self.ids, 'assessment_output': 'response',
               'execution_status': 'completed', 'tool_result': {}}
        args = dict(project_id=1, attack_id=self.ids['attack_id'], llm_id=self.ids['llm_id'],
                    batch_id=self.batch, assessments=[row])
        self.repo.insert_verified_batch(**args)
        original = copy.deepcopy(self.rows)
        different_llm = uuid4()
        with self.assertRaises(AssessmentBatchConflict):
            self.repo.insert_verified_batch(**{
                **args, 'llm_id': different_llm,
                'assessments': [{**row, 'llm_id': different_llm}],
            })
        self.assertEqual(self.rows, original)

    def test_identical_retry_preserves_later_analyst_review(self):
        row = {**self.ids, 'assessment_output': 'response', 'attack_success': None,
               'severity': None, 'execution_status': 'completed', 'tool_result': {}}
        args = dict(project_id=1, attack_id=self.ids['attack_id'], llm_id=self.ids['llm_id'],
                    batch_id=self.batch, assessments=[row])
        first = self.repo.insert_verified_batch(**args)
        stored = self.rows[(str(self.batch), 0)]
        stored.update(attack_success=True, severity='high')
        reviewed = copy.deepcopy(self.rows)
        retried = self.repo.insert_verified_batch(**args)
        self.assertEqual(retried[0]['assessment_id'], first[0]['assessment_id'])
        self.assertIs(retried[0]['attack_success'], True)
        self.assertEqual(retried[0]['severity'], 'high')
        self.assertEqual(self.rows, reviewed)

    def test_changed_retry_after_analyst_review_is_rejected(self):
        row = {**self.ids, 'assessment_output': 'response', 'attack_success': None,
               'severity': None, 'execution_status': 'completed', 'tool_result': {}}
        args = dict(project_id=1, attack_id=self.ids['attack_id'], llm_id=self.ids['llm_id'],
                    batch_id=self.batch, assessments=[row])
        self.repo.insert_verified_batch(**args)
        self.rows[(str(self.batch), 0)].update(attack_success=True, severity='high')
        reviewed = copy.deepcopy(self.rows)
        for changes in ({'utilized_prompt': 'changed'}, {'assessment_output': 'changed'},
                        {'attack_success': True}, {'severity': 'high'},
                        {'tool_result': {'changed': True}}):
            with self.subTest(changes=changes), self.assertRaises(AssessmentBatchConflict):
                self.repo.insert_verified_batch(**{
                    **args, 'assessments': [{**row, **changes}],
                })
            self.assertEqual(self.rows, reviewed)

    def test_batch_validation_happens_before_any_insert(self):
        valid = {**self.ids, 'execution_status': 'completed', 'tool_result': {}}
        bad = {**valid, 'attack_success': 'not boolean'}
        with self.assertRaises(ValueError):
            self.repo.insert_verified_batch(project_id=1, attack_id=self.ids['attack_id'],
                                            llm_id=self.ids['llm_id'], batch_id=self.batch,
                                            assessments=[valid, bad])
        self.assertFalse(self.rows)

    def test_batch_identity_includes_the_number_of_rows(self):
        row = {**self.ids, 'execution_status': 'completed', 'tool_result': {}}
        args = dict(project_id=1, attack_id=self.ids['attack_id'], llm_id=self.ids['llm_id'],
                    batch_id=self.batch, assessments=[row, {**row, 'utilized_prompt': 'second'}])
        saved = self.repo.insert_verified_batch(**args)
        for changed in ([row], [*args['assessments'], row]):
            with self.subTest(size=len(changed)), self.assertRaises(ValueError):
                self.repo.insert_verified_batch(**{**args, 'assessments': changed})
        self.assertEqual(len(self.rows), len(saved))

    def test_malformed_rows_are_rejected_before_database_access(self):
        from unittest.mock import Mock
        connect = Mock(side_effect=AssertionError('No DB access for invalid data'))
        repo = AssessmentRepository(connect)
        for fields in ({'utilized_prompt': ' '}, {'utilized_prompt': '\ud800'},
                       {'assessment_output': []}, {'execution_status': []},
                       {'severity': {}}, {'tool_result': {'number': float('nan')}},
                       {'attack_success': True}, {'attack_success': 'false'}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                repo.insert_assessment(**(self.ids | fields))
        connect.assert_not_called()


if __name__ == '__main__': unittest.main()
