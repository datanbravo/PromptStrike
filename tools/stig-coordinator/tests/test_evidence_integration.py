"""Synthetic and retained receipts. No project tests are imported or run."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from stig_coordinator.cli import main
from stig_coordinator.contributor import DEPLOYMENT_SCHEMA, inspect_evidence
from stig_coordinator.integration import validate_receipt
from stig_coordinator.junit import MAX_JUNIT_BYTES
from stig_coordinator.models import Completeness, Outcome, ReviewDecision, ReviewStatus
from stig_coordinator.registry import DEFAULT_REGISTRY, load_registry, parse_registry
from stig_coordinator.reporting import evidence_matrix, render_bundle, verification_summary
from stig_coordinator.storage import EvidenceStore
from stig_coordinator.validation import InvalidInput, load_json

WORK = Path(__file__).resolve().parents[1]
RETAINED = WORK / "tests/fixtures/cj-pr81-scoped-evidence.json"
SECRET = "synthetic_token_do_not_publish"
TAGS = {"FAIL": "failure", "ERROR": "error", "SKIPPED": "skipped"}


class IntegrationTests(unittest.TestCase):
    def assert_private_directory(self, path):
        info = path.stat()
        self.assertTrue(stat.S_ISDIR(info.st_mode))
        self.assertEqual(info.st_uid, os.geteuid())
        self.assertEqual(info.st_mode & 0o777, 0o700)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(patch("stig_coordinator.storage.OUTPUT", self.root))
        self.registry = load_registry()
        self.receipt = load_json(RETAINED)
        self.xml = self.root / "artifact.xml"
        self.receipt_path = self.root / "receipt.json"
        self.snapshot = self.root / "snapshot"
        self.snapshot.mkdir()
        self.source_name = f"src/promptstrike/{SECRET}.py"
        self.source = self.snapshot / self.source_name
        self.source.parent.mkdir(parents=True)
        self.source.write_bytes(b"# synthetic inert snapshot\n")
        files = {self.source_name: hashlib.sha256(self.source.read_bytes()).hexdigest()}
        self.receipt["run"]["source_files"] = files
        self.receipt["run"]["tested_source_sha256"] = hashlib.sha256(
            json.dumps(files, sort_keys=True).encode()
        ).hexdigest()
        self.receipt["junit"]["file"] = f"{SECRET}.xml"

    def _tree(self):
        wrapper = ET.Element("testsuites")
        suite = ET.SubElement(wrapper, "testsuite", name="pytest")
        counts = {"tests": 0, "errors": 0, "failures": 0, "skipped": 0}
        for group in self.receipt["controls"]:
            for case in group["checks"]:
                node = case["check_id"]
                path, classname, name = node.split("::")
                test = ET.SubElement(
                    suite, "testcase", file=path, name=name,
                    classname=path.removesuffix(".py").replace("/", ".") + "." + classname,
                )
                props = ET.SubElement(test, "properties")
                ET.SubElement(props, "property", name="v_id", value=group["v_id"])
                ET.SubElement(props, "property", name="check_id", value=node)
                if not counts["tests"]:
                    ET.SubElement(
                        props, "property", name="assessment_evidence_metadata",
                        value=json.dumps(self.receipt["run"]),
                    )
                counts["tests"] += 1
                if tag := TAGS.get(case["machine_status"]):
                    count_name = {"failure": "failures", "error": "errors", "skipped": "skipped"}[tag]
                    counts[count_name] += 1
                    ET.SubElement(test, tag, message=SECRET).text = SECRET
                ET.SubElement(test, "system-out").text = f"Authorization: Bearer {SECRET}"
        suite.attrib.update({name: str(value) for name, value in counts.items()})
        return wrapper

    def _write(self, xml=None):
        if xml is None:
            xml = ET.tostring(self._tree(), encoding="utf-8", xml_declaration=True)
        self.xml.write_bytes(xml)
        self.receipt["junit"]["sha256"] = hashlib.sha256(xml).hexdigest()
        self.receipt_path.write_text(json.dumps(self.receipt), encoding="utf-8")

    def _validate(self, *, source=False, junit=True):
        return validate_receipt(
            self.receipt_path, self.registry, junit_path=self.xml if junit else None,
            source_snapshot=self.snapshot if source else None,
        )

    def _set_case_outcome(self, status):
        group = self.receipt["controls"][0]
        group["checks"][0].update(machine_status=status, observed="Review the local JUnit artifact")
        group["counts"]["PASS"] -= 1
        group["counts"][status] += 1
        group["machine_status"] = status

    def _cli(self, *arguments):
        store = EvidenceStore(self.root)
        with patch("stig_coordinator.cli.EvidenceStore", return_value=store):
            with redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
                result = main(list(arguments))
        return result, stdout.getvalue(), stderr.getvalue()

    def _deployment_context(self, **changes):
        path = self.root / "context.json"
        value = {
            "schema": DEPLOYMENT_SCHEMA, "schema_version": 1,
            "receipt_sha256": hashlib.sha256(self.receipt_path.read_bytes()).hexdigest(),
            "execution_commit": self.receipt["run"]["repository_commit"],
            "execution_environment": "isolated_controlled_fixtures",
            "deployment": {"target_id": SECRET, "kind": "customer_reference_ova",
                           "release_commit": None, "deployment_version": None},
        }
        path.write_text(json.dumps({**value, **changes}))
        return path

    def test_contributor_inspection_reconciles_synthetic_artifacts_read_only(self):
        self._write()
        before = set(self.root.iterdir())
        code, stdout, stderr = self._cli(
            "inspect-evidence", str(self.receipt_path), "--junit", str(self.xml),
            "--source-snapshot", str(self.snapshot),
        )
        self.assertEqual((code, stderr), (0, ""))
        report = json.loads(stdout)
        self.assertEqual(report["status_counts"], {"no_machine_result": 38, "supporting_artifacts_reconciled": 4})
        self.assertEqual(sum(len(row["case_evidence"]) for row in report["controls"]), 23)
        self.assertEqual(report["source_provenance"], "unverified")
        self.assertTrue(all(row["review"]["status"] == "Not Reviewed" for row in report["controls"]))
        self.assertEqual(set(self.root.iterdir()), before)
        self.assertNotIn(SECRET, stdout)

    def test_contributor_inspection_distinguishes_omitted_and_missing_artifacts(self):
        self._write()
        code, stdout, _ = self._cli(
            "inspect-evidence", str(self.receipt_path), "--junit", str(self.root / "missing.xml"),
        )
        report = json.loads(stdout)
        self.assertEqual(code, 2)
        self.assertEqual(report["artifact_integrity"]["junit"]["status"], "missing")
        self.assertEqual(report["artifact_integrity"]["source_snapshot"]["status"], "not_supplied")
        self.assertEqual(report["status_counts"]["reported_only"], 4)
        self.source.unlink()
        report = inspect_evidence(self.receipt_path, self.registry, junit_path=self.xml,
                                  source_snapshot=self.snapshot)
        self.assertEqual(report["artifact_integrity"]["source_snapshot"]["status"], "missing")
        self.assertEqual(report["status_counts"]["junit_reconciled_support_incomplete"], 4)

    def test_contributor_inspection_keeps_independent_hash_failures_visible(self):
        self._write()
        self.xml.write_bytes(b"wrong xml bytes")
        self.source.write_bytes(b"# wrong source version\n")
        report = inspect_evidence(self.receipt_path, self.registry, junit_path=self.xml,
                                  source_snapshot=self.snapshot)
        self.assertTrue(report["receipt_structure"]["valid"])
        self.assertEqual(report["artifact_integrity"]["junit"]["reason"], "JUnit digest does not match receipt")
        self.assertEqual(report["artifact_integrity"]["source_snapshot"]["reason"],
                         "Source snapshot file digest conflicts with receipt")
        self.assertEqual(report["verified_artifact_hashes"], {})

    def test_contributor_inspection_reports_outcome_count_and_duplicate_case_errors(self):
        def add_failure(suite):
            ET.SubElement(suite[0], "failure")
        for edit, reason in (
            (add_failure, "JUnit outcome conflicts with receipt"),
            (lambda suite: suite.set("tests", "9"), "JUnit suite counters conflict with test cases"),
            (lambda suite: suite.append(deepcopy(suite[0])), "Duplicate JUnit test case"),
        ):
            with self.subTest(reason=reason):
                tree = self._tree()
                edit(tree[0])
                self._write(ET.tostring(tree))
                report = inspect_evidence(self.receipt_path, self.registry, junit_path=self.xml,
                                          source_snapshot=self.snapshot)
                self.assertEqual(report["artifact_integrity"]["junit"], {"status": "invalid", "reason": reason})
                self.assertEqual(report["artifact_integrity"]["source_snapshot"]["status"],
                                 "listed_file_hashes_verified")
                self.assertEqual(report["status_counts"]["reported_only"], 4)

    def test_contributor_inspection_rejects_cross_control_mapping(self):
        self._write()
        self.receipt["controls"][0]["checks"][0]["check_id"] = self.receipt["controls"][1]["checks"][0]["check_id"]
        self.receipt_path.write_text(json.dumps(self.receipt))
        report = inspect_evidence(self.receipt_path, self.registry, junit_path=self.xml)
        self.assertFalse(report["receipt_structure"]["valid"])
        self.assertEqual(report["artifact_integrity"]["junit"]["status"], "not_evaluated")
        self.assertEqual(report["status_counts"], {"no_machine_result": 42})

    def test_deployment_context_is_unverified_and_wrong_execution_is_rejected(self):
        self._write()
        for changes, status in (
            ({}, "declared_unverified"),
            ({"execution_commit": "0" * 40}, "invalid"),
            ({"receipt_sha256": "0" * 64}, "invalid"),
            ({"execution_environment": "customer_december_windows"}, "invalid"),
        ):
            with self.subTest(changes=changes):
                context = self._deployment_context(**changes)
                report = inspect_evidence(self.receipt_path, self.registry, junit_path=self.xml,
                                          deployment_context=context)
                self.assertEqual(report["deployment_context"]["status"], status)
                self.assertFalse(report["deployment_context"]["authenticated"])
                self.assertEqual(report["execution_scope"], "isolated_controlled_fixtures")
                self.assertEqual(report["artifact_integrity"]["junit"]["status"], "digest_and_cases_verified")
                self.assertNotIn(SECRET, json.dumps(report))

    def test_inspection_preserves_trusted_review_and_duplicate_import_preserves_bundle(self):
        self._write()
        validated = self._validate(source=True)
        store = EvidenceStore(self.root)
        bundle = store.import_bundle(validated, self.registry)
        before = {path.name: path.read_bytes() for path in bundle.iterdir()}
        decision = ReviewDecision(status=ReviewStatus.OPEN, reviewer="Synthetic reviewer")
        report = inspect_evidence(self.receipt_path, self.registry, junit_path=self.xml,
                                  source_snapshot=self.snapshot, reviews={"V-222585": decision})
        self.assertEqual(report["controls"][17]["review"]["status"], "Open")
        with self.assertRaises(InvalidInput):
            store.import_bundle(validated, self.registry)
        self.assertEqual({path.name: path.read_bytes() for path in bundle.iterdir()}, before)

    def test_valid_junit_and_snapshot_with_scoped_completeness(self):
        self._write()
        validated = self._validate(source=True)
        summary = verification_summary(validated)
        self.assertEqual(summary["artifact_verification"], {
            "junit": "digest_and_cases_verified", "source_snapshot": "listed_file_hashes_verified",
        })
        self.assertEqual(summary["source_authenticity"], "unverified")
        self.assertEqual(summary["harness_status"], "reported_complete")
        self.assertEqual(validated.evidence.junit_file, self.receipt["junit"]["file"])
        self.assertEqual(validated.evidence.source_files[0][0], self.source_name)
        self.assertTrue(all(row.evidence_completeness == Completeness.COMPLETE
                            for row in validated.evidence.controls))

    def test_retained_receipt_without_artifacts_stays_insufficient(self):
        validated = validate_receipt(RETAINED, self.registry)
        summary = verification_summary(validated)
        self.assertEqual(summary["missing_artifacts"], ["junit", "source_snapshot"])
        self.assertTrue(all(row.outcome == Outcome.PASS for row in validated.evidence.controls))
        self.assertTrue(all(row.evidence_completeness == Completeness.INSUFFICIENT
                            for row in validated.evidence.controls))
        code, stdout, _ = self._cli("import-evidence", str(RETAINED))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout)["missing_artifacts"], summary["missing_artifacts"])

    def test_mismatched_junit_hash_is_rejected(self):
        self._write()
        self.xml.write_bytes(self.xml.read_bytes() + b" ")
        with self.assertRaisesRegex(InvalidInput, "digest does not match"):
            self._validate()

    def test_missing_reported_junit_case_is_rejected(self):
        tree = self._tree()
        tree[0].remove(tree[0][-1])
        self._write(ET.tostring(tree))
        with self.assertRaisesRegex(InvalidInput, "missing reported"):
            self._validate()

    def test_legitimate_subset_is_verified_but_incomplete(self):
        group = self.receipt["controls"][0]
        removed = group["checks"].pop()
        group["missing_checks"].append(removed["check_id"])
        group["counts"]["PASS"] -= 1
        group["machine_status"] = "SKIPPED"
        self._write()
        validated = self._validate(source=True)
        self.assertEqual(verification_summary(validated)["harness_status"], "incomplete")
        self.assertEqual(validated.evidence.controls[0].evidence_completeness, Completeness.INSUFFICIENT)

    def test_unexpected_junit_test_is_rejected(self):
        tree = self._tree()
        tree[0][0].find("properties")[1].set("value", "tests/test_fake.py::test_unexpected")
        self._write(ET.tostring(tree))
        with self.assertRaisesRegex(InvalidInput, "Unexpected JUnit test identity"):
            self._validate()

    def test_duplicate_junit_test_is_rejected(self):
        tree = self._tree()
        tree[0].append(deepcopy(tree[0][0]))
        self._write(ET.tostring(tree))
        with self.assertRaisesRegex(InvalidInput, "Duplicate JUnit test"):
            self._validate()

    def test_failed_assertion_is_not_harness_failure(self):
        self._set_case_outcome("FAIL")
        self._write()
        validated = self._validate(source=True)
        self.assertEqual(validated.evidence.controls[0].outcome, Outcome.FAIL)
        self.assertEqual(verification_summary(validated)["harness_status"], "reported_complete")
        self.assertEqual(validated.evidence.controls[0].evidence_completeness, Completeness.COMPLETE)

    def test_skipped_junit_case_stays_skipped(self):
        self._set_case_outcome("SKIPPED")
        self._write()
        validated = self._validate()
        self.assertEqual(validated.evidence.controls[0].outcome, Outcome.SKIPPED)
        self.assertEqual(verification_summary(validated)["harness_status"], "incomplete")

    def test_setup_error_is_a_reported_harness_error(self):
        self._set_case_outcome("ERROR")
        self._write()
        validated = self._validate()
        self.assertEqual(validated.evidence.controls[0].outcome, Outcome.ERROR)
        self.assertEqual(verification_summary(validated)["harness_status"], "reported_error")

    def test_outcome_mismatch_and_unexpected_structure(self):
        for kind in ("outcome", "nested", "counter"):
            with self.subTest(kind=kind):
                tree = self._tree()
                if kind == "outcome":
                    ET.SubElement(tree[0][0], "failure")
                elif kind == "nested":
                    ET.SubElement(tree[0][0], "command")
                else:
                    tree[0].set("failures", "1")
                self._write(ET.tostring(tree))
                with self.assertRaises(InvalidInput):
                    self._validate()

    def test_malformed_and_forbidden_xml(self):
        for xml in (b"<testsuites>", b'<!DOCTYPE suite [<!ENTITY x SYSTEM "file:///etc/passwd">]><suite>&x;</suite>',
                    "<testsuites/>".encode("utf-16")):
            with self.subTest(xml=xml[:25]):
                self._write(xml)
                with self.assertRaises(InvalidInput):
                    self._validate()

    def test_oversized_junit_rejected_before_parse(self):
        self._write(b" " * (MAX_JUNIT_BYTES + 1))
        with self.assertRaisesRegex(InvalidInput, "size limit"):
            self._validate()

    def test_stale_junit_metadata_or_source_snapshot_is_rejected(self):
        self._write()
        stale = self.xml.read_bytes()
        self.receipt["run"]["repository_commit"] = "0" * 40
        self._write(stale)
        with self.assertRaisesRegex(InvalidInput, "run metadata conflicts"):
            self._validate()
        self._write()
        self.source.write_bytes(b"# stale content\n")
        with self.assertRaisesRegex(InvalidInput, "Source snapshot file digest conflicts"):
            self._validate(source=True)

    def test_source_and_junit_symlinks_and_traversal_are_refused(self):
        self._write()
        self.source.unlink()
        self.source.symlink_to(self.xml)
        with self.assertRaises(InvalidInput):
            self._validate(source=True)
        symlink = self.root / "link.xml"
        symlink.symlink_to(self.xml)
        for path in (symlink, self.root / ".." / self.root.name / self.xml.name):
            with self.subTest(path=path):
                with self.assertRaises(InvalidInput):
                    validate_receipt(self.receipt_path, self.registry, junit_path=path)

    def test_reports_are_deterministic_redacted_and_review_independent(self):
        self._set_case_outcome("FAIL")
        self._write()
        validated = self._validate(source=True)
        artifacts = render_bundle(self.registry, validated)
        self.assertEqual(artifacts, render_bundle(self.registry, self._validate(source=True)))
        self.assertTrue(all(SECRET.encode() not in data for data in artifacts.values()))
        self.assertEqual(validated.input_sha256, hashlib.sha256(self.receipt_path.read_bytes()).hexdigest())
        report = json.loads(artifacts["control-matrix.json"])
        self.assertEqual(len(report["controls"]), 42)
        rows = list(csv.DictReader(io.StringIO(artifacts["control-matrix.csv"].decode())))
        self.assertEqual(len(rows), 42)
        self.assertTrue(all(row["review_status"] == "Not Reviewed" for row in rows))
        self.assertTrue(all(row["approved_runner_check_ids"] == [] for row in report["controls"]))
        trusted = ReviewDecision(status=ReviewStatus.OPEN, reviewer="Synthetic reviewer")
        with_review = evidence_matrix(self.registry, validated, reviews={"V-222585": trusted})
        self.assertEqual(with_review["controls"][17]["review"]["status"], ReviewStatus.OPEN)
        index = json.loads(artifacts["evidence-index.json"])
        for entry in index["artifacts"]:
            self.assertEqual(entry["sha256"], hashlib.sha256(artifacts[entry["path"]]).hexdigest())

    def test_import_storage_permissions_duplicate_identity_and_audit(self):
        self._write()
        args = ("import-evidence", str(self.receipt_path), "--junit", str(self.xml))
        code, stdout, stderr = self._cli(*args)
        self.assertEqual((code, stderr), (0, ""))
        result = json.loads(stdout)
        bundle = self.root / result["bundle_path"]
        self.assert_private_directory(bundle)
        self.assertFalse((bundle / "original-receipt.json").exists())
        receipt = self.root / "receipts" / (result["receipt_id"] + ".json")
        self.assertEqual(load_json(receipt)["original_input_sha256"],
                         hashlib.sha256(self.receipt_path.read_bytes()).hexdigest())
        self.assertTrue(all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in bundle.iterdir()))
        original = (bundle / "evidence.json").read_bytes()
        self.receipt_path.write_text(json.dumps(self.receipt, indent=4))
        self.assertEqual(self._cli(*args)[0], 2)
        self.assertEqual((bundle / "evidence.json").read_bytes(), original)
        events = [path.read_text() for path in (self.root / "audit").glob("*.json")]
        self.assertTrue(all(SECRET not in event for event in events))
        self.assertEqual({json.loads(event)["event"] for event in events}, {
            "import_started", "validation_passed", "evidence_accepted", "evidence_rejected", "report_generated",
        })

    def test_failed_validation_is_audited_without_raw_input(self):
        self._write()
        self.xml.write_bytes(SECRET.encode())
        code, stdout, stderr = self._cli("import-evidence", str(self.receipt_path), "--junit", str(self.xml))
        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertNotIn(SECRET, stderr)
        self.assertFalse((self.root / "evidence").exists())
        events = [path.read_text() for path in (self.root / "audit").glob("*.json")]
        self.assertEqual({json.loads(event)["event"] for event in events}, {
            "import_started", "validation_failed", "evidence_rejected",
        })
        self.assertTrue(all(SECRET not in event for event in events))

    def test_symlinked_storage_root_and_occupied_bundle_refused(self):
        self._write()
        validated = self._validate()
        destination = self.root / "evidence"
        other = self.root / "other"
        other.mkdir()
        destination.symlink_to(other)
        with self.assertRaises(OSError):
            EvidenceStore(self.root).import_bundle(validated, self.registry)
        self.assertEqual(list(other.iterdir()), [])
        destination.unlink()
        destination.mkdir(mode=0o700)
        occupied = destination / validated.verification_id
        occupied.mkdir()
        with self.assertRaises(InvalidInput):
            EvidenceStore(self.root).import_bundle(validated, self.registry)
        self.assertEqual(list(occupied.iterdir()), [])

    def test_failed_publication_leaves_no_partial_bundle(self):
        self._write()
        validated = self._validate()
        with patch("stig_coordinator.storage.os.rename", side_effect=OSError):
            with self.assertRaises(OSError):
                EvidenceStore(self.root).import_bundle(validated, self.registry)
        self.assertEqual(list((self.root / "evidence").iterdir()), [])

    def test_cli_verification_and_csv_rendering(self):
        self._write()
        flags = ("--junit", str(self.xml), "--source-snapshot", str(self.snapshot))
        code, stdout, stderr = self._cli("validate-evidence", str(self.receipt_path), *flags)
        self.assertEqual((code, stderr), (0, ""))
        result = json.loads(stdout)
        self.assertTrue(result["receipt_structure_valid"])
        self.assertEqual(result["missing_artifacts"], [])
        args = ("matrix", "--format", "csv", "--christian-evidence", str(self.receipt_path), *flags)
        first = self._cli(*args)
        self.assertEqual(first, self._cli(*args))
        self.assertEqual(first[0], 0)
        rows = list(csv.DictReader(io.StringIO(first[1])))
        self.assertEqual(len(rows), 42)
        self.assertEqual(rows[17]["junit"], "digest_and_cases_verified")

    def test_clean_output_initializes_evidence_storage(self):
        self._write()
        output = self.root / "output"
        with patch("stig_coordinator.storage.OUTPUT", output):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["import-evidence", str(self.receipt_path)]), 0)
        for directory in ("", "audit", "evidence", "receipts"):
            self.assert_private_directory(output / directory)

    def test_new_artifacts_publish_distinct_immutable_verifications(self):
        self._write()
        base = ("import-evidence", str(self.receipt_path))
        variants = ((), ("--junit", str(self.xml)), ("--source-snapshot", str(self.snapshot)),
                    ("--junit", str(self.xml), "--source-snapshot", str(self.snapshot)))
        records = []
        for flags in variants:
            code, stdout, stderr = self._cli(*base, *flags)
            self.assertEqual((code, stderr), (0, ""))
            records.append(json.loads(stdout))
            if not flags:
                initial_bundle = self.root / records[0]["bundle_path"]
                initial_files = {p.name: p.read_bytes() for p in initial_bundle.iterdir()}
                receipt_path = self.root / "receipts" / (records[0]["receipt_id"] + ".json")
                initial_receipt = receipt_path.read_bytes()
                self.receipt_path.write_text(json.dumps(self.receipt, indent=4))
        self.assertEqual(len({record["receipt_id"] for record in records}), 1)
        self.assertEqual(len({record["verification_id"] for record in records}), 4)
        self.assertEqual(receipt_path.read_bytes(), initial_receipt)
        self.assertEqual({p.name: p.read_bytes() for p in initial_bundle.iterdir()}, initial_files)
        last = records[-1]
        hashes = {"junit_sha256": self.receipt["junit"]["sha256"],
                  "source_manifest_sha256": self.receipt["run"]["tested_source_sha256"]}
        self.assertEqual(last["verified_artifact_hashes"], hashes)
        index = load_json(self.root / last["bundle_path"] / "evidence-index.json")
        self.assertEqual(index["verification"]["verified_artifact_hashes"], hashes)
        self.assertEqual(index["receipt_record"]["receipt_id"], records[0]["receipt_id"])
        self.assertEqual(self._cli(*base, *variants[-1])[0], 2)

    def test_sensitive_receipt_fields_never_persist_by_default(self):
        self.receipt["run"]["environment"]["release"] = SECRET
        self._write()
        code, stdout, stderr = self._cli("import-evidence", str(self.receipt_path), "--junit", str(self.xml))
        self.assertEqual((code, stderr), (0, ""))
        for name in ("audit", "evidence", "receipts"):
            for path in (self.root / name).rglob("*"):
                if path.is_file():
                    self.assertNotIn(SECRET.encode(), path.read_bytes())
        self.receipt["run"]["unexpected_secret"] = SECRET
        self._write()
        self.assertEqual(self._cli("import-evidence", str(self.receipt_path))[0], 2)

    def test_owner_only_special_mode_accepted_and_shared_access_rejected(self):
        output = self.root / "output"
        output.mkdir(mode=0o700)
        inode = output.stat().st_ino
        fstat = os.fstat

        def inherited_setgid(descriptor):
            info = fstat(descriptor)
            if info.st_ino == inode:
                return SimpleNamespace(st_mode=info.st_mode | stat.S_ISGID, st_uid=info.st_uid)
            return info

        with patch("stig_coordinator.storage.OUTPUT", output):
            store = EvidenceStore()
            with patch("stig_coordinator.storage.os.fstat", side_effect=inherited_setgid):
                store.write_report("private.json", b"{}")
            reports = output / "reports"
            self.assert_private_directory(reports)
            for unsafe in (0o710, 0o704, 0o760):
                output.chmod(unsafe)
                with self.subTest(mode=oct(unsafe)), self.assertRaises(InvalidInput):
                    store.write_report("unsafe.json", b"{}")
            output.chmod(0o700)
            reports.chmod(0o750)
            with self.assertRaises(InvalidInput):
                store.write_report("unsafe.json", b"{}")

    def test_cli_writes_private_reports_without_overwrite_or_path_escape(self):
        code, stdout, stderr = self._cli("matrix", "--format", "csv", "--output", "matrix.csv")
        self.assertEqual((code, stdout, stderr), (0, "output/reports/matrix.csv\n", ""))
        path = self.root / "reports" / "matrix.csv"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        original = path.read_bytes()
        link = path.with_name("link.csv")
        link.symlink_to(path)
        for name in ("matrix.csv", "link.csv", "../unsafe.csv", "wrong.json"):
            self.assertEqual(self._cli("matrix", "--format", "csv", "--output", name)[0], 2)
        self.assertEqual(path.read_bytes(), original)

    def test_validation_reports_independent_status_without_ambiguous_alias(self):
        self._write()
        result = json.loads(self._cli("validate", "--christian-evidence", str(self.receipt_path))[1])
        self.assertNotIn("evidence_valid", result)
        self.assertEqual(result["evidence_completeness"], "insufficient")
        self.assertEqual(result["artifact_verification"], {"junit": "unavailable", "source_snapshot": "unavailable"})
        only_junit = json.loads(self._cli("validate-evidence", str(self.receipt_path), "--junit", str(self.xml))[1])
        self.assertEqual(only_junit["evidence_completeness"], "insufficient")
        verified = json.loads(self._cli("validate-evidence", str(self.receipt_path), "--junit", str(self.xml),
                                        "--source-snapshot", str(self.snapshot))[1])
        self.assertTrue(verified["receipt_structure_valid"])
        self.assertEqual(verified["evidence_completeness"], "complete")
        self.assertEqual(verified["source_authenticity"], "unverified")

    def test_registry_contributor_text_is_excluded_from_published_reports(self):
        raw = load_json(DEFAULT_REGISTRY)
        row = next(item for item in raw["controls"] if item["control_id"] == "V-222585")
        for field in ("applicability_condition", "check_procedure", "fix_guidance",
                      "expected_evidence", "evidence_owner"):
            row[field] = f"{field}: {SECRET}"
        row["candidate_runner_checks"]["scope"] = f"description: {SECRET}"
        row["candidate_runner_checks"]["definition"] = f"https://github.com/example/{SECRET}"
        raw["benchmarks"]["application"]["xccdf_member"] = f"{SECRET}.xml"
        registry = parse_registry(raw)
        control = registry.controls[17]
        self.assertIn(SECRET, control.check_procedure)
        registry_path = self.root / "registry.json"
        registry_path.write_text(json.dumps(raw))
        validated = validate_receipt(RETAINED, registry)
        original = validate_receipt(RETAINED, self.registry)
        bundle = render_bundle(registry, validated)
        self.assertEqual(bundle, render_bundle(self.registry, original))
        for args in (("plan",), ("matrix",), ("matrix", "--format", "csv")):
            with self.subTest(args=args):
                code, stdout, stderr = self._cli("--registry", str(registry_path), *args)
                self.assertEqual((code, stderr), (0, ""))
                self.assertNotIn(SECRET, stdout)
        rows = json.loads(bundle["control-matrix.json"])["controls"]
        self.assertEqual(len(rows), 42)
        self.assertEqual(rows[17]["stig_check_id"], "C-24255r493663_chk")
        self.assertEqual(rows[17]["review"]["status"], "Not Reviewed")
        self.assertIn("E-09", rows[17]["supplemental_evidence_ids"])
        csv_rows = list(csv.DictReader(io.StringIO(bundle["control-matrix.csv"].decode())))
        self.assertIn("E-09", csv_rows[17]["supplemental_evidence_ids"].split(";"))
