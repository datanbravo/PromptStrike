"""Combine reconciled contributor artifacts and explicitly reported browser claims."""
from collections import Counter
import hashlib

from .contributor import inspect_evidence
from .integration import evidence_json
from .models import Completeness, Outcome, ReviewStatus
from .reporting import matrix_csv
from .validation import SHA256, InvalidInput, array, choice, fields, load_json, read_local, string, version_one

BROWSER_CONTROLS = frozenset({"V-222554", "V-222601", "V-222602"})
BROWSER_SUPPORT = ("original_browser_results", "exact_test_ids", "source_commit_and_snapshot",
                   "browser_and_target_metadata")
MAX_BROWSER_ARTIFACT_BYTES = 32 * 1024 * 1024


def _outcome_counts(report):
    """Count reported control outcomes, including explicit zeros for every category."""
    counts = {status.value: 0 for status in Outcome}
    for row in report["controls"]:
        outcome = row["machine"]["outcome"]
        if outcome is not None:
            counts[outcome] += 1
    return counts


def _review_counts(report):
    """Review findings remain separate; this offline exporter cannot set them."""
    counts = {status.value: 0 for status in ReviewStatus}
    for row in report["controls"]:
        counts[row["review"]["status"]] += 1
    return counts


def _status_summary(report):
    return {
        "schema": "stig-status-summary", "schema_version": 1,
        "control_count": len(report["controls"]),
        "machine_outcomes": report["machine_outcome_counts"],
        "no_machine_result": report["status_counts"].get("no_machine_result", 0),
        "evidence_statuses": report["status_counts"],
        "human_findings": report["review_status_counts"],
        "human_review_authority": "independent_authorized_reviewer",
        "findings_automatically_derived_from_machine_results": False,
        "execution_authorized": False,
        "source_provenance": report["source_provenance"],
    }


def _evidence_index(report, artifacts):
    """Index published files and scoped control-to-evidence references, not raw evidence."""
    return {
        "schema": "stig-evidence-index", "schema_version": 1,
        "scope": "offline_contributor_review",
        "receipt_id": report["receipt_id"],
        "verification_id": report["verification_id"],
        "artifact_integrity": report["artifact_integrity"],
        "source_provenance": report["source_provenance"],
        "control_evidence": [
            {
                "control_id": row["control_id"],
                "machine_outcome": row["machine"]["outcome"],
                "integration_status": row["integration_status"],
                "evidence": row.get("evidence", {}),
                "human_review_status": row["review"]["status"],
            }
            for row in report["controls"] if row["machine"]["outcome"] is not None
        ],
        "artifacts": [
            {"path": name, "sha256": hashlib.sha256(content).hexdigest(), "size": len(content)}
            for name, content in sorted(artifacts.items())
        ],
    }


def _browser_artifact(path, sha256):
    if path is None and sha256 is None:
        return None
    if path is None or sha256 is None:
        raise InvalidInput("Browser artifact and expected SHA-256 must be supplied together")
    string(sha256, SHA256)
    if hashlib.sha256(read_local(path, MAX_BROWSER_ARTIFACT_BYTES)).hexdigest() != sha256:
        raise InvalidInput("Browser artifact SHA-256 does not match")
    return {"sha256": sha256, "integrity": "digest_matched", "case_reconciliation": "pending",
            "provenance": "unverified"}


def _browser_claims(path, registry):
    """Read coordinator report annotations without accepting executable evidence."""
    value = fields(load_json(path), ("schema", "schema_version", "source", "controls"))
    choice(value["schema"], ("stig-reported-browser-results",))
    version_one(value["schema_version"])
    choice(value["source"], ("team_status_update",))
    controls = {row.control_id: row for row in registry.controls}
    claims = {}
    for row in array(value["controls"], len(BROWSER_CONTROLS)):
        fields(row, ("control_id", "rule_id", "stig_check_id", "outcome"))
        control_id = choice(row["control_id"], BROWSER_CONTROLS)
        if control_id in claims:
            raise InvalidInput("Duplicate reported browser control")
        control = controls[control_id]
        if (row["rule_id"], row["stig_check_id"]) != (control.rule_id, control.stig_check_id):
            raise InvalidInput("Reported browser identifiers conflict with the registry")
        claims[control_id] = choice(row["outcome"], ("PASS", "FAIL", "ERROR", "SKIPPED"))
    if not claims:
        raise InvalidInput("Browser status update must contain at least one control")
    return claims


