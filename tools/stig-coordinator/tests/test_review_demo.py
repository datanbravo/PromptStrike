"""Seven-control review tests use inert inputs and no production stores."""
from contextlib import redirect_stderr, redirect_stdout
import csv
import hashlib
import io
import json
import unittest
from unittest.mock import patch

from stig_coordinator.cli import main
from stig_coordinator.demo import publish_demo_artifacts
from stig_coordinator.review_demo import render_review
from stig_coordinator.validation import InvalidInput, load_json
import test_evidence_integration as shared


class ReviewDemoTests(unittest.TestCase):
    def setUp(self):
        fixture = shared.IntegrationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture._write()
        self.fixture = fixture
        source = shared.WORK / "examples/seven-control-review/mash-reported.json"
        self.claims = load_json(source)
        self.claims_path = fixture.root / "claims.json"
        self.save_claims()

    def save_claims(self):
        self.claims_path.write_text(json.dumps(self.claims))

    def render(self, **artifacts):
        return render_review(self.fixture.registry, self.fixture.receipt_path, self.claims_path, **artifacts)

    def test_report_is_deterministic_and_preserves_the_registry_and_review(self):
        options = {"junit_path": self.fixture.xml, "source_snapshot": self.fixture.snapshot}
        files = self.render(**options)
        self.assertEqual(files, self.render(**options))
        report = json.loads(files["control-matrix.json"])
        self.assertEqual(report["status_counts"], {
            "no_machine_result": 35, "reported_only": 3, "supporting_artifacts_reconciled": 4,
        })
        self.assertEqual([row["control_id"] for row in report["controls"]],
                         [control.control_id for control in self.fixture.registry.controls])
        self.assertTrue(all(row["review"]["status"] == "Not Reviewed" and
                            row["approved_runner_check_ids"] == [] for row in report["controls"]))
        csv_rows = list(csv.DictReader(io.StringIO(files["control-matrix.csv"].decode())))
        self.assertEqual(len(csv_rows), 42)
        mash = [row for row in csv_rows if row["control_id"] in {"V-222554", "V-222601", "V-222602"}]
        self.assertTrue(all(row["reported_machine_outcome"] == "PASS" and
                            row["machine_evidence_completeness"] == "insufficient" and
                            "original_browser_results" in row["missing_artifacts"] for row in mash))
        self.assertEqual(report["source_provenance"], "unverified")
        self.assertEqual(report["machine_outcome_counts"], {
            "PASS": 7, "FAIL": 0, "ERROR": 0, "SKIPPED": 0,
        })
        self.assertEqual(report["review_status_counts"]["Not Reviewed"], 42)
        status = json.loads(files["status-summary.json"])
        self.assertEqual(status["machine_outcomes"], report["machine_outcome_counts"])
        self.assertEqual(status["no_machine_result"], 35)
        self.assertFalse(status["findings_automatically_derived_from_machine_results"])
        index = json.loads(files["evidence-index.json"])
        self.assertEqual(index["scope"], "offline_contributor_review")
        self.assertEqual(len(index["control_evidence"]), 7)
        self.assertEqual({entry["path"] for entry in index["artifacts"]},
                         set(files) - {"evidence-index.json"})
        for item in index["artifacts"]:
            self.assertEqual(item["sha256"], hashlib.sha256(files[item["path"]]).hexdigest())
            self.assertEqual(item["size"], len(files[item["path"]]))

    def test_outcome_summary_includes_fail_error_and_skipped_without_reviewer_mutation(self):
        for row, value in zip(self.claims["controls"], ("FAIL", "ERROR", "SKIPPED")):
            row["outcome"] = value
        self.save_claims()
        files = self.render()
        report = json.loads(files["control-matrix.json"])
        self.assertEqual(report["machine_outcome_counts"], {
            "PASS": 4, "FAIL": 1, "ERROR": 1, "SKIPPED": 1,
        })
        self.assertEqual(report["review_status_counts"]["Not Reviewed"], 42)
        self.assertEqual(json.loads(files["status-summary.json"])["no_machine_result"], 35)
        self.assertIn(b"| 4 | 1 | 1 | 1 | 35 |", files["summary.md"])

    def test_omitted_support_keeps_reported_classification(self):
        report = json.loads(self.render()["control-matrix.json"])
        self.assertEqual(report["status_counts"], {"no_machine_result": 35, "reported_only": 7})
        self.assertEqual(report["artifact_integrity"]["source_snapshot"]["status"], "not_supplied")

    def test_browser_artifact_hash_match_does_not_reconcile_cases(self):
        path = self.fixture.root / "opaque.bin"
        payload = b"opaque bytes for digest unit test"
        path.write_bytes(payload)
        files = self.render(browser_artifact=path, browser_sha256=hashlib.sha256(payload).hexdigest())
        report = json.loads(files["control-matrix.json"])
        self.assertEqual(report["browser_artifact"]["integrity"], "digest_matched")
        self.assertEqual(report["browser_artifact"]["case_reconciliation"], "pending")
        mash = [row for row in report["controls"] if row.get("contributor") == "Mash"]
        self.assertEqual(len(mash), 3)
        self.assertTrue(all(row["integration_status"] == "reported_only" and
                            not row["case_evidence"] for row in mash))
        self.assertTrue(all(payload not in data for data in files.values()))

    def test_browser_artifact_requires_regular_file_and_matching_expected_digest(self):
        path = self.fixture.root / "opaque.bin"
        path.write_bytes(b"opaque bytes for digest unit test")
        link = self.fixture.root / "link"
        link.symlink_to(path)
        with self.assertRaisesRegex(InvalidInput, "supplied together"):
            self.render(browser_artifact=path)
        with self.assertRaisesRegex(InvalidInput, "does not match"):
            self.render(browser_artifact=path, browser_sha256="0" * 64)
        with self.assertRaisesRegex(InvalidInput, "Cannot open input safely"):
            self.render(browser_artifact=link, browser_sha256="0" * 64)

    def test_missing_or_modified_supplied_artifact_blocks_publication(self):
        for path in (self.fixture.root / "absent.xml", self.fixture.xml):
            with self.subTest(path=path.name):
                self.fixture.xml.write_bytes(b"modified")
                with self.assertRaisesRegex(InvalidInput, "failed inspection"):
                    self.render(junit_path=path)

    def test_incorrect_mappings_and_duplicate_claims_are_rejected(self):
        original = self.claims["controls"][0].copy()
        for field, value in (("control_id", "V-222585"), ("rule_id", "SV-incorrect"),
                             ("stig_check_id", "C-incorrect")):
            with self.subTest(field=field):
                self.claims["controls"][0] = {**original, field: value}
                self.save_claims()
                with self.assertRaises(InvalidInput):
                    self.render()
        self.claims["controls"] = [original, original]
        self.save_claims()
        with self.assertRaisesRegex(InvalidInput, "Duplicate"):
            self.render()

    def test_malformed_browser_evidence_is_rejected(self):
        self.claims_path.write_text('{"schema":')
        with self.assertRaises(InvalidInput):
            self.render()
        self.claims["controls"][0]["approved"] = True
        self.save_claims()
        with self.assertRaises(InvalidInput):
            self.render()

    def test_cli_writes_new_demo_directory_without_changing_production_records(self):
        root = self.fixture.root
        marker = root / "output" / "evidence.json"
        marker.parent.mkdir()
        marker.write_bytes(b"prior evidence")
        args = ["demo", "--output", "seven", "--christian-evidence", str(self.fixture.receipt_path),
                "--junit", str(self.fixture.xml), "--browser-claims", str(self.claims_path)]
        with (patch("stig_coordinator.cli.publish_demo_artifacts",
                    side_effect=lambda name, files: publish_demo_artifacts(name, files, root)),
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())):
            self.assertEqual(main(args), 0)
            before = (root / "demo-output/seven/control-matrix.json").read_bytes()
            self.assertEqual(main(args), 2)
        self.assertEqual((root / "demo-output/seven/control-matrix.json").read_bytes(), before)
        self.assertEqual(marker.read_bytes(), b"prior evidence")
