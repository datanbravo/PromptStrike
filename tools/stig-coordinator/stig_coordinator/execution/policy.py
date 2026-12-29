"""Approval claims and binding checks. No signature verifier is provisioned."""
from base64 import b64decode
from dataclasses import asdict, dataclass
from datetime import datetime

from ..validation import SHA256, InvalidInput, array, choice, fields, string, unique
from .contracts import (
    Limits, Source, capabilities, digest, envelope, identifier, implementation_version,
    index, parse_limits, parse_source,
)

POLICY_SCHEMA = "stig-execution-approval-policy"
APPROVAL_SCHEMA = "stig-execution-approval"


@dataclass(frozen=True)
class Signature:
    key_id: str
    algorithm: str
    value: str


@dataclass(frozen=True)
class ApprovalClaim:
    approval_id: str
    runner_check_id: str
    registration_sha256: str
    implementation_version: str
    implementation_sha256: str
    source: Source
    target_id: str
    target_sha256: str
    profile_id: str
    profile_sha256: str
    permitted_capabilities: tuple[str, ...]
    limits: Limits
    authority_id: str
    not_before: str
    expires_at: str
    signatures: tuple[Signature, ...]


@dataclass(frozen=True)
class Policy:
    generation: int = 1
    approvals: tuple[ApprovalClaim, ...] = ()
    revoked_approval_ids: tuple[str, ...] = ()

    @property
    def sha256(self):
        return digest(POLICY_SCHEMA + "/v1", asdict(self))


def _signature(row):
    fields(row, ("key_id", "algorithm", "value"))
    value = string(row["value"], r"[A-Za-z0-9+/]{86}==", limit=88)
    if len(b64decode(value, validate=True)) != 64:
        raise InvalidInput("Invalid signature encoding")
    return Signature(identifier(row["key_id"]), choice(row["algorithm"], ("ed25519",)), value)


def _utc(value):
    string(value, r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
    try:
        return datetime.fromisoformat(value)
    except ValueError as error:
        raise InvalidInput("Invalid approval validity timestamp") from error


def _approval(row):
    envelope(row, APPROVAL_SCHEMA, (
        "approval_id", "runner_check_id", "registration_sha256", "implementation_version",
        "implementation_sha256", "source", "target", "isolation_profile", "permitted_capabilities",
        "limits", "authority_id", "validity", "signatures",
    ))
    target = fields(row["target"], ("id", "sha256"))
    profile = fields(row["isolation_profile"], ("id", "sha256"))
    validity = fields(row["validity"], ("not_before", "expires_at"))
    if _utc(validity["not_before"]) >= _utc(validity["expires_at"]):
        raise InvalidInput("Invalid approval validity interval")
    return ApprovalClaim(
        identifier(row["approval_id"]), string(row["runner_check_id"], r"[a-z][a-z0-9_.-]+", limit=96),
        string(row["registration_sha256"], SHA256), implementation_version(row["implementation_version"]),
        string(row["implementation_sha256"], SHA256), parse_source(row["source"]),
        identifier(target["id"]), string(target["sha256"], SHA256),
        identifier(profile["id"]), string(profile["sha256"], SHA256),
        capabilities(row["permitted_capabilities"]), parse_limits(row["limits"]),
        identifier(row["authority_id"]), validity["not_before"], validity["expires_at"],
        index(tuple(_signature(item) for item in array(row["signatures"], 8)), lambda item: item.key_id),
    )


def parse_policy(value):
    envelope(value, POLICY_SCHEMA, ("generation", "approvals", "revoked_approval_ids"))
    generation = value["generation"]
    if type(generation) is not int or not 1 <= generation <= 2**31 - 1:
        raise InvalidInput("Invalid approval policy generation")
    approvals = index(tuple(_approval(row) for row in array(value["approvals"], 256)),
                      lambda item: item.approval_id)
    revoked = tuple(sorted(unique(identifier(item) for item in array(value["revoked_approval_ids"], 256))))
    return Policy(generation, approvals, revoked)


def approval_status(check, target, profile, policy):
    """Compare claims for diagnostics only. No matching claim grants authority."""
    for_check = [item for item in policy.approvals if item.runner_check_id == check.runner_check_id]
    if not for_check:
        return "blocked", "approval_missing"
    for_target = [item for item in for_check if item.target_id == target.target_id]
    if not for_target:
        return "denied", "approval_target_mismatch"
    matching = [item for item in for_target if item.profile_id == profile.profile_id]
    if not matching:
        return "denied", "approval_profile_mismatch"
    active = [item for item in matching if item.approval_id not in policy.revoked_approval_ids]
    if not active:
        return "denied", "approval_revoked"
    if len(active) != 1:
        return "denied", "conflicting_approval_claims"
    claim = active[0]
    if (claim.implementation_version, claim.implementation_sha256) != (
            check.implementation_version, check.implementation_sha256):
        return "denied", "approval_implementation_mismatch"
    if claim.source != check.source:
        return "denied", "approval_source_mismatch"
    if claim.target_sha256 != target.sha256:
        return "denied", "approval_target_mismatch"
    if claim.profile_sha256 != profile.sha256:
        return "denied", "approval_profile_mismatch"
    if claim.registration_sha256 != check.sha256:
        return "denied", "approval_registration_mismatch"
    permitted = set(claim.permitted_capabilities)
    if not set(check.required_capabilities) <= permitted <= set(profile.capabilities):
        return "denied", "approval_capabilities_mismatch"
    if not check.limits.fits(claim.limits) or not claim.limits.fits(profile.limits):
        return "denied", "approval_limits_mismatch"
    return "blocked", "approval_verification_unavailable"
