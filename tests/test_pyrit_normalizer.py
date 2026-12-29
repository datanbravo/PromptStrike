import unittest
from uuid import uuid4
from promptstrike.pyrit_normalizer import normalize_pyrit_attack


class NormalizeTests(unittest.TestCase):
    def normalize(self, row):
        return normalize_pyrit_attack(row, project_id=5, attack_id=uuid4(), llm_id=uuid4())

    def test_success_requires_captured_response(self):
        row = self.normalize({'outcome': 'success', 'utilized_prompt': 'sent prompt', 'assessment_output': 'response'})
        self.assertIs(row['attack_success'], True)
        self.assertEqual(row['assessment_output'], 'response')

    def test_missing_real_prompt_is_error(self):
        with self.assertRaises(ValueError): self.normalize({'outcome': 'success', 'objective': 'not a prompt'})

    def test_success_without_response_is_rejected(self):
        with self.assertRaises(ValueError): self.normalize({'outcome': 'success', 'utilized_prompt': 'p'})

    def test_undetermined_is_not_failure(self):
        self.assertIsNone(self.normalize({'outcome': 'undetermined', 'utilized_prompt': 'p'})['attack_success'])

    def test_error_status(self):
        row = self.normalize({'outcome': 'error', 'utilized_prompt': 'p'})
        self.assertEqual(row['execution_status'], 'failed')


    def test_invalid_severity_shape_is_rejected_without_type_error(self):
        with self.assertRaises(ValueError):
            self.normalize({'outcome': 'error', 'utilized_prompt': 'p', 'severity': []})

    def test_oversized_project_id_is_rejected(self):
        with self.assertRaises(ValueError):
            normalize_pyrit_attack({'outcome': 'error', 'utilized_prompt': 'p'},
                                   project_id=2**63, attack_id=uuid4(), llm_id=uuid4())


if __name__ == '__main__': unittest.main()
