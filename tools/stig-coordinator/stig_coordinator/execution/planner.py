"""Compile immutable, fail-closed plans without loading check artifacts."""
from dataclasses import asdict, dataclass

from .contracts import (
    BenchmarkBinding, ControlBinding, Environments, Limits, Profile, Registration, Source, Target,
    digest, identifier,
)
from .policy import Policy, approval_status

PLAN_SCHEMA = "stig-immutable-execution-plan"


@dataclass(frozen=True)
class Decision:
    status: str
    reason: str


@dataclass(frozen=True)
class PlanCheck:
    runner_check_id: str
    registration_sha256: str
    controls: tuple[ControlBinding, ...]
    benchmark: BenchmarkBinding
    verification_method: str
    implementation_version: str
    implementation_sha256: str
    source: Source
    pytest_node_ids: tuple[str, ...]
    entrypoint_id: str | None
    required_capabilities: tuple[str, ...]
    expected_evidence: tuple[str, ...]
    permitted_target_type: str
    requested_limits: Limits
    decision: Decision
    registered: bool = True
    approved: bool = False
    executable: bool = False
    effective_limits: Limits | None = None


@dataclass(frozen=True)
class PlanControl:
    control_id: str
    mode: str
    status: str
    runner_check_ids: tuple[str, ...]
    candidate_group_id: str | None
    manual_review_required: bool = True
    approved_runner_check_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExecutionPlan:
    registry_source_commit: str
    registry_sha256: str
    policy_sha256: str
    policy_generation: int
    target_id: str | None
    target_sha256: str | None
    profile_id: str | None
    profile_sha256: str | None
    checks: tuple[PlanCheck, ...]
    controls: tuple[PlanControl, ...]

    def document(self):
        """Return a detached JSON-ready projection. The stored plan is immutable."""
        result = {
            "schema": PLAN_SCHEMA, "schema_version": 1,
            "execution_enabled": False, "executable_check_count": 0,
            "approval_verification": "unavailable",
            **asdict(self),
        }
        result["plan_id"] = "sha256-" + digest(PLAN_SCHEMA + "/v1", result)
        return result


def _decision(check: Registration, target: Target | None, profile: Profile | None,
              target_id, profile_id, policy):
    if target_id is None:
        return Decision("blocked", "target_selection_required")
    if target is None:
        return Decision("denied", "unknown_target")
    if profile is None:
        return Decision("denied", "unknown_profile")
    if profile_id != target.profile_id:
        return Decision("denied", "target_profile_mismatch")
    if target.target_type != check.permitted_target_type:
        return Decision("denied", "target_type_mismatch")
    if target.target_type != "synthetic_fixture" or not profile.supported:
        return Decision("denied", "unsupported_environment")
    if not set(check.required_capabilities) <= set(profile.capabilities):
        return Decision("denied", "profile_capabilities_mismatch")
    if not check.limits.fits(profile.limits):
        return Decision("denied", "profile_limits_exceeded")
    return Decision(*approval_status(check, target, profile, policy))


def _plan_control(control, entries):
    if entries:
        status = "denied" if all(entry.decision.status == "denied" for entry in entries) else "blocked"
    elif control.mode == "manual_review":
        status = "manual_review_required"
    elif control.candidate:
        status = "candidate_unapproved"
    else:
        status = "verification_check_unavailable"
    return PlanControl(
        control.control_id, control.mode, status, tuple(entry.runner_check_id for entry in entries),
        control.candidate.group_id if control.candidate else None,
    )


def compile_plan(registry, registrations, *, policy=Policy(), environments=Environments(),
                 target_id=None, profile_id=None):
    if target_id is not None:
        identifier(target_id)
    if profile_id is not None:
        identifier(profile_id)
    target = next((item for item in environments.targets if item.target_id == target_id), None)
    selected_profile = profile_id if profile_id is not None else (target.profile_id if target else None)
    profile = next((item for item in environments.profiles if item.profile_id == selected_profile), None)
    checks = []
    by_control = {control.control_id: [] for control in registry.controls}
    for check in sorted(registrations, key=lambda item: item.runner_check_id):
        entry = PlanCheck(
            check.runner_check_id, check.sha256, check.controls, check.benchmark,
            check.verification_method, check.implementation_version, check.implementation_sha256,
            check.source, check.pytest_node_ids, check.entrypoint_id, check.required_capabilities,
            check.expected_evidence, check.permitted_target_type, check.limits,
            _decision(check, target, profile, target_id, selected_profile, policy),
        )
        checks.append(entry)
        for control in check.controls:
            by_control[control.control_id].append(entry)
    controls = tuple(_plan_control(control, by_control[control.control_id]) for control in registry.controls)
    return ExecutionPlan(
        registry.source_commit,
        digest("pr82-registry/v1", asdict(registry)),
        policy.sha256, policy.generation, target_id, target.sha256 if target else None,
        selected_profile, profile.sha256 if profile else None, tuple(checks), controls,
    )
