"""Stage 3C export tests use only local fixtures and temporary checkout roots."""
from contextlib import redirect_stderr, redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from stig_coordinator.cli import main
from stig_coordinator.demo import WORKSPACE, publish_demo, render_demo
from stig_coordinator.validation import InvalidInput

INPUTS = (
    "stig_coordinator/data/control-registry.json", "stig_coordinator/data/qemu-arm64-hvf-v1.json",
    "tests/fixtures/cj-pr81-scoped-evidence.json", "examples/stage-3b1/registrations.json",
    "examples/stage-3b1/environments.json", "examples/stage-3b1/unsigned-policy.json",
    "examples/stage-3b3b/unprovisioned-manifest.json",
)


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORKSPACE)))
        for name in INPUTS:
            destination = self.workspace / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(WORKSPACE / name, destination)
        self.enterContext(patch("stig_coordinator.execution.preflight.subprocess.Popen",
                                side_effect=AssertionError("Demo must never spawn inventory or workers")))

    def test_repeatable_bytes_and_checked_in_summary(self):
        expected = render_demo(self.workspace)
        self.assertEqual(expected, render_demo(WORKSPACE))
        self.assertEqual(expected["summary.md"], (WORKSPACE / "examples/stage-3c/summary.md").read_bytes())
        for name in ("first", "second"):
            root = self.workspace / publish_demo(name, self.workspace)
            self.assertEqual(root.stat().st_mode & 0o777, 0o700)
            self.assertEqual({path.name: path.read_bytes() for path in root.iterdir()}, expected)
            self.assertTrue(all(path.stat().st_mode & 0o777 == 0o600 for path in root.iterdir()))

    def test_all_controls_outcomes_completeness_and_reviews(self):
        reports = render_demo(self.workspace)
        matrix = json.loads(reports["control-matrix.json"])
        controls = matrix["controls"]
        csv_rows = list(csv.DictReader(StringIO(reports["control-matrix.csv"].decode())))
        plan = json.loads(reports["execution-plan.json"])
        self.assertEqual(len({row["control_id"] for row in controls}), 42)
        self.assertEqual([row["control_id"] for row in controls], [row["control_id"] for row in csv_rows])
        self.assertEqual([row["control_id"] for row in controls], [row["control_id"] for row in plan["controls"]])
        self.assertEqual(sum(row["machine"]["outcome"] is None for row in controls), 38)
        passes = [row for row in controls if row["machine"]["outcome"] == "PASS"]
        self.assertEqual([row["control_id"] for row in passes], ["V-222585", "V-222604", "V-222609", "V-222612"])
        self.assertTrue(all(row["machine"]["evidence_completeness"] == "insufficient" for row in passes))
        self.assertTrue(all(row["review"]["status"] == "Not Reviewed" for row in controls))
        self.assertEqual(plan["executable_check_count"], 0)
        self.assertEqual(plan["checks"][0]["decision"]["reason"], "approval_verification_unavailable")
        verification = json.loads(reports["receipt-validation.json"])
        self.assertTrue(verification["receipt_structure_valid"])
        self.assertEqual(verification["missing_artifacts"], ["junit", "source_snapshot"])
        readiness = json.loads(reports["vm-readiness.json"])
        self.assertEqual(readiness["readiness"], "blocked")
        self.assertEqual(readiness["host"], {"inspection": "not_run"})
        self.assertFalse(readiness["execution_authorized"])

    def test_contributor_text_paths_and_raw_receipt_are_excluded(self):
        path = self.workspace / INPUTS[0]
        registry = json.loads(path.read_text())
        registry["controls"][0]["check_procedure"] = "credential=synthetic-confidential"
        path.write_text(json.dumps(registry))
        reports = render_demo(self.workspace)
        for contents in reports.values():
            self.assertNotIn(b"synthetic-confidential", contents)
            self.assertNotIn(b"/opt/homebrew", contents)
            self.assertNotIn(b"/Users/", contents)
            self.assertNotIn(b"tested_source_files", contents)
        self.assertNotIn("original-receipt.json", reports)
        self.assertNotIn("proposed_launch", json.loads(reports["vm-readiness.json"]))

    def test_unsafe_destination_and_duplicate_are_rejected(self):
        for name in ("../output", "/tmp/report", "sub/path", ".", "a.csv"):
            with self.subTest(name=name), self.assertRaises(InvalidInput):
                publish_demo(name, self.workspace)
        result = self.workspace / publish_demo("review", self.workspace)
        original = (result / "summary.md").read_bytes()
        with self.assertRaises(InvalidInput):
            publish_demo("review", self.workspace)
        self.assertEqual((result / "summary.md").read_bytes(), original)
        (result.parent / "link").symlink_to(result, target_is_directory=True)
        with self.assertRaises(InvalidInput):
            publish_demo("link", self.workspace)

    def test_symlinked_output_root_cannot_write_to_production(self):
        production = self.workspace / "output"
        production.mkdir(mode=0o700)
        (self.workspace / "demo-output").symlink_to(production, target_is_directory=True)
        with self.assertRaises(OSError):
            publish_demo("review", self.workspace)
        self.assertEqual(list(production.iterdir()), [])

    def test_fixture_demo_rejects_custom_registry_instead_of_ignoring_it(self):
        custom = self.workspace / "alternate-registry.json"
        shutil.copyfile(self.workspace / INPUTS[0], custom)
        for registry in (custom, self.workspace / "missing-registry.json"):
            with self.subTest(registry=registry):
                with patch("stig_coordinator.cli.publish_demo", side_effect=AssertionError("Unexpected demo export")):
                    with redirect_stdout(StringIO()) as stdout, redirect_stderr(StringIO()) as stderr:
                        code = main(["--registry", str(registry), "demo", "--output", "wrong-mapping"])
                self.assertEqual(code, 2)
                self.assertEqual(stdout.getvalue(), "")
                self.assertIn("custom --registry is not supported", stderr.getvalue())

    def test_cli_independent_from_absent_and_existing_production_records(self):
        with patch("stig_coordinator.cli.publish_demo", side_effect=lambda name: publish_demo(name, self.workspace)):
            with redirect_stdout(StringIO()) as stdout:
                self.assertEqual(main(["demo", "--output", "clean"]), 0)
            self.assertEqual(json.loads(stdout.getvalue())["demo_directory"], "demo-output/clean")
            production = self.workspace / "output"
            self.assertFalse(production.exists())
            records = ("admission/ledger.sqlite3", "evidence/existing.json", "audit/record.json", "review/decision.json")
            for name in records:
                path = production / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(name)
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(main(["demo", "--output", "review"]), 0)
                self.assertEqual(main(["demo", "--output", "review"]), 2)
            self.assertEqual(sorted(str(path.relative_to(production)) for path in production.rglob("*") if path.is_file()),
                             sorted(records))
            for name in records:
                self.assertEqual((production / name).read_text(), name)
