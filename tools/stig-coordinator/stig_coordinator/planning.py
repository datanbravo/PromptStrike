"""Read-only registration validation and control planning."""
from dataclasses import asdict

from .models import Completeness, Coverage, INITIAL_POLICY, RegisteredCheck, ReviewDecision
from .validation import SHA256, InvalidInput, array, fields, pytest_node, string, unique, version_one


def parse_registrations(value, registry):
    fields(value, ("schema", "schema_version", "checks"))
    if value["schema"] != "stig-check-registrations":
        raise InvalidInput("Unexpected registration schema")
    version_one(value["schema_version"])
    controls = {control.control_id for control in registry.controls}
    checks = []
    for row in array(value["checks"], 256):
        fields(row, ("runner_check_id", "implementation_sha256", "control_id", "pytest_node_ids"))
        control_id = string(row["control_id"], r"V-[0-9]+")
        if control_id not in controls:
            raise InvalidInput("Registration references an unknown control")
        nodes = unique(pytest_node(node) for node in array(row["pytest_node_ids"], 128))
        if not nodes:
            raise InvalidInput("A registration must identify at least one test")
        checks.append(RegisteredCheck(
            string(row["runner_check_id"], r"[a-z][a-z0-9_.-]+"),
            string(row["implementation_sha256"], SHA256), control_id, nodes,
        ))
    unique(check.runner_check_id for check in checks)
    unique(node for check in checks for node in check.pytest_node_ids)
    return tuple(sorted(checks, key=lambda check: check.runner_check_id))


def _header(schema, registry):
    return {
        "schema": schema, "schema_version": 1, "srs_section": "3.4.2",
        "registry_source_commit": registry.source_commit,
        "benchmark_selection": registry.benchmark_selection,
        "metadata_status": "supplied_unverified",
        "registry_publication": "structured_fields_only",
        "control_count": len(registry.controls),
    }


def _published_candidate(candidate):
    if candidate is None:
        return None
    return {
        "group_id": candidate.group_id,
        "source_commit": candidate.source_commit,
        "pytest_node_ids": candidate.pytest_node_ids,
        "approval": candidate.approval,
    }


def _published_control(control):
    """Project validated identifiers and enums, excluding contributor prose and locations."""
    benchmark = control.benchmark
    return {
        "control_id": control.control_id,
        "benchmark": {
            "family": benchmark.family,
            "name": benchmark.name,
            "version": benchmark.version,
            "benchmark_date": benchmark.benchmark_date,
            "archive_sha256": benchmark.archive_sha256,
            "archive_verification": "unverified",
        },
        "rule_id": control.rule_id,
        "stig_check_id": control.stig_check_id,
        "stig_fix_id": control.stig_fix_id,
        "severity": control.severity,
        "owner_confirmation": control.owner_confirmation,
        "applicability": {
            "supplied_state": control.applicability.supplied_state,
            "determination": control.applicability.determination,
        },
        "procedure_id": control.procedure_id,
        "mode": control.mode,
        "supplemental_evidence_ids": control.supplemental_evidence_ids,
        "candidate": _published_candidate(control.candidate),
        "approved_runner_check_ids": [],
    }


def plan(registry, registrations=()):
    result = _header("stig-execution-plan", registry)
    result["execution_policy"] = {
        "schema": "stig-execution-policy", "schema_version": 1,
        "approvals": [asdict(item) for item in INITIAL_POLICY.approvals],
    }
    result["controls"] = []
    for control in registry.controls:
        registered = [asdict(check) for check in registrations if check.control_id == control.control_id]
        if registered:
            status = "registered_unapproved"
        elif control.candidate:
            status = "candidate_unapproved"
        elif control.mode == "manual_review":
            status = "manual_review_required"
        else:
            status = "verification_check_unavailable"
        result["controls"].append({
            "control_id": control.control_id,
            "mode": control.mode,
            "status": status,
            "manual_review_required": True,
            "candidate": _published_candidate(control.candidate),
            "registered_checks": registered,
            "approved_runner_check_ids": [],
        })
    return result


def matrix(registry, *, evidence=None, reviews=None):
    observations = {row.control_id: row for row in evidence.controls} if evidence else {}
    reviews = {} if reviews is None else reviews
    result = _header("stig-control-matrix", registry)
    result["controls"] = []
    for control in registry.controls:
        row = _published_control(control)
        observed = observations.get(control.control_id)
        row["machine"] = asdict(observed) if observed else {
            "outcome": None, "coverage": Coverage.NONE, "evidence_completeness": Completeness.PENDING,
            "scope": None, "observations": [], "missing_pytest_node_ids": [],
        }
        row["review"] = asdict(reviews.get(control.control_id, ReviewDecision()))
        result["controls"].append(row)
    if evidence:
        result["machine_evidence_provenance"] = {
            "schema": evidence.schema,
            "schema_version": evidence.schema_version,
            "owner": evidence.owner,
            "repository_commit": evidence.repository_commit,
            "working_tree_dirty": evidence.working_tree_dirty,
            "tested_source_sha256": evidence.tested_source_sha256,
            "benchmark_sha256": evidence.benchmark_sha256,
            "junit_sha256": evidence.junit_sha256,
            "verification": "supplied_unverified",
        }
    return result