def _summary(report):
    rows = report["controls"]
    scoped = [row for row in rows if row["machine"]["outcome"] is not None]
    reviewed = sum(row["review"]["status"] != ReviewStatus.NOT_REVIEWED for row in rows)
    counts = report["status_counts"]
    lines = [
        "# PromptStrike STIG evidence review", "",
        f"The registry lists {len(rows)} controls. {len(scoped)} have reported machine outcomes, "
        f"{counts.get('no_machine_result', 0)} have no machine outcome, and {reviewed} have completed human reviews. "
        "Production admission remains denied.", "",
        "## Reported machine outcomes (controls)", "",
        "| PASS | FAIL | ERROR | SKIPPED | No machine result |", "|---:|---:|---:|---:|---:|",
        "| " + " | ".join(str(report["machine_outcome_counts"][status.value]) for status in Outcome) +
        f" | {counts.get('no_machine_result', 0)} |", "",
        "These counts summarize reported scoped machine results, not STIG compliance findings. "
        "The independent reviewer has not issued any final findings.", "",
        "| Control | Official Check ID | Contributor | Machine outcome | Evidence status | Human review |",
        "|---|---|---|---|---|---|",
    ]
    labels = {
        "supporting_artifacts_reconciled": "JUnit and listed source files match",
        "junit_reconciled_support_incomplete": "JUnit matches, supporting evidence incomplete",
        "reported_only": "Reported only",
    }
    for row in scoped:
        lines.append(
            f"| {row['control_id']} | {row['stig_check_id']} | {row['contributor']} | {row['machine']['outcome']} | "
            f"{labels[row['integration_status']]} | {row['review']['status']} |"
        )
    lines.extend(["", "## Evidence and remaining gaps", ""])
    for label, key in (("JUnit", "junit"), ("Source files", "source_snapshot")):
        item = report["artifact_integrity"][key]
        reason = f". {item['reason']}" if item["reason"] else ""
        lines.append(f"- Christian’s {label} status is `{item['status']}`{reason}.")
    browser = report.get("browser_artifact")
    browser_note = (
        "- The supplied browser artifact matches its expected SHA-256. Format and case reconciliation "
        "are pending, along with exact case IDs, tested source, and browser and target metadata."
        if browser else
        "- Mash’s results come from the team status update. Original browser results, exact case IDs, "
        "tested commit and source, and browser and target metadata are pending."
    )
    lines.extend([
        "- Christian’s source provenance remains unverified. File hashes establish the bytes listed in the receipt.",
        browser_note,
        "- Human findings depend on review of the full applicable STIG requirements and deployment scope.", "",
    ])
    return "\n".join(lines).encode("utf-8")


def render_review(registry, receipt, browser_claims, *, junit_path=None, source_snapshot=None,
                  browser_artifact=None, browser_sha256=None):
    report = inspect_evidence(receipt, registry, junit_path=junit_path, source_snapshot=source_snapshot)
    if not report["receipt_structure"]["valid"]:
        raise InvalidInput(report["receipt_structure"]["reason"])
    if any(item["status"] in ("missing", "invalid") for item in report["artifact_integrity"].values()):
        raise InvalidInput("Supplied contributor artifacts failed inspection. See inspect-evidence for details.")
    claims = _browser_claims(browser_claims, registry)
    browser = _browser_artifact(browser_artifact, browser_sha256)
    if browser:
        report["browser_artifact"] = browser
    for row in report["controls"]:
        control_id = row["control_id"]
        machine = row["machine"]
        if control_id in claims:
            if machine["outcome"] is not None:
                raise InvalidInput("Multiple contributors supplied an outcome for the same control")
            machine.update(outcome=claims[control_id], evidence_completeness=Completeness.INSUFFICIENT,
                           scope="Browser outcome reported in team status update")
            missing = ("browser_format_and_case_reconciliation", *BROWSER_SUPPORT[1:]) if browser else BROWSER_SUPPORT
            row.update(contributor="Mash", integration_status="reported_only", case_evidence=[],
                       evidence={"artifact_verification": {}, "missing_artifacts": missing})
        elif machine["outcome"] is not None:
            row["contributor"] = "Christian"
            artifacts = {key: item["status"] for key, item in report["artifact_integrity"].items()}
            row["evidence"] = {
                "receipt_id": report["receipt_id"], "verification_id": report["verification_id"],
                "artifact_verification": artifacts,
                "missing_artifacts": [key for key, state in artifacts.items() if state == "not_supplied"],
            }
    report["schema"] = "stig-contributor-review-matrix"
    report["status_counts"] = dict(sorted(Counter(row["integration_status"] for row in report["controls"]).items()))
    report["machine_outcome_counts"] = _outcome_counts(report)
    report["review_status_counts"] = _review_counts(report)
    artifacts = {
        "control-matrix.json": evidence_json(report),
        "control-matrix.csv": matrix_csv(report),
        "status-summary.json": evidence_json(_status_summary(report)),
        "summary.md": _summary(report),
    }
    artifacts["evidence-index.json"] = evidence_json(_evidence_index(report, artifacts))
    return artifacts
