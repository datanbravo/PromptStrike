"""Strict version 1 contracts for registration and environment declarations."""
from dataclasses import asdict, dataclass
import hashlib
import json

from ..validation import (
    COMMIT, SHA256, InvalidInput, array, choice, fields, pytest_node, string,
    unique, version_one,
)

REGISTRATION_SCHEMA = "stig-executable-check-registration"
ENVIRONMENT_SCHEMA = "stig-approved-environment-profile"
CAPABILITIES = ("read_fixture", "write_scratch")
TARGET_TYPES = ("synthetic_fixture", "isolated_application")
LIMIT_CEILINGS = {
    "wall_ms": 120_000, "termination_grace_ms": 5_000, "cpu_time_ms": 120_000,
    "cpu_quota_millicores": 2_000, "memory_bytes": 1_073_741_824,
    "max_processes": 64, "scratch_bytes": 268_435_456, "scratch_inodes": 4096,
    "output_bytes": 16_777_216, "output_files": 256,
}


def digest(domain, value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(domain.encode("ascii") + b"\0" + encoded.encode("utf-8")).hexdigest()


def envelope(value, schema, payload):
    fields(value, ("schema", "schema_version", *payload))
    choice(value["schema"], (schema,))
    version_one(value["schema_version"])
    return value


def identifier(value):
    return string(value, r"[a-z][a-z0-9_.-]*", limit=96)


def implementation_version(value):
    return string(value, r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9]+(?:[.-][a-z0-9]+)*)?", limit=64)


def capabilities(value):
    return tuple(sorted(unique(choice(item, CAPABILITIES) for item in array(value, len(CAPABILITIES)))))


def index(records, key):
    unique(key(record) for record in records)
    return tuple(sorted(records, key=key))


@dataclass(frozen=True)
class Limits:
    wall_ms: int
    termination_grace_ms: int
    cpu_time_ms: int
    cpu_quota_millicores: int
    memory_bytes: int
    max_processes: int
    scratch_bytes: int
    scratch_inodes: int
    output_bytes: int
    output_files: int

    def fits(self, ceiling):
        return all(getattr(self, name) <= getattr(ceiling, name) for name in LIMIT_CEILINGS)


def parse_limits(value):
    fields(value, LIMIT_CEILINGS)
    if any(type(value[name]) is not int or not 1 <= value[name] <= maximum
           for name, maximum in LIMIT_CEILINGS.items()):
        raise InvalidInput("Resource limit is outside the planning bounds")
    if (value["termination_grace_ms"] > value["wall_ms"] or
            value["output_bytes"] > value["scratch_bytes"] or
            value["output_files"] > value["scratch_inodes"]):
        raise InvalidInput("Resource limits are internally inconsistent")
    return Limits(**value)


@dataclass(frozen=True)
class Source:
    artifact_sha256: str
    commit: str | None


def parse_source(value):
    fields(value, ("artifact_sha256",), ("commit",))
    commit = value.get("commit")
    return Source(string(value["artifact_sha256"], SHA256), None if commit is None else string(commit, COMMIT))


@dataclass(frozen=True)
class BenchmarkBinding:
    family: str
    version: str
    archive_sha256: str


@dataclass(frozen=True)
class ControlBinding:
    control_id: str
    rule_id: str
    stig_check_id: str


@dataclass(frozen=True)
class Registration:
    runner_check_id: str
    controls: tuple[ControlBinding, ...]
    benchmark: BenchmarkBinding
    verification_method: str
    implementation_version: str
    implementation_sha256: str
    source: Source
    proposed_owner: str
    required_capabilities: tuple[str, ...]
    expected_evidence: tuple[str, ...]
    permitted_target_type: str
    limits: Limits
    pytest_node_ids: tuple[str, ...] = ()
    entrypoint_id: str | None = None

    @property
    def sha256(self):
        return digest(REGISTRATION_SCHEMA + "/v1", asdict(self))


