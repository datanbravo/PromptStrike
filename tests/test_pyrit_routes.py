import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from promptstrike.api import pyrit_routes
from promptstrike.pyrit_config import PyritModelProfile


class PyritRoutesTests(unittest.TestCase):
    def setUp(self):
        self.attack_id = uuid4()
        self.llm_id = uuid4()
        class AttackConfig:
            def get_target_llm(inner): return str(self.llm_id)
        self.attack_config = AttackConfig()

    def test_scan_is_not_fabricated_assessment(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = PyritModelProfile(self.llm_id, "smollm2", "ollama", "http://localhost:11434", Path(tmp))
            with patch.object(pyrit_routes, 'checked_attack', return_value=self.attack_config), \
                 patch.object(pyrit_routes, 'registered_llm', return_value={'llm_id': self.llm_id}), \
                 patch.object(pyrit_routes, 'select_pyrit_model_profile', return_value=profile), \
                 patch.object(pyrit_routes, 'runner') as runner, \
                 patch.object(pyrit_routes, 'assessments') as assessments:
                runner.run.return_value.scenario_result_id = uuid4()
                actual = pyrit_routes.run_scan(2, self.attack_id, pyrit_routes.PyritRunInput())
                self.assertEqual(actual['scan_status'], 'completed')
                self.assertEqual(actual['assessment_status'], 'awaiting_verified_import')
                assessments.insert_verified_batch.assert_not_called()

    def test_scan_rejects_missing_profile(self):
        with patch.object(pyrit_routes, 'checked_attack', return_value=self.attack_config), \
             patch.object(pyrit_routes, 'registered_llm', return_value={'llm_id': self.llm_id}), \
             patch.object(pyrit_routes, 'select_pyrit_model_profile', side_effect=RuntimeError("No backend")):
            from fastapi import HTTPException
            with self.assertRaises(HTTPException) as ctx:
                pyrit_routes.run_scan(2, self.attack_id, pyrit_routes.PyritRunInput())
            self.assertEqual(ctx.exception.status_code, 503)

    def test_import_is_atomic_batch_contract_not_individual_inserts(self):
        row = {'outcome': 'failure', 'utilized_prompt': 'p', 'assessment_output': 'text'}
        with patch.object(pyrit_routes, 'checked_attack', return_value=self.attack_config), \
             patch.object(pyrit_routes, 'registered_llm', return_value={'llm_id': self.llm_id}), \
             patch.object(pyrit_routes, 'assessments') as assessments, \
             patch.object(pyrit_routes, 'results') as results:
            assessments.insert_verified_batch.return_value = [{'assessment_id': uuid4()}]
            batch_id = uuid4()
            output = pyrit_routes.import_verified_results(2, self.attack_id,
                pyrit_routes.PyritImportInput(batch_id=batch_id, attacks=[row]))
            self.assertEqual(output['imported'], 1)
            self.assertEqual(output['batch_id'], str(batch_id))
            assessments.insert_verified_batch.assert_called_once()
            results.refresh_saved_metrics.assert_called_once_with(2)


if __name__ == '__main__': unittest.main()
