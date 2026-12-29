"""Offline CLI for evidence validation, import, and planning."""
import argparse
from dataclasses import asdict
from pathlib import Path
import sqlite3
import sys
from uuid import uuid4

from .contributor import inspect_evidence
from .demo import publish_demo, publish_demo_artifacts
from .execution import contracts
from .execution.ledger import AdmissionLedger
from .execution.planner import compile_plan
from .execution.policy import Policy, parse_policy
from .execution.preflight import DEFAULT_PROFILE, MANIFEST_SCHEMA, assess
from .integration import evidence_json, validate_receipt
from .planning import matrix, parse_registrations, plan
from .registry import DEFAULT_REGISTRY, load_registry
from .reporting import evidence_matrix, matrix_csv, verification_summary
from .review_demo import render_review
from .storage import EvidenceStore
from .validation import InvalidInput, load_json


def _artifact_options(parser):
    parser.add_argument("--junit", type=Path, help="Explicit local PR #81 JUnit XML file")
    parser.add_argument("--source-snapshot", type=Path, help="Authorized read-only source directory")


def _receipt(args, registry, path):
    return validate_receipt(
        path, registry, junit_path=args.junit, source_snapshot=args.source_snapshot,
    )


def _evidence_operation(args, registry):
    store = EvidenceStore()
    operation = uuid4().hex
    importing = args.command == "import-evidence"
    if importing:
        store.audit("import_started", operation_id=operation)
    try:
        validated = _receipt(args, registry, args.receipt)
    except InvalidInput:
        store.audit("validation_failed", operation_id=operation)
        if importing:
            store.audit("evidence_rejected", operation_id=operation)
        raise
    identity = validated.receipt_id
    audit_fields = {
        "operation_id": operation, "receipt_id": identity, "verification_id": validated.verification_id,
    }
    store.audit("validation_passed", **audit_fields)
    result = {
        "schema": "stig-evidence-validation-result", "schema_version": 1,
        "receipt_id": identity, "verification_id": validated.verification_id,
        **verification_summary(validated),
    }
    if importing:
        try:
            bundle = store.import_bundle(validated, registry)
        except (InvalidInput, OSError):
            store.audit("evidence_rejected", **audit_fields)
            raise
        store.audit("evidence_accepted", **audit_fields)
        store.audit("report_generated", **audit_fields)
        result.update(schema="stig-evidence-import-result", bundle_path=f"evidence/{bundle.name}")
    return result


def _matrix_report(args, registry):
    if args.christian_evidence is None:
        if args.junit is not None or args.source_snapshot is not None:
            raise InvalidInput("Artifact verification requires a receipt")
        return matrix(registry), {}
    store = EvidenceStore()
    operation = uuid4().hex
    try:
        validated = _receipt(args, registry, args.christian_evidence)
    except InvalidInput:
        store.audit("validation_failed", operation_id=operation)
        raise
    audit_fields = {
        "operation_id": operation, "receipt_id": validated.receipt_id,
        "verification_id": validated.verification_id,
    }
    store.audit("validation_passed", **audit_fields)
    return evidence_matrix(registry, validated), audit_fields


def _matrix_output(args, registry):
    if args.output and not args.output.endswith("." + args.format):
        raise InvalidInput("Report filename extension must match its format")
    report, audit_fields = _matrix_report(args, registry)
    content = matrix_csv(report) if args.format == "csv" else evidence_json(report)
    if args.output:
        EvidenceStore().write_report(args.output, content)
    if audit_fields or args.output:
        EvidenceStore().audit("report_generated", **(audit_fields or {"operation_id": uuid4().hex}))
    if args.output:
        print(f"output/reports/{args.output}")
    else:
        print(content.decode("utf-8"), end="")


