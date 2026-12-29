"""Deterministic, field-allowlisted publication formats."""
import csv
from dataclasses import asdict
import hashlib
import io

from .integration import evidence_json
from .models import Completeness, Coverage, Outcome, ReviewStatus
from .planning import matrix


def verification_summary(validated):
    results = validated.evidence.controls
    if any(row.outcome == Outcome.ERROR for row in results):
        harness = "reported_error"
    elif any(row.coverage != Coverage.COMPLETE for row in results):
        harness = "incomplete"
    else:
        harness = "reported_complete"
    artifacts = asdict(validated.artifacts)
    return {
        "receipt_structure_valid": True,
        "artifact_verification": artifacts,
        "verified_artifact_hashes": validated.verified_artifact_hashes,
        "missing_artifacts": [name for name, state in artifacts.items() if state == "unavailable"],
        "harness_status": harness,
        "evidence_completeness": (
            Completeness.COMPLETE if all(row.evidence_completeness == Completeness.COMPLETE for row in results)
            else Completeness.INSUFFICIENT
        ),
        "completeness_scope": "reported_machine_verification",
        "source_authenticity": "unverified",
    }


def evidence_matrix(registry, validated, *, reviews=None):
    report = matrix(registry, evidence=validated.evidence, reviews=reviews)
    summary = verification_summary(validated)
    report["evidence_verification"] = {**summary, "verification_id": validated.verification_id}
    for row in report["controls"]:
        row["review_pending"] = row["review"]["status"] == ReviewStatus.NOT_REVIEWED
        machine = row["machine"]
        row["evidence"] = {
            "receipt_id": validated.receipt_id if machine["outcome"] is not None else None,
            "verification_id": validated.verification_id if machine["outcome"] is not None else None,
            "artifact_verification": summary["artifact_verification"] if machine["outcome"] is not None else {},
            "missing_artifacts": summary["missing_artifacts"] if machine["outcome"] is not None else [],
        }
    return report


def _csv_cell(value):
    text = "" if value is None else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\n", "\r")):
        return "'" + text
    return text


def matrix_csv(report):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow((
        "control_id", "benchmark", "benchmark_version", "rule_id", "stig_check_id", "stig_fix_id",
        "procedure_id", "supplemental_evidence_ids",
        "mode", "applicability", "reported_machine_outcome", "machine_scope", "machine_coverage",
        "machine_evidence_completeness",
        "receipt_id", "verification_id", "junit", "source_snapshot", "missing_artifacts",
        "missing_pytest_node_ids",
        "review_status", "review_pending",
    ))
    for row in report["controls"]:
        machine = row["machine"]
        evidence = row.get("evidence", {})
        artifacts = evidence.get("artifact_verification", {})
        values = (
            row["control_id"], row["benchmark"]["name"], row["benchmark"]["version"],
            row["rule_id"], row["stig_check_id"], row["stig_fix_id"],
            row["procedure_id"], ";".join(row["supplemental_evidence_ids"]), row["mode"],
            row["applicability"]["determination"], machine["outcome"], machine["scope"], machine["coverage"],
            machine["evidence_completeness"], evidence.get("receipt_id"), evidence.get("verification_id"),
            artifacts.get("junit"), artifacts.get("source_snapshot"),
            ";".join(evidence.get("missing_artifacts", ())), ";".join(machine["missing_pytest_node_ids"]),
            row["review"]["status"], row["review"]["status"] == ReviewStatus.NOT_REVIEWED,
        )
        writer.writerow(map(_csv_cell, values))
    return stream.getvalue().encode("utf-8")


def render_receipt(validated):
    """The immutable receipt record excludes filenames and raw input."""
    evidence = validated.evidence
    return {
        "schema": "stig-receipt-record", "schema_version": 1,
        "receipt_id": validated.receipt_id, "original_input_sha256": validated.input_sha256,
        "producer_schema": evidence.schema, "producer_schema_version": evidence.schema_version,
        "repository_commit": evidence.repository_commit, "benchmark_sha256": evidence.benchmark_sha256,
        "reported_junit_sha256": evidence.junit_sha256,
        "reported_source_manifest_sha256": evidence.tested_source_sha256,
    }


def render_bundle(registry, validated):
    report = evidence_matrix(registry, validated)
    machine = {
        "schema": "stig-imported-evidence", "schema_version": 1,
        "receipt_id": validated.receipt_id,
        "verification_id": validated.verification_id,
        "input_receipt_sha256": validated.input_sha256,
        "provenance": report["machine_evidence_provenance"],
        "verification": report["evidence_verification"],
        "controls": [asdict(row) for row in validated.evidence.controls],
    }
    artifacts = {
        "evidence.json": evidence_json(machine),
        "control-matrix.json": evidence_json(report),
        "control-matrix.csv": matrix_csv(report),
    }
    index = {
        "schema": "stig-evidence-index", "schema_version": 1,
        "receipt_id": validated.receipt_id, "verification_id": validated.verification_id,
        "verification": machine["verification"],
        "artifacts": [
            {"path": path, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
            for path, data in sorted(artifacts.items())
        ],
        "receipt_record": {"receipt_id": validated.receipt_id},
        "input_receipt_sha256": validated.input_sha256,
    }
    return {**artifacts, "evidence-index.json": evidence_json(index)}
