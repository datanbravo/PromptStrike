"""Demo 6 AT-01 through AT-10. All generated artifacts are synthetic."""
import hashlib
import json
from pathlib import Path
import sys
import unittest
from xml.etree import ElementTree as ET

import test_evidence_integration as shared

from stig_coordinator.registry import DEFAULT_REGISTRY
from stig_coordinator.validation import load_json

OBSERVATIONS = {}


class Demo6AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.fixture = shared.IntegrationTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.fixture.receipt["generated_at"] = "2000-01-01T00:00:00Z"
        self.fixture.receipt["run"]["repository_commit"] = "a" * 40
        self.fixture.receipt["junit"]["file"] = "synthetic.xml"
        self.fixture._write()

    def inspect(self, *options, registry=None):
        registry_args = ("--registry", str(registry)) if registry else ()
        code, stdout, stderr = self.fixture._cli(
            *registry_args, "inspect-evidence", str(self.fixture.receipt_path), *options,
        )
        return code, json.loads(stdout) if stdout else None, stderr.strip(), stdout

    def save_receipt(self):
        self.fixture.receipt_path.write_text(json.dumps(self.fixture.receipt))

    def assert_reported_only(self, report):
        self.assertTrue(report["receipt_structure"]["valid"])
        self.assertEqual(report["status_counts"], {"no_machine_result": 38, "reported_only": 4})
        for row in report["controls"]:
            self.assertEqual(row["review"]["status"], "Not Reviewed")
            self.assertEqual(row["applicability"]["determination"], "undetermined")
            if row["machine"]["outcome"] is not None:
                self.assertEqual(row["machine"]["outcome"], "PASS")
                self.assertEqual(row["machine"]["evidence_completeness"], "insufficient")

    def test_at_01_missing_junit(self):
        code, report, _, _ = self.inspect("--junit", str(self.fixture.root / "synthetic-missing.xml"))
        self.assertEqual(code, 2)
        self.assert_reported_only(report)
        missing = report["artifact_integrity"]["junit"]
        self.assertEqual(missing["status"], "missing")
        omitted_code, omitted, _, _ = self.inspect()
        self.assertEqual(omitted_code, 0)
        self.assertEqual(omitted["artifact_integrity"]["junit"]["status"], "not_supplied")
        OBSERVATIONS["AT-01"] = {
            "exit_codes": [code, omitted_code], "supplied": missing,
            "omitted": omitted["artifact_integrity"]["junit"], "counts": report["status_counts"],
        }

    def test_at_02_junit_hash_mismatch(self):
        with self.fixture.xml.open("ab") as stream:
            stream.write(b" ")
        code, report, _, _ = self.inspect("--junit", str(self.fixture.xml))
        self.assertEqual(code, 2)
        self.assert_reported_only(report)
        observed = report["artifact_integrity"]["junit"]
        self.assertEqual(observed, {"status": "invalid", "reason": "JUnit digest does not match receipt"})
        self.assertNotIn("junit_sha256", report["verified_artifact_hashes"])
        OBSERVATIONS["AT-02"] = {"exit_codes": [code], "junit": observed}

    def test_at_03_wrong_source_hash(self):
        self.fixture.source.write_bytes(b"# synthetic wrong revision\n")
        code, report, _, _ = self.inspect("--source-snapshot", str(self.fixture.snapshot))
        self.assertEqual(code, 2)
        self.assert_reported_only(report)
        observed = report["artifact_integrity"]["source_snapshot"]
        self.assertEqual(observed, {"status": "invalid", "reason": "Source snapshot file digest conflicts with receipt"})
        self.assertEqual(report["source_provenance"], "unverified")
        OBSERVATIONS["AT-03"] = {"exit_codes": [code], "source": observed, "provenance": report["source_provenance"]}

    def test_at_04_duplicate_evidence(self):
        fixture = self.fixture
        args = ("import-evidence", str(fixture.receipt_path), "--junit", str(fixture.xml),
                "--source-snapshot", str(fixture.snapshot))
        first, stdout, _ = fixture._cli(*args)
        self.assertEqual(first, 0)
        bundle_path = json.loads(stdout)["bundle_path"]
        root = fixture.root / bundle_path
        before = {path.name: path.read_bytes() for path in root.iterdir()}
        replay, _, stderr = fixture._cli(*args)
        self.assertEqual(replay, 2)
        self.assertIn("Evidence verification already imported or destination occupied", stderr)
        after = {path.name: path.read_bytes() for path in root.iterdir()}
        self.assertEqual(before, after)
        self.assertEqual(len(list(root.parent.iterdir())), 1)
        options = ("--junit", str(fixture.xml), "--source-snapshot", str(fixture.snapshot))
        one, _, _, out1 = self.inspect(*options)
        two, _, _, out2 = self.inspect(*options)
        self.assertEqual((one, two), (0, 0))
        self.assertEqual(out1, out2)
        OBSERVATIONS["AT-04"] = {
            "import_exit_codes": [first, replay], "inspect_exit_codes": [one, two],
            "duplicate_error": stderr.strip(), "bundle_unchanged": before == after,
            "bundle_count": len(list(root.parent.iterdir())), "inspection_repeat_identical": out1 == out2,
        }

    def test_at_05_incomplete_42_control_coverage(self):
        code, report, _, _ = self.inspect()
        self.assertEqual(code, 0)
        self.assert_reported_only(report)
        self.assertEqual(len({row["control_id"] for row in report["controls"]}), 42)
        registry = load_json(DEFAULT_REGISTRY)
        registry["controls"].pop()
        path = self.fixture.root / "synthetic-incomplete-registry.json"
        path.write_text(json.dumps(registry))
        rejected, invalid_report, stderr, _ = self.inspect(registry=path)
        self.assertEqual(rejected, 2)
        self.assertIsNone(invalid_report)
        self.assertIn("Registry does not contain all 42 SRS controls", stderr)
        OBSERVATIONS["AT-05"] = {
            "exit_codes": [code, rejected], "control_count": len(report["controls"]),
            "counts": report["status_counts"], "short_registry_error": stderr,
            "short_registry_emitted_matrix": invalid_report is not None,
        }

    def test_at_06_malformed_junit_with_matching_digest(self):
        self.fixture._write(b"<testsuites><testsuite>")
        code, report, _, _ = self.inspect("--junit", str(self.fixture.xml))
        self.assertEqual(code, 2)
        self.assert_reported_only(report)
        observed = report["artifact_integrity"]["junit"]
        self.assertEqual(observed, {"status": "invalid", "reason": "Malformed UTF-8 JUnit XML"})
        matching = hashlib.sha256(self.fixture.xml.read_bytes()).hexdigest() == self.fixture.receipt["junit"]["sha256"]
        self.assertTrue(matching)
        OBSERVATIONS["AT-06"] = {"exit_codes": [code], "digest_matches": matching, "junit": observed}

    def test_at_07_unknown_control_identifier(self):
        self.fixture.receipt["controls"][0]["v_id"] = "V-999999"
        self.save_receipt()
        code, report, _, _ = self.inspect()
        self.assertEqual(code, 2)
        self.assertFalse(report["receipt_structure"]["valid"])
        self.assertEqual(report["receipt_structure"]["status"], "invalid")
        self.assertEqual(report["status_counts"], {"no_machine_result": 42})
        self.assertTrue(all(row["review"]["status"] == "Not Reviewed" for row in report["controls"]))
        OBSERVATIONS["AT-07"] = {
            "exit_codes": [code], "receipt": report["receipt_structure"], "counts": report["status_counts"],
        }

    def test_at_08_junit_testcase_identity_mismatch(self):
        tree = self.fixture._tree()
        prop = tree.find("./testsuite/testcase/properties/property[@name='check_id']")
        prop.set("value", "tests/security/test_synthetic.py::test_unknown")
        self.fixture._write(ET.tostring(tree))
        code, report, _, _ = self.inspect("--junit", str(self.fixture.xml))
        self.assertEqual(code, 2)
        self.assert_reported_only(report)
        observed = report["artifact_integrity"]["junit"]
        self.assertEqual(observed, {"status": "invalid", "reason": "Unexpected JUnit test identity"})
        OBSERVATIONS["AT-08"] = {"exit_codes": [code], "junit": observed}

    def test_at_09_unsafe_artifact_reference(self):
        alias = self.fixture.root / "synthetic-alias.xml"
        alias.symlink_to(self.fixture.xml)
        code, report, _, _ = self.inspect("--junit", str(alias))
        self.assertEqual(code, 2)
        self.assert_reported_only(report)
        symlink_result = report["artifact_integrity"]["junit"]
        self.assertEqual(symlink_result["status"], "invalid")
        self.fixture.receipt["junit"]["file"] = "../synthetic.xml"
        self.save_receipt()
        traversal, report, _, _ = self.inspect()
        self.assertEqual(traversal, 2)
        self.assertFalse(report["receipt_structure"]["valid"])
        self.assertEqual(report["artifact_integrity"]["junit"]["status"], "not_evaluated")
        OBSERVATIONS["AT-09"] = {
            "exit_codes": [code, traversal], "symlink": symlink_result,
            "traversal_receipt": report["receipt_structure"], "traversal_junit": report["artifact_integrity"]["junit"],
        }

    def test_at_10_repeatability_and_noninterference(self):
        fixture = self.fixture
        for relative in ("evidence/prior.json", "audit/prior.json", "review/prior.json", "admission/ledger.sqlite3"):
            path = fixture.root / relative
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"synthetic unchanged marker\n")

        def snapshot():
            return {p.relative_to(fixture.root): p.read_bytes() for p in fixture.root.rglob("*") if p.is_file()}

        before = snapshot()
        options = ("--junit", str(fixture.xml), "--source-snapshot", str(fixture.snapshot))
        first, report, _, output = self.inspect(*options)
        second, _, _, replay = self.inspect(*options)
        after = snapshot()
        self.assertEqual((first, second), (0, 0))
        self.assertEqual(output, replay)
        self.assertEqual(before, after)
        self.assertEqual(report["status_counts"], {"no_machine_result": 38, "supporting_artifacts_reconciled": 4})
        self.assertTrue(all(row["review"]["status"] == "Not Reviewed" for row in report["controls"]))
        OBSERVATIONS["AT-10"] = {
            "exit_codes": [first, second], "stdout_sha256": hashlib.sha256(output.encode()).hexdigest(),
            "repeat_identical": output == replay, "input_and_store_files_unchanged": before == after,
            "counts": report["status_counts"], "source_provenance": report["source_provenance"],
        }


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Demo6AcceptanceTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(json.dumps({
        "fixture_scope": "synthetic acceptance only",
        "tests_run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
        "observations": OBSERVATIONS,
    }, indent=2, sort_keys=True))
    sys.exit(0 if result.wasSuccessful() else 1)
