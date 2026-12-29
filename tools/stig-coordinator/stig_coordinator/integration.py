"""Evidence-only checks against explicitly supplied, local artifacts."""
from dataclasses import dataclass, replace
import hashlib
import json

from .evidence import ChristianV1Adapter, EvidenceBundle
from .junit import MAX_JUNIT_BYTES, verify_junit
from .models import Completeness, Coverage, Outcome
from .validation import MAX_JSON_BYTES, InvalidInput, decode_json, open_directory, read_local, read_regular_at

MAX_SOURCE_FILE_BYTES = 4 * 1024 * 1024
MAX_SOURCE_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True)
class ArtifactVerification:
    junit: str = "unavailable"
    source_snapshot: str = "unavailable"


@dataclass(frozen=True)
class ValidatedReceipt:
    input_sha256: str
    evidence: EvidenceBundle
    artifacts: ArtifactVerification
    receipt_id: str

    @property
    def verified_artifact_hashes(self):
        hashes = {}
        if self.artifacts.junit == "digest_and_cases_verified":
            hashes["junit_sha256"] = self.evidence.junit_sha256
        if self.artifacts.source_snapshot == "listed_file_hashes_verified":
            hashes["source_manifest_sha256"] = self.evidence.tested_source_sha256
        return hashes

    @property
    def verification_id(self):
        hashes = self.verified_artifact_hashes
        if not hashes:
            return self.receipt_id
        return _identity({"receipt_id": self.receipt_id, "verified_artifact_hashes": hashes})


def _verify_snapshot(root, source_files):
    remaining = MAX_SOURCE_BYTES
    try:
        with open_directory(root) as directory:
            for name, digest in source_files:
                content = read_regular_at(directory, name, min(remaining, MAX_SOURCE_FILE_BYTES))
                remaining -= len(content)
                if hashlib.sha256(content).hexdigest() != digest:
                    raise InvalidInput("Source snapshot file digest conflicts with receipt")
    except OSError as error:
        raise InvalidInput("Cannot open authorized source snapshot safely") from error


def _load_receipt(path, registry):
    original = read_local(path, MAX_JSON_BYTES)
    receipt = decode_json(original)
    evidence = ChristianV1Adapter().parse(receipt, registry)
    return receipt, ValidatedReceipt(
        hashlib.sha256(original).hexdigest(), evidence, ArtifactVerification(), _identity(receipt),
    )


def _validate_junit(path, receipt, validated):
    verify_junit(read_local(path, MAX_JUNIT_BYTES), receipt, validated.evidence)


def _with_support(validated, artifacts):
    evidence = validated.evidence
    if artifacts == ArtifactVerification("digest_and_cases_verified", "listed_file_hashes_verified"):
        evidence = replace(evidence, controls=tuple(
            replace(row, evidence_completeness=Completeness.COMPLETE)
            if row.coverage == Coverage.COMPLETE and row.outcome in (Outcome.PASS, Outcome.FAIL) else row
            for row in evidence.controls
        ))
    return replace(validated, evidence=evidence, artifacts=artifacts)


def validate_receipt(path, registry, *, junit_path=None, source_snapshot=None):
    receipt, validated = _load_receipt(path, registry)
    junit = "unavailable"
    snapshot = "unavailable"
    if junit_path is not None:
        _validate_junit(junit_path, receipt, validated)
        junit = "digest_and_cases_verified"
    if source_snapshot is not None:
        _verify_snapshot(source_snapshot, validated.evidence.source_files)
        snapshot = "listed_file_hashes_verified"
    return _with_support(validated, ArtifactVerification(junit, snapshot))


def _identity(value):
    return "sha256-" + hashlib.sha256(evidence_json(value)).hexdigest()


def evidence_json(value):
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
