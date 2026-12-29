import unittest
from unittest.mock import Mock, patch
from uuid import uuid4
from fastapi import HTTPException
from promptstrike.api import results_routes

class ResultRoutesTests(unittest.TestCase):
    def test_missing_project_returns_404(self):
        with patch.object(results_routes, 'service') as service:
            service.get_project_results.return_value = None
            with self.assertRaises(HTTPException) as context:
                results_routes.get_project_results(999)
            self.assertEqual(context.exception.status_code, 404)
    def test_verdict_refreshes_metrics(self):
        with patch.object(results_routes, 'repository') as repo, patch.object(results_routes, 'service') as service:
            repo.project_exists.return_value = True
            repo.set_verdict.return_value = {'assessment_id': uuid4(), 'attack_success': False}
            output = results_routes.update_verdict(1, uuid4(), results_routes.VerdictInput(attack_success=False))
            self.assertIs(output['attack_success'], False)
            service.refresh_saved_metrics.assert_called_once_with(1)
if __name__ == '__main__': unittest.main()
