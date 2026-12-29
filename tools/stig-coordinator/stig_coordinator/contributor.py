"""Read-only contributor evidence inspection with independent artifact status."""
from collections import Counter

from .integration import (
    ArtifactVerification, _identity, _load_receipt, _validate_junit, _verify_snapshot, _with_support,
)
from .models import Completeness
from .planning import matrix
from .validation import COMMIT, SHA256, InvalidInput, choice, fields, load_json, string, version_one

DEPLOYMENT_SCHEMA = "stig-evidence-deployment-context"
TARGET_KINDS = ("customer_reference_ova", "team_kali", "isolated_verification_worker",
                "customer_december_windows", "unconfirmed")


def _issue(error):
    cause = error
    while cause is not None:
        if isinstance(cause, FileNotFoundError):
            return {"status": "missing", "reason": "A supplied file or required snapshot member is missing"}
        cause = cause.__cause__
    # Only coordinator-generated validation messages reach the report.
    return {"status": "invalid", "reason": str(error) if isinstance(error, InvalidInput) else "Unsafe or unreadable input"}


def _check(path, verify, success):
    if path is None:
        return {"status": "not_supplied", "reason": "No local artifact was supplied"}
    try:
        verify(path)
    except (InvalidInput, OSError) as error:
        return _issue(error)
    return {"status": success, "reason": None}


def _context(path, validated):
    result = {"authenticated": False, "target_kind": None, "context_id": None}
    if path is None:
        return {**result, "status": "not_supplied", "reason": "No deployment context was supplied"}
    try:
        value = fields(load_json(path), (
            "schema", "schema_version", "receipt_sha256", "execution_commit",
            "execution_environment", "deployment",
        ))
        choice(value["schema"], (DEPLOYMENT_SCHEMA,))
        version_one(value["schema_version"])
        string(value["receipt_sha256"], SHA256)
        string(value["execution_commit"], COMMIT)
        environment = choice(value["execution_environment"], ("isolated_controlled_fixtures", *TARGET_KINDS))
        deployment = value["deployment"]
        kind = None
        if deployment is not None:
            fields(deployment, ("target_id", "kind", "release_commit", "deployment_version"))
            string(deployment["target_id"], r"[a-z][a-z0-9_.-]*", limit=96)
            kind = choice(deployment["kind"], TARGET_KINDS)
            if deployment["release_commit"] is not None:
                string(deployment["release_commit"], COMMIT)
            if deployment["deployment_version"] is not None:
                string(deployment["deployment_version"], r"[A-Za-z0-9][A-Za-z0-9_.+-]*", limit=96)
        result.update(target_kind=kind, context_id=_identity(value))
        if value["receipt_sha256"] != validated.input_sha256:
            raise InvalidInput("Deployment context receipt digest conflicts with input")
        if value["execution_commit"] != validated.evidence.repository_commit:
            raise InvalidInput("Deployment context execution commit conflicts with receipt")
        if environment != "isolated_controlled_fixtures":
            raise InvalidInput("Deployment context execution environment conflicts with fixture-only receipt")
    except (InvalidInput, OSError) as error:
        return {**result, **_issue(error)}
    return {**result, "status": "declared_unverified",
            "reason": "Context matches receipt references only; deployment identity is unauthenticated"}


def inspect_evidence(path, registry, *, junit_path=None, source_snapshot=None,
                     deployment_context=None, reviews=None):
    validated = None
    try:
        receipt, validated = _load_receipt(path, registry)
    except (InvalidInput, OSError) as error:
        structure = {"valid": False, **_issue(error)}
        junit = snapshot = {"status": "not_evaluated", "reason": "Receipt structure was not validated"}
        context = {**junit, "authenticated": False, "target_kind": None, "context_id": None}
    else:
        structure = {"valid": True, "status": "valid", "reason": None}
        junit = _check(junit_path, lambda path: _validate_junit(path, receipt, validated),
                       "digest_and_cases_verified")
        snapshot = _check(source_snapshot, lambda path: _verify_snapshot(path, validated.evidence.source_files),
                          "listed_file_hashes_verified")
        context = _context(deployment_context, validated)
        validated = _with_support(validated, ArtifactVerification(junit["status"], snapshot["status"]))
    report = matrix(registry, evidence=validated.evidence if validated else None, reviews=reviews)
    statuses = Counter()
    rows = []
    junit_verified = junit["status"] == "digest_and_cases_verified"
    for row in report["controls"]:
        machine = row["machine"]
        if machine["outcome"] is None:
            status = "no_machine_result"
        elif machine["evidence_completeness"] == Completeness.COMPLETE:
            status = "supporting_artifacts_reconciled"
        elif junit_verified:
            status = "junit_reconciled_support_incomplete"
        else:
            status = "reported_only"
        statuses[status] += 1
        rows.append({
            **row,
            "integration_status": status,
            "reported_case_counts": dict(sorted(Counter(
                case["outcome"] for case in machine["observations"]
            ).items())),
            "case_evidence": [
                {"pytest_node_id": case["pytest_node_id"], "reported_outcome": case["outcome"],
                 "junit_reconciled": junit_verified} for case in machine["observations"]
            ],
        })
    return {
        **report, "schema": "stig-contributor-integration-status", "controls": rows,
        "receipt_id": validated.receipt_id if validated else None,
        "receipt_generated_at": validated.evidence.generated_at if validated else None,
        "verification_id": validated.verification_id if validated else None,
        "receipt_structure": structure, "artifact_integrity": {"junit": junit, "source_snapshot": snapshot},
        "verified_artifact_hashes": validated.verified_artifact_hashes if validated else {},
        "source_provenance": "unverified", "deployment_context": context,
        "execution_scope": "isolated_controlled_fixtures" if validated else None,
        "status_counts": dict(sorted(statuses.items())),
    }
