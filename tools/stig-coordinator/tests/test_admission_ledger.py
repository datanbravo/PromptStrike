"""Synthetic storage scenarios only. No production reservation bypass is exposed."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr, redirect_stdout
from copy import deepcopy
from dataclasses import replace
import io
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from stig_coordinator.cli import main
from stig_coordinator.execution.contracts import digest, parse_environments, parse_registrations
from stig_coordinator.execution.ledger import AdmissionLedger, DATABASE, _record_reservation, _scope_for
from stig_coordinator.execution.planner import PLAN_SCHEMA, compile_plan
from stig_coordinator.execution.policy import parse_policy
from stig_coordinator.integration import evidence_json
from stig_coordinator.models import ReviewDecision, ReviewStatus
from stig_coordinator.planning import matrix
from stig_coordinator.registry import load_registry
from stig_coordinator.validation import InvalidInput, load_json

WORK = Path(__file__).resolve().parents[1]
EXAMPLES = WORK / "examples/stage-3b1"


class AdmissionLedgerTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory(dir=WORK))
        self.output = Path(temporary) / "output"
        self.enterContext(patch("stig_coordinator.storage.OUTPUT", self.output))
        self.registry = load_registry()
        self.registration_data = load_json(EXAMPLES / "registrations.json")
        self.environment_data = load_json(EXAMPLES / "environments.json")
        self.policy_data = load_json(EXAMPLES / "unsigned-policy.json")
        self.ledger = AdmissionLedger()

    def _inputs(self):
        return (parse_registrations(self.registration_data, self.registry),
                parse_environments(self.environment_data), parse_policy(self.policy_data))

    def _scenario(self):
        registrations, environments, policy = self._inputs()
        target, = environments.targets
        plan = compile_plan(self.registry, registrations, environments=environments, policy=policy,
                            target_id=target.target_id)
        return plan, plan.checks[0], target

    def _reserve_fixture(self, scenario=None):
        # Only this test harness calls the private transactional primitive.
        with AdmissionLedger()._operation() as db:
            return _record_reservation(db, *(scenario or self._scenario()))

    def _rows(self, table):
        queries = {
            "reservations": "SELECT * FROM reservations",
            "target_leases": "SELECT * FROM target_leases",
            "attempts": "SELECT * FROM attempts",
            "audit_events": "SELECT * FROM audit_events ORDER BY event_id",
        }
        with self.ledger._operation() as db:
            return [dict(row) for row in db.execute(queries[table])]

    def _request(self, submitted, check="synthetic.echo"):
        registrations, environments, policy = self._inputs()
        return self.ledger.request(
            submitted, self.registry, registrations, environments=environments, policy=policy,
            check_id=check, target_id="disposable-fixture",
        )

    def _simulate_interrupted_handoff(self, reservation_id, *, attempt=True):
        with self.ledger._operation() as db:
            db.execute("UPDATE reservations SET state = 'active' WHERE reservation_id = ?", (reservation_id,))
            db.execute("UPDATE target_leases SET expires_at = ? WHERE reservation_id = ?",
                       ("2000-01-01T00:00:00Z", reservation_id))
            if attempt:
                db.execute("INSERT INTO attempts VALUES (?, 'potentially_active', '2000-01-01T00:00:00Z')",
                           (reservation_id,))

    def test_synthetic_reservation_persists_exact_scope_and_private_files(self):
        scenario = self._scenario()
        result = self._reserve_fixture(scenario)
        self.assertEqual((result.status, result.state, result.executable), ("reserved", "reserved", False))
        row, = self._rows("reservations")
        scope = json.loads(row["scope_json"])
        self.assertEqual(row["reservation_id"], _scope_for(*scenario).reservation_id)
        self.assertEqual(row["plan_id"], scenario[0].document()["plan_id"])
        self.assertEqual(row["policy_generation"], 1)
        self.assertEqual(scope["source"]["artifact_sha256"], "2" * 64)
        self.assertEqual(scope["implementation_sha256"], "1" * 64)
        self.assertEqual(scope["fixture_sha256"], "5" * 64)
        self.assertEqual(scope["profile_id"], "synthetic-offline-v1")
        self.assertEqual(scope["entrypoint_id"], "synthetic.echo")
        self.assertEqual(scope["requested_limits"]["wall_ms"], 5000)
        directory = self.output / "admission"
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(stat.S_IMODE((directory / DATABASE).stat().st_mode), 0o600)

    def test_duplicate_returns_existing_after_restart_with_unchanged_plan(self):
        first = self._reserve_fixture()
        repeated = self._reserve_fixture()
        self.assertEqual((repeated.status, repeated.reservation_id, repeated.state),
                         ("duplicate", first.reservation_id, "reserved"))
        self.assertEqual(len(self._rows("reservations")), 1)
        self.assertEqual(len(self._rows("target_leases")), 1)
        self.assertEqual([row["event"] for row in self._rows("audit_events")], [
            "reservation_requested", "reservation_created", "reservation_requested", "reservation_duplicate",
        ])

    def _assert_changed_plan_deferred(self, change):
        original = self._scenario()
        original_scope = _scope_for(*original)
        reserved = self._reserve_fixture(original)
        original_rows = self._rows("reservations")
        original_audit = self._rows("audit_events")
        change()
        current = self._scenario()
        current_scope = _scope_for(*current)
        self.assertNotEqual(original_scope.plan_id, current_scope.plan_id)
        self.assertNotEqual(reserved.reservation_id, current_scope.reservation_id)
        result = self._reserve_fixture(current)
        self.assertEqual((result.status, result.reason), ("deferred", "target_reserved"))
        self.assertEqual(self._rows("reservations"), original_rows)
        self.assertEqual(self._rows("target_leases")[0]["reservation_id"], reserved.reservation_id)
        self.assertEqual(self._rows("audit_events")[:len(original_audit)], original_audit)
        return original_scope, current_scope

    def test_policy_generation_change_defers_without_reusing_reservation(self):
        before, after = self._assert_changed_plan_deferred(lambda: self.policy_data.update(generation=2))
        self.assertEqual((before.policy_generation, after.policy_generation), (1, 2))

    def test_policy_digest_change_at_same_generation_defers(self):
        before, after = self._assert_changed_plan_deferred(
            lambda: self.policy_data.update(revoked_approval_ids=["synthetic-other"])
        )
        self.assertEqual(before.policy_generation, after.policy_generation)
        self.assertNotEqual(before.policy_sha256, after.policy_sha256)

    def test_registry_digest_change_defers(self):
        def change_registry():
            first, *rest = self.registry.controls
            self.registry = replace(
                self.registry, controls=(replace(first, check_procedure="Synthetic registry revision"), *rest),
            )

        before, after = self._assert_changed_plan_deferred(change_registry)
        self.assertNotEqual(before.registry_sha256, after.registry_sha256)
        self.assertEqual(before.registration_sha256, after.registration_sha256)

    def test_unrelated_check_changes_full_plan_and_defers(self):
        def add_check():
            other = deepcopy(self.registration_data["checks"][0])
            other["runner_check_id"] = "synthetic.other"
            self.registration_data["checks"].append(other)

        before, after = self._assert_changed_plan_deferred(add_check)
        self.assertEqual(replace(before, plan_id=after.plan_id), after)

    def test_changed_scope_cannot_reuse_reservation_or_bypass_target_lease(self):
        first = self._reserve_fixture()
        original_registration = deepcopy(self.registration_data)
        original_environment = deepcopy(self.environment_data)
        for part in ("check", "source", "implementation", "fixture", "profile", "limits", "selector"):
            with self.subTest(part=part):
                self.registration_data = deepcopy(original_registration)
                self.environment_data = deepcopy(original_environment)
                check = self.registration_data["checks"][0]
                if part == "check":
                    check["runner_check_id"] = "synthetic.different"
                elif part == "source":
                    check["source"]["artifact_sha256"] = "a" * 64
                elif part == "implementation":
                    check["implementation_sha256"] = "a" * 64
                elif part == "fixture":
                    self.environment_data["targets"][0]["fixture_sha256"] = "a" * 64
                elif part == "profile":
                    self.environment_data["profiles"][0]["image_sha256"] = "a" * 64
                elif part == "limits":
                    check["limits"]["wall_ms"] += 100
                else:
                    check["entrypoint_id"] = "synthetic.other-selector"
                scenario = self._scenario()
                self.assertNotEqual(_scope_for(*scenario).reservation_id, first.reservation_id)
                result = self._reserve_fixture(scenario)
                self.assertEqual((result.status, result.reason), ("deferred", "target_reserved"))
        self.assertEqual(len(self._rows("reservations")), 1)

    def test_distinct_target_identity_creates_distinct_reservation(self):
        first = self._reserve_fixture()
        self.environment_data["targets"][0]["target_id"] = "other-fixture"
        second = self._reserve_fixture()
        self.assertEqual(second.status, "reserved")
        self.assertNotEqual(first.reservation_id, second.reservation_id)
        self.assertEqual(len(self._rows("target_leases")), 2)

    def test_concurrent_independent_connections_cannot_both_reserve_target(self):
        first = self._scenario()
        self.registration_data["checks"][0]["runner_check_id"] = "synthetic.competing"
        second = self._scenario()
        barrier = Barrier(2)

        def reserve(scenario):
            barrier.wait(timeout=5)
            return self._reserve_fixture(scenario)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(reserve, (first, second)))
        self.assertCountEqual([item.status for item in results], ["reserved", "deferred"])
        self.assertEqual(len(self._rows("reservations")), 1)
        self.assertEqual(len(self._rows("target_leases")), 1)

    def test_interruption_rolls_back_reservation_lease_and_audit(self):
        scenario = self._scenario()
        # Initialize schema first so the test can distinguish it from the interrupted write.
        self.assertEqual(self._rows("reservations"), [])
        with self.assertRaises(KeyboardInterrupt):
            with self.ledger._operation() as db:
                self.assertEqual(_record_reservation(db, *scenario).status, "reserved")
                raise KeyboardInterrupt
        for table in ("reservations", "target_leases", "audit_events"):
            self.assertEqual(self._rows(table), [])
        self.assertEqual(self._reserve_fixture(scenario).status, "reserved")

    def test_failed_audit_rolls_back_cancel(self):
        reserved = self._reserve_fixture()
        with patch("stig_coordinator.execution.ledger._audit", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                self.ledger.cancel(reserved.reservation_id)
        self.assertEqual(self._rows("reservations")[0]["state"], "reserved")
        self.assertEqual(len(self._rows("target_leases")), 1)

    def test_interrupted_changed_plan_preserves_audit_evidence_and_review(self):
        self._reserve_fixture()
        history = self.output / "evidence" / "synthetic-history.json"
        history.parent.mkdir()
        history.write_bytes(b'{"synthetic_history":true}\n')
        decisions = {"V-222585": ReviewDecision(status=ReviewStatus.OPEN, reviewer="Synthetic reviewer")}
        review_before = evidence_json(matrix(self.registry, reviews=decisions))
        audit_before = self._rows("audit_events")
        self.policy_data["generation"] = 2
        with self.assertRaises(KeyboardInterrupt):
            with self.ledger._operation() as db:
                result = _record_reservation(db, *self._scenario())
                self.assertEqual(result.reason, "target_reserved")
                raise KeyboardInterrupt
        self.assertEqual(self._rows("audit_events"), audit_before)
        self.assertEqual(history.read_bytes(), b'{"synthetic_history":true}\n')
        self.assertEqual(evidence_json(matrix(self.registry, reviews=decisions)), review_before)

    def test_cancel_before_handoff_releases_lease_but_preserves_identity(self):
        reserved = self._reserve_fixture()
        self.assertEqual(self.ledger.cancel(reserved.reservation_id).status, "cancelled")
        self.assertEqual(self._rows("target_leases"), [])
        repeated = self._reserve_fixture()
        self.assertEqual((repeated.status, repeated.reservation_id, repeated.state),
                         ("duplicate", reserved.reservation_id, "cancelled"))
        self.registration_data["checks"][0]["runner_check_id"] = "synthetic.different"
        self.assertEqual(self._reserve_fixture().status, "reserved")

    def test_expired_potential_worker_stays_quarantined_across_restart(self):
        reserved = self._reserve_fixture()
        self._simulate_interrupted_handoff(reserved.reservation_id)
        restarted = AdmissionLedger()
        self.assertEqual(restarted.cancel(reserved.reservation_id).reason, "state_requires_broker")
        outcome = restarted.recover(reserved.reservation_id)
        self.assertEqual((outcome.state, outcome.reason), ("quarantined", "broker_confirmation_required"))
        self.assertEqual(self._rows("attempts")[0]["state"], "quarantined")
        self.assertEqual(self._rows("target_leases")[0]["expires_at"], "2000-01-01T00:00:00Z")
        recovery = self._rows("audit_events")[-1]
        self.assertEqual((recovery["state_before"], recovery["state_after"]), ("active", "quarantined"))
        self.assertEqual(AdmissionLedger().recover(reserved.reservation_id).state, "quarantined")
        self.policy_data["generation"] = 2
        self.assertEqual(self._reserve_fixture().reason, "target_reserved")
        self.registration_data["checks"][0]["runner_check_id"] = "synthetic.competing"
        self.assertEqual(self._reserve_fixture().reason, "target_reserved")

    def test_interrupted_handoff_without_attempt_is_still_uncertain(self):
        reserved = self._reserve_fixture()
        self._simulate_interrupted_handoff(reserved.reservation_id, attempt=False)
        self.assertEqual(self.ledger.recover(reserved.reservation_id).state, "quarantined")
        self.assertEqual(len(self._rows("target_leases")), 1)

    def test_database_rejects_direct_release_of_unresolved_lease(self):
        self._reserve_fixture()
        with self.assertRaises(sqlite3.IntegrityError):
            with self.ledger._operation() as db:
                db.execute("DELETE FROM target_leases")
        self.assertEqual(len(self._rows("target_leases")), 1)

    def test_current_plan_cannot_pass_admission_without_verifier(self):
        plan, _, _ = self._scenario()
        denied = self._request(plan.document())
        self.assertEqual((denied.status, denied.reason, denied.executable),
                         ("denied", "approval_verification_unavailable", False))
        self.assertEqual(self._request(plan.document(), "synthetic.unknown").reason, "unknown_check")
        self.assertEqual(self._rows("reservations"), [])
        self.assertEqual(self._rows("attempts"), [])
        self.assertEqual([row["event"] for row in self._rows("audit_events")],
                         ["admission_requested", "admission_denied"] * 2)

    def test_forged_rehashed_and_stale_plans_are_rejected(self):
        plan, _, _ = self._scenario()
        original = plan.document()
        for field in ("executable", "implementation_sha256"):
            forged = deepcopy(original)
            forged["checks"][0][field] = True if field == "executable" else "f" * 64
            del forged["plan_id"]
            forged["plan_id"] = "sha256-" + digest(PLAN_SCHEMA + "/v1", forged)
            self.assertEqual(self._request(forged).reason, "invalid_or_stale_plan")
        self.policy_data["generation"] += 1
        self.assertEqual(self._request(original).reason, "invalid_or_stale_plan")
        self.assertEqual(self._rows("reservations"), [])

    def test_invalid_scope_references_and_malformed_inputs_are_rejected(self):
        scenario = self._scenario()
        other = deepcopy(self.environment_data)
        other["targets"][0]["fixture_sha256"] = "a" * 64
        target, = parse_environments(other).targets
        with self.assertRaises(InvalidInput):
            _scope_for(scenario[0], scenario[1], target)
        self.assertEqual(self._request(["forged"]).reason, "invalid_or_stale_plan")
        with self.assertRaises(InvalidInput):
            self.ledger.recover("../not-a-reservation")
        self.assertEqual(self._rows("reservations"), [])

    def test_audit_history_rejects_mutation_and_replacement(self):
        self._reserve_fixture()
        original = self._rows("audit_events")
        for query in (
            "UPDATE audit_events SET reason = NULL",
            "DELETE FROM audit_events",
            """INSERT OR REPLACE INTO audit_events (event_id, recorded_at, event)
               VALUES (1, 'replacement', 'admission_requested')""",
        ):
            with self.assertRaises(sqlite3.IntegrityError):
                with self.ledger._operation() as db:
                    db.execute(query)
        self.assertEqual(self._rows("audit_events"), original)

    def test_rejects_symlink_insecure_mode_and_unrecognized_database(self):
        directory = self.output / "admission"
        directory.mkdir(parents=True, mode=0o700)
        self.output.chmod(0o700)
        path = directory / DATABASE
        path.symlink_to(EXAMPLES / "blocked-plan.json")
        with self.assertRaises(InvalidInput):
            self._rows("reservations")
        path.unlink()
        path.touch(mode=0o644)
        path.chmod(0o644)
        with self.assertRaises(InvalidInput):
            self._rows("reservations")
        path.chmod(0o600)
        with closing(sqlite3.connect(path, autocommit=True)) as unrelated:
            unrelated.execute("CREATE TABLE unrelated (value TEXT)")
        with self.assertRaises(InvalidInput):
            self._rows("reservations")

    def test_failed_admission_does_not_touch_evidence_or_review(self):
        history = self.output / "evidence" / "synthetic-history.json"
        history.parent.mkdir(parents=True)
        self.output.chmod(0o700)
        history.write_bytes(b'{"synthetic_history":true}\n')
        review = ReviewDecision(status=ReviewStatus.OPEN, reviewer="Synthetic reviewer")
        decisions = {"V-222585": review}
        before = evidence_json(matrix(self.registry, reviews=decisions))
        self.assertEqual(self._request({"arbitrary": "synthetic-secret"}).status, "denied")
        self.assertEqual(history.read_bytes(), b'{"synthetic_history":true}\n')
        self.assertEqual(evidence_json(matrix(self.registry, reviews=decisions)), before)
        self.assertNotIn(b"synthetic-secret", evidence_json(self._rows("audit_events")))

    def test_cli_valid_request_exits_denied_and_creates_no_reservation(self):
        args = ["admission-request", "--plan", str(EXAMPLES / "blocked-plan.json"),
                "--registrations", str(EXAMPLES / "registrations.json"), "--approval-policy",
                str(EXAMPLES / "unsigned-policy.json"), "--environments", str(EXAMPLES / "environments.json"),
                "--check", "synthetic.echo", "--target", "disposable-fixture"]
        with redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(main(args), 3)
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(json.loads(stdout.getvalue())["reason"], "approval_verification_unavailable")
        self.assertEqual(self._rows("reservations"), [])