def _registration(row, controls):
    fields(row, (
        "runner_check_id", "control_ids", "benchmark", "verification_method", "implementation_version",
        "implementation_sha256", "source", "proposed_owner", "required_capabilities",
        "expected_evidence", "permitted_target_type", "limits",
    ), ("pytest_node_ids", "entrypoint_id"))
    ids = tuple(sorted(unique(
        string(item, r"V-[0-9]+") for item in array(row["control_ids"], 42)
    )))
    if not ids or any(item not in controls for item in ids):
        raise InvalidInput("Registration must reference known STIG controls")
    supplied = fields(row["benchmark"], ("family", "version", "archive_sha256"))
    for control_id in ids:
        benchmark = controls[control_id].benchmark
        if supplied != {
            "family": benchmark.family, "version": benchmark.version,
            "archive_sha256": benchmark.archive_sha256,
        }:
            raise InvalidInput("Registration benchmark conflicts with the control registry")
    method = choice(row["verification_method"], ("pytest", "synthetic"))
    nodes = ()
    entrypoint = None
    if method == "pytest" and "pytest_node_ids" in row and "entrypoint_id" not in row:
        nodes = unique(pytest_node(node) for node in array(row["pytest_node_ids"], 128))
        if not nodes or any(not node.startswith("tests/") for node in nodes):
            raise InvalidInput("Pytest selectors must reference tests within the artifact")
    elif method == "synthetic" and "entrypoint_id" in row and "pytest_node_ids" not in row:
        entrypoint = identifier(row["entrypoint_id"])
    else:
        raise InvalidInput("Implementation reference conflicts with verification method")
    evidence = tuple(sorted(unique(
        choice(item, ("machine_receipt", "junit_xml", "sanitized_observations"))
        for item in array(row["expected_evidence"], 3)
    )))
    if "machine_receipt" not in evidence:
        raise InvalidInput("Registration must expect a machine receipt")
    return Registration(
        string(row["runner_check_id"], r"[a-z][a-z0-9_.-]+", limit=96),
        tuple(ControlBinding(item, controls[item].rule_id, controls[item].stig_check_id) for item in ids),
        BenchmarkBinding(**supplied), method, implementation_version(row["implementation_version"]),
        string(row["implementation_sha256"], SHA256), parse_source(row["source"]),
        string(row["proposed_owner"], limit=128), capabilities(row["required_capabilities"]),
        evidence, choice(row["permitted_target_type"], TARGET_TYPES), parse_limits(row["limits"]),
        nodes, entrypoint,
    )


def parse_registrations(value, registry):
    envelope(value, REGISTRATION_SCHEMA, ("checks",))
    controls = {control.control_id: control for control in registry.controls}
    result = index(
        tuple(_registration(row, controls) for row in array(value["checks"], 256)),
        lambda check: check.runner_check_id,
    )
    unique(node for check in result for node in check.pytest_node_ids)
    return result


@dataclass(frozen=True)
class Profile:
    profile_id: str
    image_sha256: str
    broker_config_sha256: str
    os: str
    architecture: str
    isolation: str
    network: str
    capabilities: tuple[str, ...]
    limits: Limits

    @property
    def sha256(self):
        return digest(ENVIRONMENT_SCHEMA + "/v1/profile", asdict(self))

    @property
    def supported(self):
        return (self.os == "linux" and self.architecture in ("arm64", "x86_64") and
                self.isolation == "disposable_vm" and self.network == "offline")


@dataclass(frozen=True)
class Target:
    target_id: str
    target_type: str
    fixture_sha256: str
    profile_id: str

    @property
    def sha256(self):
        return digest(ENVIRONMENT_SCHEMA + "/v1/target", asdict(self))


@dataclass(frozen=True)
class Environments:
    profiles: tuple[Profile, ...] = ()
    targets: tuple[Target, ...] = ()


def _profile(row):
    fields(row, ("profile_id", "image_sha256", "broker_config_sha256", "os", "architecture",
                 "isolation", "network", "capabilities", "limits"))
    return Profile(
        identifier(row["profile_id"]), string(row["image_sha256"], SHA256),
        string(row["broker_config_sha256"], SHA256), identifier(row["os"]),
        identifier(row["architecture"]), identifier(row["isolation"]), identifier(row["network"]),
        capabilities(row["capabilities"]), parse_limits(row["limits"]),
    )


def _target(row):
    fields(row, ("target_id", "target_type", "fixture_sha256", "profile_id"))
    return Target(identifier(row["target_id"]), choice(row["target_type"], TARGET_TYPES),
                  string(row["fixture_sha256"], SHA256), identifier(row["profile_id"]))


def parse_environments(value):
    envelope(value, ENVIRONMENT_SCHEMA, ("profiles", "targets"))
    profiles = index(tuple(_profile(row) for row in array(value["profiles"], 64)), lambda item: item.profile_id)
    targets = index(tuple(_target(row) for row in array(value["targets"], 128)), lambda item: item.target_id)
    profile_ids = {profile.profile_id for profile in profiles}
    if any(target.profile_id not in profile_ids for target in targets):
        raise InvalidInput("Target references an unknown environment profile")
    return Environments(profiles, targets)
