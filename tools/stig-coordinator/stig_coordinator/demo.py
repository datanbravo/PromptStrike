"""Offline demonstration built from fixed local fixtures and sanitized projections."""
import fcntl
import json
import os
from pathlib import Path
from uuid import uuid4

from .execution.contracts import parse_environments, parse_registrations
from .execution.planner import compile_plan
from .execution.policy import parse_policy
from .execution.preflight import assess
from .integration import evidence_json, validate_receipt
from .models import Completeness, Outcome
from .registry import load_registry
from .reporting import render_bundle, verification_summary
from .storage import _private_directory, _unlink, _write_new
from .validation import InvalidInput, load_json, open_directory, string

WORKSPACE = Path(__file__).absolute().parents[1]


def _summary(matrix, plan, readiness):
    rows = matrix["controls"]
    reported = [row for row in rows if row["machine"]["outcome"] is not None]
    passes = sum(row["machine"]["outcome"] == Outcome.PASS for row in reported)
    awaiting_evidence = sum(row["machine"]["evidence_completeness"] != Completeness.COMPLETE for row in rows)
    awaiting_review = sum(row["review_pending"] for row in rows)
    benchmarks = {(row["benchmark"]["name"], row["benchmark"]["version"]) for row in rows}
    lines = [
        "# PromptStrike offline verification demonstration", "",
        "This demonstration uses the retained E-09 receipt and an unsigned synthetic planning example.", "",
        "| Measure | Count |", "|---|---:|",
        f"| Listed STIG controls | {len(rows)} |",
        f"| Controls with reported machine outcomes | {len(reported)} |",
        f"| Reported machine PASS outcomes | {passes} |",
        f"| Controls with no machine outcome | {len(rows) - len(reported)} |",
        f"| Controls awaiting evidence | {awaiting_evidence} |",
        f"| Completed human reviews | {len(rows) - awaiting_review} |",
        f"| Not Reviewed | {awaiting_review} |",
        f"| Approved executable checks | {plan['executable_check_count']} |", "",
        "## Benchmarks and reported results", "",
        *(f"- {name} {version}, proposed baseline." for name, version in sorted(benchmarks)), "",
        "| Control | Official Rule ID | Official Check ID | Reported outcome | Evidence | Human review |",
        "|---|---|---|---|---|---|",
    ]
    for row in reported:
        lines.append(
            f"| {row['control_id']} | {row['rule_id']} | {row['stig_check_id']} | "
            f"{row['machine']['outcome']} | {row['machine']['evidence_completeness']} | {row['review']['status']} |"
        )
    lines.extend([
        "",
        "E-09 passed structural receipt validation. Raw JUnit and a source snapshot were unavailable. "
        "Reported machine outcomes have insufficient supporting evidence. "
        "The full JSON and CSV matrices include every listed control and preserve official identifiers.",
        "",
        "## Authorization and VM readiness", "",
        *(f"- Synthetic plan decision for `{check['runner_check_id']}`: `{check['decision']['reason']}`."
          for check in plan["checks"]),
        "- VM readiness: **blocked**. Host inventory was intentionally skipped for this offline demonstration.",
        "",
        "Outstanding readiness blockers", "",
        *[f"- `{reason}`" for reason in readiness["blockers"]],
        "",
        "The demonstration ran no verification modules. A reported machine PASS, a synthetic example, and a passing coordinator "
        "unit test do not establish an official STIG compliance finding.",
        "",
    ])
    return "\n".join(lines).encode("utf-8")


def render_demo(workspace=WORKSPACE):
    data = workspace / "stig_coordinator" / "data"
    planning = workspace / "examples" / "stage-3b1"
    registry = load_registry(data / "control-registry.json")
    validated = validate_receipt(workspace / "tests/fixtures/cj-pr81-scoped-evidence.json", registry)
    bundle = render_bundle(registry, validated)
    plan = compile_plan(
        registry,
        parse_registrations(load_json(planning / "registrations.json"), registry),
        policy=parse_policy(load_json(planning / "unsigned-policy.json")),
        environments=parse_environments(load_json(planning / "environments.json")),
        target_id="disposable-fixture",
    ).document()
    readiness = assess(
        load_json(data / "qemu-arm64-hvf-v1.json"),
        load_json(workspace / "examples/stage-3b3b/unprovisioned-manifest.json"),
        inspect_local_host=False,
    )
    if "artifacts" not in readiness:
        raise InvalidInput("Demonstration VM profile or manifest is invalid")
    # The launch template contains a local executable path and is outside this report's scope.
    readiness = {key: readiness[key] for key in (
        "schema", "schema_version", "readiness", "execution_authorized", "host",
        "experimental_enforcement", "required_controls", "blockers", "artifacts",
    )}
    matrix = json.loads(bundle["control-matrix.json"])
    return {
        **bundle,
        "receipt-validation.json": evidence_json(verification_summary(validated)),
        "execution-plan.json": evidence_json(plan),
        "vm-readiness.json": evidence_json(readiness),
        "summary.md": _summary(matrix, plan, readiness),
    }


def publish_demo(name, workspace=WORKSPACE):
    """Publish a new private directory without touching production stores."""
    return publish_demo_artifacts(name, render_demo(workspace), workspace)


def publish_demo_artifacts(name, artifacts, workspace=WORKSPACE):
    """Write rendered demonstration artifacts to a new, private directory."""
    string(name, r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}")
    with open_directory(workspace) as parent, _private_directory(parent, "demo-output") as root:
        fcntl.flock(root, fcntl.LOCK_EX)
        try:
            os.stat(name, dir_fd=root, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise InvalidInput("Demonstration destination already exists")
        temporary = "." + uuid4().hex + ".tmp"
        os.mkdir(temporary, 0o700, dir_fd=root)
        try:
            with _private_directory(root, temporary) as staging:
                for filename, content in artifacts.items():
                    _write_new(staging, filename, content)
                os.fsync(staging)
            os.rename(temporary, name, src_dir_fd=root, dst_dir_fd=root)
            os.fsync(root)
        finally:
            try:
                staging = os.open(temporary, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
            except FileNotFoundError:
                pass
            else:
                try:
                    for filename in artifacts:
                        _unlink(staging, filename)
                finally:
                    os.close(staging)
                os.rmdir(temporary, dir_fd=root)
    return f"demo-output/{name}"
