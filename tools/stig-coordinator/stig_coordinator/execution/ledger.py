"""Transactional admission records. Production requests can only be denied."""
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import fcntl
import os
import sqlite3
import stat

from .. import storage
from ..integration import evidence_json
from ..validation import InvalidInput, open_directory, string
from .contracts import Limits, Source, digest, identifier
from .planner import compile_plan

DATABASE = "ledger.sqlite3"
APPLICATION_ID = 0x53544947
SCHEMA_VERSION = 1

_SCHEMA = (
    """CREATE TABLE reservations (
        reservation_id TEXT PRIMARY KEY,
        target_id TEXT NOT NULL,
        plan_id TEXT NOT NULL,
        policy_generation INTEGER NOT NULL CHECK (policy_generation > 0),
        policy_sha256 TEXT NOT NULL,
        scope_json TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('reserved', 'active', 'quarantined', 'cancelled')),
        created_at TEXT NOT NULL,
        UNIQUE (reservation_id, target_id)
    ) STRICT""",
    """CREATE TABLE target_leases (
        target_id TEXT PRIMARY KEY,
        reservation_id TEXT NOT NULL UNIQUE,
        expires_at TEXT,
        FOREIGN KEY (reservation_id, target_id) REFERENCES reservations(reservation_id, target_id)
    ) STRICT""",
    """CREATE TABLE attempts (
        reservation_id TEXT PRIMARY KEY REFERENCES reservations(reservation_id),
        state TEXT NOT NULL CHECK (state IN ('potentially_active', 'quarantined')),
        recorded_at TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE audit_events (
        event_id INTEGER PRIMARY KEY,
        recorded_at TEXT NOT NULL,
        event TEXT NOT NULL CHECK (event IN (
            'admission_requested', 'admission_denied', 'reservation_requested',
            'reservation_created', 'reservation_duplicate', 'reservation_conflict',
            'reservation_cancelled', 'cancellation_denied', 'recovery_blocked'
        )),
        reason TEXT CHECK (reason IN (
            'invalid_or_stale_plan', 'unknown_check', 'approval_verification_unavailable',
            'target_reserved', 'state_requires_broker', 'broker_confirmation_required',
            'no_worker_recorded', 'reservation_cancelled'
        )),
        reservation_id TEXT REFERENCES reservations(reservation_id),
        plan_id TEXT,
        runner_check_id TEXT,
        state_before TEXT CHECK (state_before IN ('reserved', 'active', 'quarantined', 'cancelled')),
        state_after TEXT CHECK (state_after IN ('reserved', 'active', 'quarantined', 'cancelled'))
    ) STRICT""",
    """CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_events
        BEGIN SELECT RAISE(ABORT, 'audit history is append-only'); END""",
    """CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_events
        BEGIN SELECT RAISE(ABORT, 'audit history is append-only'); END""",
    """CREATE TRIGGER release_cancelled_only BEFORE DELETE ON target_leases
        WHEN (SELECT state FROM reservations WHERE reservation_id = OLD.reservation_id) <> 'cancelled'
        BEGIN SELECT RAISE(ABORT, 'active or unresolved lease cannot be released'); END""",
)


@dataclass(frozen=True)
class ReservationScope:
    plan_id: str
    policy_generation: int
    policy_sha256: str
    registry_sha256: str
    runner_check_id: str
    registration_sha256: str
    implementation_version: str
    implementation_sha256: str
    source: Source
    target_id: str
    target_sha256: str
    fixture_sha256: str
    profile_id: str
    profile_sha256: str
    pytest_node_ids: tuple[str, ...]
    entrypoint_id: str | None
    required_capabilities: tuple[str, ...]
    requested_limits: Limits

    @property
    def reservation_id(self):
        return "sha256-" + digest("stig-admission-scope/v2", asdict(self))


@dataclass(frozen=True)
class LedgerResult:
    status: str
    reason: str | None = None
    reservation_id: str | None = None
    state: str | None = None
    executable: bool = False


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def _private_file(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
            info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o777 != 0o600):
        raise InvalidInput("Ledger requires private, singly linked regular database files")


