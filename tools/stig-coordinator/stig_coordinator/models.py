"""Canonical version 1 records. The adapter has no review mutation path."""
from dataclasses import dataclass
from enum import StrEnum

class Outcome(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    ERROR = "ERROR"
    SKIPPED = "SKIPPED"


class Coverage(StrEnum):
    NONE = "none"
    PARTIAL = "partial"
    COMPLETE = "complete"


class Completeness(StrEnum):
    PENDING = "pending"
    INSUFFICIENT = "insufficient"
    COMPLETE = "complete"


class Applicability(StrEnum):
    UNDETERMINED = "undetermined"
    APPLICABLE = "applicable"
    INAPPLICABLE = "inapplicable"


class ReviewStatus(StrEnum):
    NOT_REVIEWED = "Not Reviewed"
    OPEN = "Open"
    NOT_A_FINDING = "Not a Finding"
    NOT_APPLICABLE = "Not Applicable"


@dataclass(frozen=True)
class ApplicabilityRecord:
    condition: str
    supplied_state: str
    determination: Applicability = Applicability.UNDETERMINED


@dataclass(frozen=True)
class ReviewDecision:
    status: ReviewStatus = ReviewStatus.NOT_REVIEWED
    reviewer: str | None = None
    reviewed_at: str | None = None
    rationale: str | None = None
    evidence_ids: tuple[str, ...] = ()
    deployment_scope: str | None = None


@dataclass(frozen=True)
class RegisteredCheck:
    runner_check_id: str
    implementation_sha256: str
    control_id: str
    pytest_node_ids: tuple[str, ...]


@dataclass(frozen=True)
class ExecutionApproval:
    runner_check_id: str
    implementation_sha256: str
    profile_id: str
    approval_ref: str


@dataclass(frozen=True)
class ExecutionPolicy:
    approvals: tuple[ExecutionApproval, ...] = ()


INITIAL_POLICY = ExecutionPolicy()


@dataclass(frozen=True)
class TestObservation:
    pytest_node_id: str
    outcome: Outcome
    observed: str


@dataclass(frozen=True)
class MachineEvidence:
    control_id: str
    outcome: Outcome
    coverage: Coverage
    evidence_completeness: Completeness
    scope: str
    observations: tuple[TestObservation, ...]
    missing_pytest_node_ids: tuple[str, ...]
    rule_id: str
