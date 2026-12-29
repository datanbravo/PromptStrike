import unittest
from unittest.mock import Mock
from promptstrike.results_service import ResultsService

class ServiceTests(unittest.TestCase):
    def test_missing_project(self):
        repo = Mock(project_exists=Mock(return_value=False))
        self.assertIsNone(ResultsService(repo).get_project_results(5))
        repo.list_assessments.assert_not_called()
    def test_empty_project_returns_zero_metrics(self):
        repo = Mock(project_exists=Mock(return_value=True), list_assessments=Mock(return_value=[]))
        result = ResultsService(repo).get_project_results(5)
        self.assertEqual(result['metrics']['total_attacks_launched'], 0)
        self.assertEqual(result['assessments'], [])
if __name__ == '__main__': unittest.main()