def _check_sidecars(directory):
    for suffix in ("-journal", "-wal", "-shm"):
        try:
            info = os.stat(DATABASE + suffix, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            continue
        if suffix != "-journal":
            raise InvalidInput("Unsupported ledger journal mode")
        _private_file(info)


def _prepare_database(directory):
    # A concurrent opener must not mistake the temporary publication link for an
    # unexpected hard link. Release this bootstrap lock before SQLite locking.
    fcntl.flock(directory, fcntl.LOCK_EX)
    try:
        try:
            info = os.stat(DATABASE, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            # Publish only after closing the staging descriptor. Closing an
            # auxiliary descriptor on a live DB could drop SQLite's POSIX locks.
            storage._publish_file(directory, DATABASE, b"")
            info = os.stat(DATABASE, dir_fd=directory, follow_symlinks=False)
        _private_file(info)
        _check_sidecars(directory)
        return info
    finally:
        fcntl.flock(directory, fcntl.LOCK_UN)


def _initialize(db):
    application_id = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if (application_id, version) == (APPLICATION_ID, SCHEMA_VERSION):
        return
    if application_id or version or db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
        raise InvalidInput("Unrecognized admission database or schema version")
    for statement in _SCHEMA:
        db.execute(statement)
    db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
    db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _audit(db, event, *, reason=None, reservation_id=None, plan_id=None, check_id=None,
           state_before=None, state_after=None):
    db.execute(
        """INSERT INTO audit_events (
               recorded_at, event, reason, reservation_id, plan_id, runner_check_id, state_before, state_after
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (_utc_now(), event, reason, reservation_id, plan_id, check_id, state_before, state_after),
    )


def _scope_for(plan, check, target):
    """Project a recompiled plan into a scope. This function confers no authority."""
    if (target.target_id != plan.target_id or target.sha256 != plan.target_sha256 or
            target.profile_id != plan.profile_id or plan.profile_sha256 is None or check not in plan.checks):
        raise InvalidInput("Reservation scope conflicts with the compiled plan")
    return ReservationScope(
        plan.document()["plan_id"], plan.policy_generation, plan.policy_sha256, plan.registry_sha256,
        check.runner_check_id, check.registration_sha256, check.implementation_version,
        check.implementation_sha256, check.source, target.target_id, target.sha256,
        target.fixture_sha256, plan.profile_id, plan.profile_sha256, check.pytest_node_ids,
        check.entrypoint_id, check.required_capabilities, check.requested_limits,
    )


def _record_reservation(db, plan, check, target):
    """Storage primitive for a future authorized caller. Only tests call it in Stage 3B.2."""
    scope = _scope_for(plan, check, target)
    identity = scope.reservation_id
    audit_fields = {"plan_id": scope.plan_id, "check_id": scope.runner_check_id}
    _audit(db, "reservation_requested", **audit_fields)
    existing = db.execute(
        """SELECT state, scope_json, plan_id, policy_generation, policy_sha256
           FROM reservations WHERE reservation_id = ?""", (identity,)
    ).fetchone()
    scope_json = evidence_json(asdict(scope)).decode("utf-8")
    if existing:
        if (existing["scope_json"] != scope_json or existing["plan_id"] != scope.plan_id or
                existing["policy_generation"] != scope.policy_generation or
                existing["policy_sha256"] != scope.policy_sha256):
            raise InvalidInput("Existing reservation conflicts with its scope")
        _audit(db, "reservation_duplicate", reservation_id=identity, **audit_fields)
        return LedgerResult("duplicate", reservation_id=identity, state=existing["state"])
    lease = db.execute(
        "SELECT reservation_id FROM target_leases WHERE target_id = ?", (scope.target_id,)
    ).fetchone()
    if lease:
        _audit(db, "reservation_conflict", reason="target_reserved",
               reservation_id=lease["reservation_id"], **audit_fields)
        return LedgerResult("deferred", "target_reserved")
    db.execute(
        """INSERT INTO reservations VALUES (?, ?, ?, ?, ?, ?, 'reserved', ?)""",
        (identity, scope.target_id, scope.plan_id, scope.policy_generation,
         scope.policy_sha256, scope_json, _utc_now()),
    )
    db.execute("INSERT INTO target_leases (target_id, reservation_id) VALUES (?, ?)",
               (scope.target_id, identity))
    _audit(db, "reservation_created", reservation_id=identity, state_after="reserved", **audit_fields)
    return LedgerResult("reserved", reservation_id=identity, state="reserved")


class AdmissionLedger:
    """Use only the fixed coordinator database. There is no production reserve API."""

    @contextmanager
    def _operation(self):
        output = storage.OUTPUT
        with (open_directory(output.parent) as parent,
              storage._private_directory(parent, output.name) as root,
              storage._private_directory(root, "admission") as directory):
            original = _prepare_database(directory)
            path = output / "admission" / DATABASE
            with closing(sqlite3.connect(path.as_uri() + "?mode=rw&cache=private", uri=True,
                                         autocommit=True, timeout=5)) as db:
                observed = os.stat(DATABASE, dir_fd=directory, follow_symlinks=False)
                if (original.st_dev, original.st_ino) != (observed.st_dev, observed.st_ino):
                    raise InvalidInput("Ledger database identity changed during open")
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys = ON")
                db.execute("PRAGMA recursive_triggers = ON")
                db.execute("PRAGMA trusted_schema = OFF")
                if db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                    raise InvalidInput("Unsupported ledger journal mode")
                db.execute("PRAGMA synchronous = FULL")
                with _transaction(db):
                    _initialize(db)
                    yield db

    def request(self, submitted, registry, registrations, *, policy, environments,
                check_id, target_id, profile_id=None):
        """Compare the whole submitted plan to current inputs, then deny admission."""
        identifier(check_id)
        current = compile_plan(
            registry, registrations, policy=policy, environments=environments,
            target_id=target_id, profile_id=profile_id,
        ).document()
        try:
            matches = isinstance(submitted, dict) and evidence_json(submitted) == evidence_json(current)
        except (ValueError, TypeError, RecursionError):
            matches = False
        plan_id = current["plan_id"] if matches else None
        known = matches and any(item["runner_check_id"] == check_id for item in current["checks"])
        if not matches:
            reason = "invalid_or_stale_plan"
        elif not known:
            reason = "unknown_check"
        else:
            reason = "approval_verification_unavailable"
        with self._operation() as db:
            fields = {"plan_id": plan_id, "check_id": check_id if known else None}
            _audit(db, "admission_requested", **fields)
            _audit(db, "admission_denied", reason=reason, **fields)
        return LedgerResult("denied", reason)

    def cancel(self, reservation_id):
        """Release only a proposed reservation with no handoff or attempt."""
        with self._operation() as db:
            row = _reservation(db, reservation_id)
            has_attempt = db.execute(
                "SELECT 1 FROM attempts WHERE reservation_id = ?", (reservation_id,)
            ).fetchone()
            if row["state"] != "reserved" or has_attempt:
                reason = ("reservation_cancelled" if row["state"] == "cancelled" else "state_requires_broker")
                _audit(db, "cancellation_denied", reason=reason, reservation_id=reservation_id)
                return LedgerResult("denied", reason, reservation_id, row["state"])
            db.execute("UPDATE reservations SET state = 'cancelled' WHERE reservation_id = ?", (reservation_id,))
            db.execute("DELETE FROM target_leases WHERE reservation_id = ?", (reservation_id,))
            _audit(db, "reservation_cancelled", reservation_id=reservation_id,
                   state_before="reserved", state_after="cancelled")
            return LedgerResult("cancelled", reservation_id=reservation_id, state="cancelled")

    def recover(self, reservation_id):
        """Quarantine possible handoffs. Expiry and restart never imply termination."""
        with self._operation() as db:
            row = _reservation(db, reservation_id)
            attempt = db.execute("SELECT 1 FROM attempts WHERE reservation_id = ?", (reservation_id,)).fetchone()
            previous = state = row["state"]
            if state in ("active", "quarantined") or attempt:
                state = "quarantined"
                db.execute("UPDATE reservations SET state = ? WHERE reservation_id = ?", (state, reservation_id))
                db.execute("UPDATE attempts SET state = ? WHERE reservation_id = ?", (state, reservation_id))
                reason = "broker_confirmation_required"
            else:
                reason = "reservation_cancelled" if state == "cancelled" else "no_worker_recorded"
            _audit(db, "recovery_blocked", reason=reason, reservation_id=reservation_id,
                   state_before=previous, state_after=state)
            return LedgerResult("blocked", reason, reservation_id, state)


def _reservation(db, reservation_id):
    string(reservation_id, r"sha256-[0-9a-f]{64}")
    row = db.execute("SELECT state FROM reservations WHERE reservation_id = ?", (reservation_id,)).fetchone()
    if row is None:
        raise InvalidInput("Unknown reservation")
    return row