def _plan_output(args, registry):
    manifest = load_json(args.registrations) if args.registrations else None
    advanced = (
        isinstance(manifest, dict) and manifest.get("schema") == contracts.REGISTRATION_SCHEMA
    ) or any(value is not None for value in (args.approval_policy, args.environments, args.target, args.profile))
    if advanced:
        registrations = contracts.parse_registrations(manifest, registry) if args.registrations else ()
        policy = parse_policy(load_json(args.approval_policy)) if args.approval_policy else Policy()
        environments = contracts.parse_environments(load_json(args.environments)) if args.environments else (
            contracts.Environments()
        )
        result = compile_plan(
            registry, registrations, policy=policy, environments=environments,
            target_id=args.target, profile_id=args.profile,
        ).document()
    else:
        registrations = parse_registrations(manifest, registry) if args.registrations else ()
        result = plan(registry, registrations)
    if args.output is not None:
        if not args.output.endswith(".json"):
            raise InvalidInput("Plan filename must end in .json")
        EvidenceStore().write_report(args.output, evidence_json(result))
        return {"saved_plan": f"output/reports/{args.output}"}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="stig-coordinator", description=__doc__)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY, help="PR #82 registry JSON")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("validate", "plan", "matrix"):
        sub = commands.add_parser(command)
        if command in ("validate", "matrix"):
            sub.add_argument("--christian-evidence", type=Path, help="Optional PR #81 JSON receipt")
        if command == "matrix":
            sub.add_argument("--format", choices=("json", "csv"), default="json")
            sub.add_argument("--output", help="Write a new private report under output/reports")
            _artifact_options(sub)
        if command == "plan":
            sub.add_argument("--registrations", type=Path, help="Optional registration manifest")
            sub.add_argument("--approval-policy", type=Path, help="Unverified approval-claim policy")
            sub.add_argument("--environments", type=Path, help="Declarative target and profile catalog")
            sub.add_argument("--target", help="Select an exact target ID from the catalog")
            sub.add_argument("--profile", help="Require an exact profile ID for the selected target")
            sub.add_argument("--output", help="Write a new private JSON plan under output/reports")
    for command in ("validate-evidence", "import-evidence"):
        sub = commands.add_parser(command)
        sub.add_argument("receipt", type=Path, help="Local PR #81 JSON receipt")
        _artifact_options(sub)
    inspect = commands.add_parser("inspect-evidence", help="Report contributor evidence status without writing records")
    inspect.add_argument("receipt", type=Path, help="Local PR #81 JSON receipt")
    _artifact_options(inspect)
    inspect.add_argument("--deployment-context", type=Path, help="Optional unauthenticated deployment declaration")
    admission = commands.add_parser("admission-request", help="Validate a proposed plan and record its denial")
    admission.add_argument("--plan", type=Path, required=True)
    admission.add_argument("--registrations", type=Path, required=True)
    admission.add_argument("--environments", type=Path, required=True)
    admission.add_argument("--approval-policy", type=Path)
    admission.add_argument("--check", required=True)
    admission.add_argument("--target", required=True)
    admission.add_argument("--profile")
    preflight = commands.add_parser("vm-preflight", help="Inspect the pinned QEMU profile without launching a VM")
    preflight.add_argument("--profile", type=Path, default=DEFAULT_PROFILE)
    preflight.add_argument("--manifest", type=Path)
    preflight.add_argument("--artifact-root", type=Path)
    demo = commands.add_parser("demo", help="Generate a fixture-only offline demonstration")
    demo.add_argument("--output", required=True, help="New directory name under demo-output")
    demo.add_argument("--christian-evidence", type=Path, help="Original PR #81 receipt for the contributor review")
    demo.add_argument("--browser-claims", type=Path, help="Local reported browser status record")
    demo.add_argument("--browser-artifact", type=Path, help="Original browser result file for digest checking")
    demo.add_argument("--browser-sha256", help="Expected SHA-256 from the browser evidence handoff")
    _artifact_options(demo)
    args = parser.parse_args(argv)
    try:
        if args.command == "demo":
            if any(item is not None for item in (
                args.christian_evidence, args.browser_claims, args.junit, args.source_snapshot,
                args.browser_artifact, args.browser_sha256,
            )):
                if not args.christian_evidence or not args.browser_claims:
                    raise InvalidInput("Contributor review requires a Christian receipt and browser claims")
                artifacts = render_review(
                    load_registry(args.registry), args.christian_evidence, args.browser_claims,
                    junit_path=args.junit, source_snapshot=args.source_snapshot,
                    browser_artifact=args.browser_artifact, browser_sha256=args.browser_sha256,
                )
                directory = publish_demo_artifacts(args.output, artifacts)
            else:
                if args.registry != DEFAULT_REGISTRY:
                    raise InvalidInput("Fixture-only demo uses the bundled registry; custom --registry is not supported")
                directory = publish_demo(args.output)
            print(evidence_json({"demo_directory": directory}).decode("utf-8"), end="")
            return 0
        if args.command == "vm-preflight":
            manifest = load_json(args.manifest) if args.manifest else {
                "schema": MANIFEST_SCHEMA, "schema_version": 1, "artifacts": {},
            }
            result = assess(load_json(args.profile), manifest, args.artifact_root)
            print(evidence_json(result).decode("utf-8"), end="")
            return 3
        registry = load_registry(args.registry)
        if args.command == "inspect-evidence":
            report = inspect_evidence(
                args.receipt, registry, junit_path=args.junit, source_snapshot=args.source_snapshot,
                deployment_context=args.deployment_context,
            )
            print(evidence_json(report).decode("utf-8"), end="")
            checks = (*report["artifact_integrity"].values(), report["deployment_context"])
            failed = not report["receipt_structure"]["valid"] or any(
                check["status"] in ("missing", "invalid") for check in checks
            )
            return 2 if failed else 0
        if args.command == "plan":
            result = _plan_output(args, registry)
        elif args.command == "admission-request":
            denied = AdmissionLedger().request(
                load_json(args.plan), registry,
                contracts.parse_registrations(load_json(args.registrations), registry),
                policy=parse_policy(load_json(args.approval_policy)) if args.approval_policy else Policy(),
                environments=contracts.parse_environments(load_json(args.environments)),
                check_id=args.check, target_id=args.target, profile_id=args.profile,
            )
            print(evidence_json(asdict(denied)).decode("utf-8"), end="")
            return 3
        elif args.command == "matrix":
            _matrix_output(args, registry)
            return 0
        elif args.command in ("validate-evidence", "import-evidence"):
            result = _evidence_operation(args, registry)
        else:
            validated = validate_receipt(args.christian_evidence, registry) if args.christian_evidence else None
            result = {
                "schema": "stig-validation-result", "schema_version": 1,
                "registry_valid": True, "control_count": len(registry.controls),
                "approved_check_count": 0, "receipt_structure_valid": None,
                "metadata_status": "supplied_unverified",
            }
            if validated:
                result.update(verification_summary(validated))
    except InvalidInput as error:
        print(f"Invalid input: {error}", file=sys.stderr)
        return 2
    except sqlite3.Error:
        print("Admission ledger operation could not complete safely", file=sys.stderr)
        return 2
    except OSError:
        print("Evidence operation could not access local storage safely", file=sys.stderr)
        return 2
    print(evidence_json(result).decode("utf-8"), end="")
    return 0
