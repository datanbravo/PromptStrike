"""Safe unit tests. The only execution here is coordinator code."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

from stig_coordinator.cli import main
from stig_coordinator.evidence import ChristianV1Adapter
from stig_coordinator.models import Completeness, Coverage, Outcome, ReviewDecision, ReviewStatus
from stig_coordinator.planning import matrix, parse_registrations, plan
from stig_coordinator.registry import DEFAULT_REGISTRY, load_registry, parse_registry
from stig_coordinator.validation import MAX_JSON_BYTES, InvalidInput, load_json

WORK = Path(__file__).resolve().parents[1]
RECEIPT = WORK / "tests/fixtures/cj-pr81-scoped-evidence.json"
SRS_NUMBERS = """
222399 222400 222403 222404 222425 222430 222432 222522 222536 222542 222543
222550 222551 222554 222555 222577 222578 222585 222588 222589 222596 222601
222602 222604 222607 222608 222609 222612 222620 222642 222643 222658 222659
222662 233096 233118 233185 233220 233224 233289 233290 278968
""".split()


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.raw = load_json(DEFAULT_REGISTRY)

    def test_exact_srs_inventory(self):
        rows = load_registry().controls
        self.assertEqual([row.control_id for row in rows], ["V-" + n for n in SRS_NUMBERS])
        self.assertEqual(sum(row.benchmark.family == "application" for row in rows), 34)
        self.assertEqual(sum(row.benchmark.family == "container" for row in rows), 8)

    def test_preserves_supplied_metadata(self):
        for row, source in zip(load_registry().controls, self.raw["controls"], strict=True):
            with self.subTest(control=row.control_id):
                self.assertEqual(row.stig_check_id, source["check_id"])
                self.assertEqual(row.stig_fix_id, source["fix_id"])
                for name in ("control_id", "rule_id", "severity", "evidence_owner", "owner_confirmation",
                             "mode", "check_procedure", "expected_evidence"):
                    self.assertEqual(getattr(row, name), source[name])
                self.assertEqual(row.applicability.condition, source["applicability_condition"])
                benchmark = self.raw["benchmarks"][source["benchmark"]]
                self.assertEqual(row.benchmark.name, benchmark["name"])
                self.assertEqual(row.benchmark.version, benchmark["version"])
        self.assertEqual(load_registry().controls[17].stig_check_id, "C-24255r493663_chk")

    def test_missing_control(self):
        self.raw["controls"].pop()
        with self.assertRaises(InvalidInput):
            parse_registry(self.raw)

    def test_duplicate_control(self):
        self.raw["controls"][-1] = self.raw["controls"][0]
        with self.assertRaises(InvalidInput):
            parse_registry(self.raw)

    def test_invalid_fields_versions_paths_and_embedded_approval(self):
        for path, value in (
            (("schema_version",), True),
            (("benchmarks", "application", "version"), "V6R4"),
            (("benchmarks", "container", "xccdf_member"), "../outside.xml"),
            (("controls", 0, "check_id"), "tests/test_example.py::test_case"),
            (("controls", 0, "approved_runner_check_ids"), ["untrusted.check"]),
            (("controls", 0, "command"), "ignored shell command"),
        ):
            with self.subTest(path=path):
                candidate = deepcopy(self.raw)
                parent = candidate
                for key in path[:-1]:
                    parent = parent[key]
                parent[path[-1]] = value
                with self.assertRaises(InvalidInput):
                    parse_registry(candidate)

    def test_duplicate_official_check(self):
        self.raw["controls"][1]["check_id"] = self.raw["controls"][0]["check_id"]
        with self.assertRaises(InvalidInput):
            parse_registry(self.raw)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.registry = load_registry()
        self.raw = load_json(RECEIPT)

    def parse(self):
        return ChristianV1Adapter().parse(self.raw, self.registry)

    def test_import_preserves_node_identity_and_unverified_evidence(self):
        bundle = self.parse()
        self.assertEqual([len(row.observations) for row in bundle.controls], [4, 7, 6, 6])
        row = matrix(self.registry, evidence=bundle)["controls"][17]
        self.assertEqual(row["stig_check_id"], "C-24255r493663_chk")
        observation = row["machine"]["observations"][0]
        self.assertTrue(observation["pytest_node_id"].startswith("tests/security/"))
        self.assertEqual(observation["outcome"], Outcome.PASS)
        self.assertEqual(row["machine"]["coverage"], Coverage.COMPLETE)
        self.assertEqual(row["machine"]["evidence_completeness"], Completeness.INSUFFICIENT)
        self.assertEqual(row["review"]["status"], ReviewStatus.NOT_REVIEWED)

    def test_import_cannot_replace_existing_review(self):
        review = ReviewDecision(ReviewStatus.OPEN, "Synthetic reviewer", "2026-11-08T00:00:00Z",
                                "Gap confirmed in a separate review", ("synthetic-evidence",), "fixture")
        reviews = {"V-222585": review}
        before = matrix(self.registry, reviews=reviews)["controls"][17]["review"]
        after = matrix(self.registry, evidence=self.parse(), reviews=reviews)["controls"][17]["review"]
        self.assertEqual(before, after)
        self.assertIs(reviews["V-222585"], review)
        self.raw["controls"][0]["review"]["status"] = "Not a Finding"
        with self.assertRaises(InvalidInput):
            self.parse()

    def test_missing_nodes_are_partial_and_not_a_group_pass(self):
        group = self.raw["controls"][0]
        removed = group["checks"].pop()
        group["counts"]["PASS"] -= 1
        group["missing_checks"].append(removed["check_id"])
        group["machine_status"] = "SKIPPED"
        row = self.parse().controls[0]
        self.assertEqual((row.coverage, row.outcome), (Coverage.PARTIAL, Outcome.SKIPPED))
        self.assertEqual(row.missing_pytest_node_ids, (removed["check_id"],))

    def test_error_fail_and_skip_remain_distinct(self):
        original = deepcopy(self.raw)
        for status in ("ERROR", "FAIL", "SKIPPED"):
            with self.subTest(status=status):
                self.raw = deepcopy(original)
                group = self.raw["controls"][0]
                group["checks"][0].update(
                    machine_status=status, observed="Review the local JUnit artifact",
                )
                group["counts"]["PASS"] -= 1
                group["counts"][status] += 1
                group["machine_status"] = status
                result = self.parse().controls[0]
                self.assertEqual(result.outcome, Outcome(status))
                self.assertEqual(result.coverage, Coverage.COMPLETE if status == "FAIL" else Coverage.PARTIAL)

    def test_rejects_mismatched_evidence_and_unsafe_references(self):
        original = deepcopy(self.raw)
        for mutate in (
            lambda raw: raw["benchmark"].update(release="4"),
            lambda raw: raw["junit"].update(file="../evidence.xml"),
            lambda raw: raw["controls"][0]["checks"][0].update(check_id="C-24255r493663_chk"),
            lambda raw: raw["controls"][0]["checks"][0].update(
                check_id=raw["controls"][1]["checks"][0]["check_id"]
            ),
            lambda raw: raw["controls"][0]["counts"].update(PASS=0),
            lambda raw: raw["run"].update(tested_source_sha256="0" * 64),
        ):
            self.raw = deepcopy(original)
            mutate(self.raw)
            with self.assertRaises(InvalidInput):
                self.parse()


class PlanningAndCliTests(unittest.TestCase):
    def test_cli_validates_receipt_and_plans_without_execution(self):
        with redirect_stdout(StringIO()) as stream:
            self.assertEqual(main(["validate", "--christian-evidence", str(RECEIPT)]), 0)
        self.assertTrue(json.loads(stream.getvalue())["receipt_structure_valid"])
        with redirect_stdout(StringIO()) as stream:
            self.assertEqual(main(["plan"]), 0)
        planned = json.loads(stream.getvalue())
        self.assertEqual(planned["execution_policy"]["approvals"], [])
        self.assertEqual(sum(row["candidate"] is not None for row in planned["controls"]), 4)

    def test_initial_plan_and_matrix(self):
        registry = load_registry()
        planned = plan(registry)
        self.assertEqual(planned["execution_policy"]["approvals"], [])
        self.assertEqual(len(planned["controls"]), 42)
        self.assertEqual({row["status"] for row in planned["controls"]}, {
            "manual_review_required", "candidate_unapproved", "verification_check_unavailable",
        })
        rows = matrix(registry)["controls"]
        self.assertEqual(len(rows), 42)
        for row in rows:
            self.assertEqual(row["approved_runner_check_ids"], [])
            self.assertIsNone(row["machine"]["outcome"])
            self.assertEqual(row["machine"]["evidence_completeness"], Completeness.PENDING)
            self.assertEqual(row["applicability"]["determination"], "undetermined")
            self.assertEqual(row["review"]["status"], ReviewStatus.NOT_REVIEWED)

    def test_registration_is_not_approval(self):
        registry = load_registry()
        item = {
            "runner_check_id": "synthetic.check", "implementation_sha256": "0" * 64,
            "control_id": "V-222585", "pytest_node_ids": ["tests/test_fake.py::test_case"],
        }
        manifest = {"schema": "stig-check-registrations", "schema_version": 1, "checks": [item]}
        registrations = parse_registrations(manifest, registry)
        planned = plan(registry, registrations)
        self.assertEqual(planned["controls"][17]["status"], "registered_unapproved")
        self.assertEqual(planned["execution_policy"]["approvals"], [])
        manifest["checks"].append(item)
        with self.assertRaises(InvalidInput):
            parse_registrations(manifest, registry)

    def test_cli_matrix_is_deterministic_and_matches_validated_registry(self):
        outputs = []
        for _ in range(2):
            with redirect_stdout(StringIO()) as stream:
                self.assertEqual(main(["matrix"]), 0)
            outputs.append(stream.getvalue())
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(json.loads(outputs[0])["controls"][0]["control_id"], "V-222399")
        self.assertEqual(len(json.loads(outputs[0])["controls"]), 42)

    def test_cli_rejects_invalid_input_without_stdout(self):
        with redirect_stdout(StringIO()) as stdout, redirect_stderr(StringIO()) as stderr:
            self.assertEqual(main(["--registry", str(WORK / "absent.json"), "validate"]), 2)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("Invalid input", stderr.getvalue())


class InputSafetyTests(unittest.TestCase):
    def test_malformed_duplicate_and_oversized_json(self):
        with tempfile.TemporaryDirectory(dir=WORK) as directory:
            path = Path(directory) / "bad.json"
            for payload in (b"{", b'{"a": 1, "a": 2}', b'{"a": NaN}', b"x" * (MAX_JSON_BYTES + 1),
                            b"[" * 10000 + b"]" * 10000):
                with self.subTest(length=len(payload)):
                    path.write_bytes(payload)
                    with self.assertRaises(InvalidInput):
                        load_json(path)

    def test_refuses_symlink_components_and_non_regular_input(self):
        with tempfile.TemporaryDirectory(dir=WORK) as directory:
            root = Path(directory)
            (root / "file.json").symlink_to(DEFAULT_REGISTRY)
            (root / "parent").symlink_to(DEFAULT_REGISTRY.parent, target_is_directory=True)
            for path in (root / "file.json", root / "parent/control-registry.json", root):
                with self.subTest(path=path):
                    with self.assertRaises(InvalidInput):
                        load_json(path)
