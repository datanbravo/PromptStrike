"""Synthetic Stage 3B.1 contracts and plan tests. No worker is launched."""
from base64 import b64encode
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import stat
import tempfile
import unittest
from dataclasses import FrozenInstanceError
from unittest.mock import patch

from stig_coordinator.cli import main
from stig_coordinator.execution.contracts import parse_environments, parse_registrations
from stig_coordinator.execution.planner import compile_plan
from stig_coordinator.execution.policy import Policy, parse_policy
from stig_coordinator.integration import evidence_json
from stig_coordinator.registry import load_registry
from stig_coordinator.validation import InvalidInput, load_json

WORK = Path(__file__).resolve().parents[1]
EXAMPLES = WORK / "examples/stage-3b1"


class ExecutionPlanningTests(unittest.TestCase):
    def setUp(self):
        self.registry = load_registry()
        self.registrations = load_json(EXAMPLES / "registrations.json")
        self.environments = load_json(EXAMPLES / "environments.json")
        self.policy = load_json(EXAMPLES / "unsigned-policy.json")

    def _compile(self, *, target="disposable-fixture", profile=None):
        return compile_plan(
            self.registry, parse_registrations(self.registrations, self.registry),
            environments=parse_environments(self.environments), policy=parse_policy(self.policy),
            target_id=target, profile_id=profile,
        )

    def _reason(self, **kwargs):
        return self._compile(**kwargs).checks[0].decision.reason

    def test_registration_preserves_distinct_id_namespaces(self):
        check = self.registrations["checks"][0]
        check["verification_method"] = "pytest"
        del check["entrypoint_id"]
        check["pytest_node_ids"] = ["tests/test_fixture.py::test_synthetic_case"]
        parsed, = parse_registrations(self.registrations, self.registry)
        self.assertEqual(parsed.controls[0].stig_check_id, "C-24255r493663_chk")
        self.assertEqual(parsed.pytest_node_ids, ("tests/test_fixture.py::test_synthetic_case",))
        self.assertEqual(parsed.benchmark.version, "V6R5")
        self.assertEqual(parsed.proposed_owner, "Synthetic example only")

    def test_duplicate_registration_and_control_ids_are_rejected(self):
        original = deepcopy(self.registrations)
        for edit in (
            lambda value: value["checks"].append(deepcopy(value["checks"][0])),
            lambda value: value["checks"][0]["control_ids"].append("V-222585"),
        ):
            with self.subTest(edit=edit):
                value = deepcopy(original)
                edit(value)
                with self.assertRaises(InvalidInput):
                    parse_registrations(value, self.registry)

    def test_unknown_controls_and_benchmark_conflicts_are_rejected(self):
        for patch in (
            {"control_ids": ["V-999999"]},
            {"control_ids": ["V-222585", "V-233096"]},
            {"benchmark": {**self.registrations["checks"][0]["benchmark"], "version": "V6R4"}},
            {"benchmark": {**self.registrations["checks"][0]["benchmark"], "archive_sha256": "a" * 64}},
        ):
            with self.subTest(fields=list(patch)):
                manifest = deepcopy(self.registrations)
                manifest["checks"][0].update(patch)
                with self.assertRaises(InvalidInput):
                    parse_registrations(manifest, self.registry)

    def test_invalid_registration_fields_digests_and_capabilities(self):
        for patch in (
            {"implementation_sha256": "abc"},
            {"source": {"artifact_sha256": "a" * 64, "commit": "not-a-commit"}},
            {"source": {"artifact_sha256": "a" * 64, "path": "../outside"}},
            {"implementation_version": 1},
            {"expected_evidence": ["arbitrary_output"]},
            {"required_capabilities": ["host_network"]},
            {"entrypoint_id": "python -c check"},
            {"command": "python test.py"},
        ):
            with self.subTest(fields=list(patch)):
                manifest = deepcopy(self.registrations)
                manifest["checks"][0].update(patch)
                with self.assertRaises(InvalidInput):
                    parse_registrations(manifest, self.registry)

    def test_unsafe_pytest_selectors_and_official_check_ids_are_rejected(self):
        check = self.registrations["checks"][0]
        check["verification_method"] = "pytest"
        del check["entrypoint_id"]
        for node in ("tests/../unsafe.py::test_case", "/tests/test_case.py::test_case",
                     "tools/test_case.py::test_case", "C-24255r493663_chk"):
            with self.subTest(node=node):
                check["pytest_node_ids"] = [node]
                with self.assertRaises(InvalidInput):
                    parse_registrations(self.registrations, self.registry)

    def test_empty_policy_and_registration_alone_authorize_nothing(self):
        self.policy["approvals"] = []
        planned = self._compile()
        item, = planned.checks
        self.assertTrue(item.registered)
        self.assertFalse(item.approved)
        self.assertFalse(item.executable)
        self.assertIsNone(item.effective_limits)
        self.assertEqual(item.decision.reason, "approval_missing")
        self.assertEqual(planned.document()["executable_check_count"], 0)
        self.assertEqual(len(planned.controls), 42)
        self.assertTrue(all(not row.approved_runner_check_ids for row in planned.controls))
        self.assertTrue(any(row.status == "manual_review_required" for row in planned.controls))
        self.assertTrue(any(row.status == "verification_check_unavailable" for row in planned.controls))

    def test_unsigned_and_forged_claims_never_authorize(self):
        self.assertEqual(self._reason(), "approval_verification_unavailable")
        self.policy["approvals"][0]["signatures"] = [{
            "key_id": "synthetic-untrusted-test", "algorithm": "ed25519",
            "value": b64encode(b"\x00" * 64).decode("ascii"),
        }]
        planned = self._compile()
        self.assertEqual(planned.checks[0].decision.reason, "approval_verification_unavailable")
        self.assertFalse(planned.checks[0].approved)
        serialized = evidence_json(planned.document())
        self.assertNotIn(b"synthetic-untrusted-test", serialized)
        self.assertNotIn(b"unverified-example", serialized)

    def test_policy_rejects_boolean_approval_and_malformed_signature(self):
        claim = self.policy["approvals"][0]
        claim["approved"] = True
        with self.assertRaises(InvalidInput):
            parse_policy(self.policy)
        del claim["approved"]
        claim["signatures"] = [{"key_id": "unknown", "algorithm": "ed25519", "value": "not-a-signature"}]
        with self.assertRaises(InvalidInput):
            parse_policy(self.policy)

    def test_duplicate_claim_ids_rejected_and_conflicting_claims_denied(self):
        clone = deepcopy(self.policy["approvals"][0])
        self.policy["approvals"].append(clone)
        with self.assertRaises(InvalidInput):
            parse_policy(self.policy)
        clone["approval_id"] = "second-claim"
        self.assertEqual(self._reason(), "conflicting_approval_claims")

    def test_revoked_approval_denied(self):
        self.policy["revoked_approval_ids"] = ["synthetic-unsigned"]
        self.assertEqual(self._reason(), "approval_revoked")

    def test_claim_cannot_be_reused_for_a_different_check(self):
        self.registrations["checks"][0]["runner_check_id"] = "synthetic.other"
        self.assertEqual(self._reason(), "approval_missing")

    def test_claim_cannot_be_reused_for_changed_implementation_or_source(self):
        for patch, reason in (
            ({"implementation_version": "0.2.0"}, "approval_implementation_mismatch"),
            ({"implementation_sha256": "9" * 64}, "approval_implementation_mismatch"),
            ({"source": {"artifact_sha256": "9" * 64, "commit": None}}, "approval_source_mismatch"),
            ({"source": {"artifact_sha256": "2" * 64, "commit": "9" * 40}}, "approval_source_mismatch"),
            ({"expected_evidence": ["machine_receipt"]}, "approval_registration_mismatch"),
        ):
            with self.subTest(reason=reason):
                old = self.registrations["checks"][0].copy()
                self.registrations["checks"][0].update(patch)
                self.assertEqual(self._reason(), reason)
                self.registrations["checks"][0] = old

    def test_claim_cannot_be_reused_for_other_target_or_changed_fixture(self):
        target = self.environments["targets"][0]
        self.environments["targets"].append({**target, "target_id": "other-fixture"})
        self.assertEqual(self._reason(target="other-fixture"), "approval_target_mismatch")
        target["fixture_sha256"] = "9" * 64
        self.assertEqual(self._reason(), "approval_target_mismatch")

    def test_claim_cannot_be_reused_for_other_or_changed_profile(self):
        profile = self.environments["profiles"][0]
        self.environments["profiles"].append({**profile, "profile_id": "alternate-vm"})
        self.assertEqual(self._reason(profile="alternate-vm"), "target_profile_mismatch")
        self.environments["targets"][0]["profile_id"] = "alternate-vm"
        self.assertEqual(self._reason(), "approval_profile_mismatch")
        self.environments["targets"][0]["profile_id"] = profile["profile_id"]
        profile["image_sha256"] = "9" * 64
        self.assertEqual(self._reason(), "approval_profile_mismatch")

    def test_unknown_and_unsupported_environments_are_denied(self):
        self.assertEqual(self._reason(target=None), "target_selection_required")
        self.assertEqual(self._reason(target="missing"), "unknown_target")
        self.assertEqual(self._reason(profile="missing"), "unknown_profile")
        self.environments["profiles"][0]["network"] = "connected"
        self.assertEqual(self._reason(), "unsupported_environment")

    def test_profile_and_approval_capabilities_are_upper_bounds(self):
        claim = self.policy["approvals"][0]
        claim["permitted_capabilities"] = ["read_fixture"]
        self.assertEqual(self._reason(), "approval_capabilities_mismatch")
        self.environments["profiles"][0]["capabilities"] = ["read_fixture"]
        self.assertEqual(self._reason(), "profile_capabilities_mismatch")

    def test_profile_and_approval_resource_limits_are_upper_bounds(self):
        self.policy["approvals"][0]["limits"]["wall_ms"] = 4000
        self.assertEqual(self._reason(), "approval_limits_mismatch")
        self.environments["profiles"][0]["limits"]["wall_ms"] = 4000
        self.assertEqual(self._reason(), "profile_limits_exceeded")
        self.environments["profiles"][0]["limits"]["wall_ms"] = True
        with self.assertRaises(InvalidInput):
            parse_environments(self.environments)

    def test_environment_catalog_rejects_injected_paths_and_duplicate_targets(self):
        self.environments["profiles"][0]["host_mount"] = "/private/fixture"
        with self.assertRaises(InvalidInput):
            parse_environments(self.environments)
        del self.environments["profiles"][0]["host_mount"]
        self.environments["targets"].append(deepcopy(self.environments["targets"][0]))
        with self.assertRaises(InvalidInput):
            parse_environments(self.environments)

    def test_plan_is_immutable_and_deterministic(self):
        first = self._compile()
        with self.assertRaises(FrozenInstanceError):
            first.checks[0].approved = True
        detached = first.document()
        detached["checks"][0]["approved"] = True
        self.assertFalse(first.document()["checks"][0]["approved"])
        self.assertEqual(evidence_json(first.document()), evidence_json(self._compile().document()))
        self.assertEqual(evidence_json(first.document()), (EXAMPLES / "blocked-plan.json").read_bytes())
        self.assertEqual(Policy().approvals, ())

    def test_cli_advanced_plan_is_saved_privately_and_rejects_unsafe_paths(self):
        args = ["plan", "--registrations", str(EXAMPLES / "registrations.json"),
                "--approval-policy", str(EXAMPLES / "unsigned-policy.json"),
                "--environments", str(EXAMPLES / "environments.json"), "--target", "disposable-fixture"]
        with tempfile.TemporaryDirectory(dir=WORK) as directory:
            root = Path(directory)
            output = root / "output"
            link = root / "linked.json"
            link.symlink_to(EXAMPLES / "registrations.json")
            with patch("stig_coordinator.storage.OUTPUT", output), redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(main(args), 0)
                planned = json.loads(stdout.getvalue())
                self.assertEqual(planned["executable_check_count"], 0)
                self.assertFalse(output.exists())
                self.assertEqual(main([*args, "--output", "plan.json"]), 0)
                path = output / "reports/plan.json"
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(load_json(path), planned)
                with redirect_stderr(io.StringIO()):
                    self.assertEqual(main([*args, "--output", "../outside.json"]), 2)
                    self.assertEqual(main(["plan", "--registrations", str(link)]), 2)
                self.assertFalse((output / "outside.json").exists())
