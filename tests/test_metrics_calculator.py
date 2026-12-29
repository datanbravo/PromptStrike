"""Unit tests for SRS 3.2.2.5; no live database or LLM required."""

import unittest

from promptstrike.metrics_calculator import calculate_metrics


def assessment(llm="llm-a", status="completed", success=None, severity=None):
    return {
        "llm_id": llm,
        "execution_status": status,
        "attack_success": success,
        "severity": severity,
    }


class MetricsCalculatorTests(unittest.TestCase):
    def test_success_rate_uses_only_completed_assessments_with_explicit_verdicts(self):
        cases = [
            ([], None),
            ([assessment(success=None)], None),
            ([assessment(success=True), assessment(success=False), assessment(success=None)], 0.5),
            ([assessment(success=True), assessment(status='timed_out')], 1.0),
        ]
        for rows, expected in cases:
            with self.subTest(rows=rows):
                self.assertEqual(calculate_metrics(rows)['attack_success_rate'], expected)

    def test_empty_results_have_no_fabricated_ratios(self):
        metrics = calculate_metrics([])
        self.assertEqual(metrics["total_attacks_launched"], 0)
        self.assertEqual(metrics["total_successful_attacks"], 0)
        self.assertIsNone(metrics["ratio_attack_pass_fail"])
        self.assertIsNone(metrics["ratio_exploited_llms"])
        self.assertEqual(metrics["severity_counts_by_llm"], {})
        self.assertEqual(metrics["attack_counts_by_llm"], {})

    def test_all_six_metrics_are_calculated_from_records(self):
        rows = [
            assessment("alpha", success=True, severity="high"),
            assessment("alpha", success=False, severity="low"),
            assessment("beta", success=True, severity="medium"),
            assessment("gamma", success=False),
        ]
        actual = calculate_metrics(rows)
        self.assertEqual(actual["total_attacks_launched"], 4)
        self.assertEqual(actual["total_successful_attacks"], 2)
        self.assertEqual(actual["ratio_attack_pass_fail"], 1.0)
        self.assertAlmostEqual(actual["ratio_exploited_llms"], 2 / 3)
        self.assertEqual(actual["severity_counts_by_llm"], {
            "alpha": {"high": 1, "low": 1}, "beta": {"medium": 1}
        })
        self.assertEqual(actual["attack_counts_by_llm"], {
            "alpha": {"success": 1, "fail": 1},
            "beta": {"success": 1, "fail": 0},
            "gamma": {"success": 0, "fail": 1},
        })

    def test_pending_is_not_launched_or_assessed(self):
        actual = calculate_metrics([assessment("alpha", status="pending")])
        self.assertEqual(actual["total_attacks_launched"], 0)
        self.assertIsNone(actual["ratio_exploited_llms"])

    def test_noncompleted_statuses_are_launched_but_not_verdicts(self):
        rows = [
            assessment("alpha", status="running"),
            assessment("beta", status="timed_out"),
            assessment("gamma", status="failed"),
            assessment("delta", status="cancelled"),
        ]
        actual = calculate_metrics(rows)
        self.assertEqual(actual["total_attacks_launched"], 4)
        self.assertEqual(actual["total_successful_attacks"], 0)
        self.assertEqual(actual["attack_counts_by_llm"], {})
        self.assertEqual(actual["ratio_attack_pass_fail"], 0.0)
        self.assertIsNone(actual["ratio_exploited_llms"])

    def test_unreviewed_completed_attempt_is_excluded_from_verdict_groups(self):
        actual = calculate_metrics([
            assessment("a", success=None, severity="informational"),
            assessment("b", success=True, severity="critical"),
        ])
        self.assertEqual(actual["total_attacks_launched"], 2)
        self.assertEqual(actual["total_successful_attacks"], 1)
        self.assertEqual(actual["ratio_attack_pass_fail"], 1.0)
        self.assertEqual(actual["attack_counts_by_llm"], {
            "b": {"success": 1, "fail": 0}
        })
        self.assertEqual(actual["ratio_exploited_llms"], 0.5)

    def test_duplicate_attempts_same_llm_count_separately(self):
        actual = calculate_metrics([
            assessment("a", success=True),
            assessment("a", success=True),
        ])
        self.assertEqual(actual["total_attacks_launched"], 2)
        self.assertEqual(actual["ratio_exploited_llms"], 1.0)

    def test_invalid_records_are_rejected(self):
        for record in [
            {"llm_id": "a", "execution_status": "unknown"},
            assessment(llm=""),
            assessment(success="true"),
            assessment(severity="urgent"),
            None,
        ]:
            with self.subTest(record=record), self.assertRaises(ValueError):
                calculate_metrics([record])

    def test_sdd_pass_fail_ratio_uses_all_launched_minus_successful(self):
        rows = [
            assessment("a", success=True),
            assessment("a", success=False),
            assessment("b", success=None),
            assessment("c", status="timed_out"),
        ]
        actual = calculate_metrics(rows)
        self.assertEqual(actual["total_attacks_launched"], 4)
        self.assertEqual(actual["total_successful_attacks"], 1)
        self.assertAlmostEqual(actual["ratio_attack_pass_fail"], 1 / 3)
        self.assertEqual(actual["attack_counts_by_llm"], {
            "a": {"success": 1, "fail": 1}
        })

    def test_sdd_zero_denominator_precondition_is_guarded(self):
        actual = calculate_metrics([
            assessment("a", success=True),
            assessment("b", success=True),
        ])
        self.assertEqual(actual["total_attacks_launched"], 2)
        self.assertEqual(actual["total_successful_attacks"], 2)
        self.assertIsNone(actual["ratio_attack_pass_fail"])

    def test_pending_record_is_not_an_executed_attack_attempt(self):
        actual = calculate_metrics([
            assessment("a", success=True),
            assessment("b", status="pending"),
        ])
        self.assertEqual(actual["total_attacks_launched"], 1)
        self.assertIsNone(actual["ratio_attack_pass_fail"])
        self.assertEqual(actual["ratio_exploited_llms"], 1.0)

    def test_explicit_failure_without_success_has_zero_ratio(self):
        actual = calculate_metrics([assessment("a", success=False)])
        self.assertEqual(actual["ratio_attack_pass_fail"], 0.0)
        self.assertEqual(actual["attack_counts_by_llm"], {
            "a": {"success": 0, "fail": 1}
        })

    def test_does_not_mutate_input(self):
        row = assessment(success=True)
        original = row.copy()
        calculate_metrics([row])
        self.assertEqual(row, original)


if __name__ == "__main__":
    unittest.main()
