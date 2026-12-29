#!/usr/bin/env python3
"""Read-only, local VM/container metadata for independent STIG review.

Never executes a security check, launches a container, queries secrets,
contacts a remote service, or declares a STIG finding. Standard library only.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys

SCHEMA = "stig-vm-container-observation"
VERSION = 1
CONTROL_IDS = (
    "V-222430", "V-222588", "V-222589", "V-222596", "V-222620",
    "V-222658", "V-222659", "V-222662", "V-233185", "V-233220",
    "V-233224", "V-233290", "V-278968",
)

EVIDENCE_AREAS = {
    "V-222430": ("least-privilege", "Container user/capability metadata only; database grants and process rights require review"),
    "V-222588": ("integrity-at-rest", "Mount types and read/write flags only; classifications and integrity controls require review"),
    "V-222589": ("encryption-at-rest", "Encrypted stores, backups, algorithms, and key custody not examined"),
    "V-222596": ("application-transport", "Container network mode only; API/database/model TLS and approved flow map require review"),
    "V-222620": ("network-segmentation", "Topology, firewall policy, and DMZ applicability not established"),
    "V-222658": ("component-support", "Local OS/Docker and limited component version inventory; vendor support not established"),
    "V-222659": ("maintenance", "Maintenance commitments and retirement plans require owner confirmation"),
    "V-222662": ("default-credentials", "No credential values read or login attempts performed; authorized disposable tests required"),
    "V-233185": ("container-instantiation", "Local Docker socket metadata only; no privilege/denial test performed"),
    "V-233220": ("platform-keystore", "Keystores, key access and cryptographic settings not examined"),
    "V-233224": ("platform-transport", "No registry/control-plane/inter-node traffic inspection; policy evidence required"),
    "V-233290": ("platform-protocols", "No TLS or algorithm negotiation attempted; approved protocol evidence required"),
    "V-278968": ("platform-version", "Docker client/server version metadata, if available; support status requires dated vendor evidence"),
}

SAFE_VALUE = re.compile(r"^[A-Za-z0-9._:+-]{1,80}$")
SAFE_CAP = re.compile(r"^[A-Z0-9_]{1,60}$")
CONTAINER_ID = re.compile(r"^[a-f0-9]{12,64}$")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def restricted_metadata(value, *, limit=80):
    if isinstance(value, str) and len(value) <= limit and SAFE_VALUE.fullmatch(value):
        return value
    return "redacted_or_unavailable"


def parse_os_release(path=Path("/etc/os-release")):
    allowed = {"ID", "VERSION_ID", "PRETTY_NAME"}
    result = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" not in line or line.lstrip().startswith("#"):
                continue
            key, value = line.split("=", 1)
            if key in allowed:
                value = value.strip().strip('"')
                # Free-form distribution names may contain spaces and parentheses,
                # but must never contain terminal controls or enormous text.
                result[key] = re.sub(r"[^A-Za-z0-9 ._()+/-]", "?", value)[:100]
    except OSError:
        pass
    return result


def run_local(args, *, timeout=6):
    """Fixed argv, no shell. Never return stderr or failed-command stdout."""
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "HOME": os.environ.get("HOME", "/nonexistent"), "LC_ALL": "C"}
    if "XDG_RUNTIME_DIR" in os.environ:
        env["XDG_RUNTIME_DIR"] = os.environ["XDG_RUNTIME_DIR"]
    try:
        completed = subprocess.run(args, capture_output=True, text=True,
                                   timeout=timeout, env=env, check=False)
        if completed.returncode != 0:
            return None
        # Bound all command output. Do not echo raw output into the report.
        return completed.stdout[:65536].strip()
    except (OSError, subprocess.TimeoutExpired):
        return None


def local_docker_socket():
    """Force local Unix-socket Docker access; do not follow a remote context."""
    candidates = [Path("/var/run/docker.sock")]
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg:
        candidates.append(Path(xdg) / "docker.sock")
    for path in candidates:
        try:
            if path.is_absolute() and stat.S_ISSOCK(path.stat().st_mode):
                return str(path)
        except OSError:
            continue
    return None


def clean_caps(value):
    if not isinstance(value, list):
        return []
    return sorted(x for x in value if isinstance(x, str) and SAFE_CAP.fullmatch(x))[:32]


def classify_network(value):
    if value in ("host", "none", "bridge"):
        return value
    if isinstance(value, str) and value.startswith("container:"):
        return "container_network"
    return "custom_or_unavailable"


def parse_container_details(text):
    """Parse a deliberately narrow Docker inspect projection (never raw inspect)."""
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("Invalid Docker projection")
    opts = value.get("security_opt")
    if not isinstance(opts, list):
        opts = []
    user = value.get("user")
    # 'root' and empty Docker user indicate likely root default, not proof of
    # process identity. Never present an inferred effective UID.
    if user in ("", "root", "0", "0:0"):
        declared_user = "default_or_root"
    elif isinstance(user, str) and SAFE_VALUE.fullmatch(user):
        declared_user = "nondefault_declared"
    else:
        declared_user = "unknown"
    data = {
        "declared_user_category": declared_user,
        "privileged": value.get("privileged") if type(value.get("privileged")) is bool else None,
        "readonly_rootfs": value.get("readonly_rootfs") if type(value.get("readonly_rootfs")) is bool else None,
        "cap_add": clean_caps(value.get("cap_add")),
        "cap_drop": clean_caps(value.get("cap_drop")),
        "pids_limit_set": isinstance(value.get("pids_limit"), int) and value["pids_limit"] > 0,
        "memory_limit_set": isinstance(value.get("memory_bytes"), int) and value["memory_bytes"] > 0,
        "network_mode_category": classify_network(value.get("network_mode")),
        "security_option_categories": sorted({
            prefix for s in opts if isinstance(s, str)
            for prefix in ("apparmor", "seccomp", "no-new-privileges", "label")
            if s == prefix or s.startswith(prefix + ":") or s.startswith(prefix + "=")
        }),
        "running": value.get("running") if type(value.get("running")) is bool else None,
    }
    return data


# Docker Go-template output selects only nonsecret fields, not the full object.
_INSPECT_TEMPLATE = (
    '{"user":{{json .Config.User}},'
    '"privileged":{{json .HostConfig.Privileged}},'
    '"readonly_rootfs":{{json .HostConfig.ReadonlyRootfs}},'
    '"cap_add":{{json .HostConfig.CapAdd}},'
    '"cap_drop":{{json .HostConfig.CapDrop}},'
    '"pids_limit":{{json .HostConfig.PidsLimit}},'
    '"memory_bytes":{{json .HostConfig.Memory}},'
    '"network_mode":{{json .HostConfig.NetworkMode}},'
    '"security_opt":{{json .HostConfig.SecurityOpt}},'
    '"running":{{json .State.Running}}}'
)
_MOUNT_TEMPLATE = '{{range .Mounts}}{{if .RW}}rw{{else}}ro{{end}}:{{.Type}};{{end}}'


def read_mount_types(text):
    counts = Counter()
    for field in text.split(";"):
        if not field:
            continue
        if field not in {"rw:bind", "ro:bind", "rw:volume", "ro:volume", "rw:tmpfs", "ro:tmpfs"}:
            counts["other_mount"] += 1
        else:
            counts[field.replace(":", "_")] += 1
    return dict(sorted(counts.items()))


def collect_docker(max_containers=24):
    result = {"status": "unavailable", "local_socket_present": False,
              "docker_server_version": None, "cgroup_version": None,
              "security_categories": [], "containers": [],
              "limitations": ["No successful local Docker metadata query"]}
    if not shutil.which("docker"):
        return result
    sock = local_docker_socket()
    if not sock:
        return result
    result["local_socket_present"] = True
    base = ["docker", "--host", "unix://" + sock]
    version = run_local(base + ["version", "--format", "{{.Server.Version}}"])
    if not version:
        return result
    result["status"] = "observed"
    result["docker_server_version"] = restricted_metadata(version)
    cg = run_local(base + ["info", "--format", "{{.CgroupVersion}}"])
    if cg in ("1", "2"):
        result["cgroup_version"] = cg
    sec = run_local(base + ["info", "--format", "{{json .SecurityOptions}}"])
    if sec:
        try:
            opts = json.loads(sec)
            if isinstance(opts, list):
                result["security_categories"] = sorted({
                    p for o in opts if isinstance(o, str)
                    for p in ("apparmor", "seccomp", "rootless", "selinux") if p in o.lower()
                })
        except (ValueError, TypeError):
            pass
    ids = run_local(base + ["ps", "--no-trunc", "--format", "{{.ID}}"])
    if ids is None:
        result["limitations"] = ["Docker server queried, but container list unavailable"]
        return result
    valid_ids = [s for s in ids.splitlines() if CONTAINER_ID.fullmatch(s)]
    result["container_count_observed"] = len(valid_ids)
    result["container_list_truncated"] = len(valid_ids) > max_containers
    for i, cid in enumerate(valid_ids[:max_containers]):
        info = run_local(base + ["inspect", "--format", _INSPECT_TEMPLATE, cid])
        mounts = run_local(base + ["inspect", "--format", _MOUNT_TEMPLATE, cid])
        if info is None or mounts is None:
            result["containers"].append({"inventory_index": i + 1, "status": "inspection_unavailable"})
            continue
        try:
            result["containers"].append({"inventory_index": i + 1,
                                         "status": "observed", **parse_container_details(info),
                                         "mount_type_rw_counts": read_mount_types(mounts)})
        except (ValueError, TypeError):
            result["containers"].append({"inventory_index": i + 1, "status": "parse_unavailable"})
    result["limitations"] = ["Metadata only; no image pull, container creation, login, test traffic, or secret inspection"]
    return result


def collect_local_version_inventory(repo_root=None):
    result = {"repo_commit": "not_collected", "repo_dirty": "not_collected",
              "compose_manifest_hashes": [], "python_version": platform.python_version(),
              "runtime_version_validation": "not_performed"}
    if repo_root is None:
        return result
    repo_root = Path(repo_root).resolve()
    if not repo_root.is_dir():
        result["repo_commit"] = "unavailable"
        return result
    commit = run_local(["git", "-C", str(repo_root), "rev-parse", "HEAD"])
    if commit and re.fullmatch(r"[a-f0-9]{40}", commit):
        result["repo_commit"] = commit
    # Deliberately do NOT run git status or capture dirty paths/contents.
    result["repo_dirty"] = "not_inspected"
    for path in ("compose.yml", "compose.yaml", "docker-compose.yml", "docker-compose.yaml",
                 "VM/compose.yml", "VM/compose.yaml"):
        f = repo_root / path
        if f.is_symlink() or not f.is_file():
            continue
        try:
            if f.stat().st_size > 1024 * 1024:
                continue
            digest = sha256(f.read_bytes())
        except OSError:
            continue
        result["compose_manifest_hashes"].append({"relative_path": path, "sha256": digest})
    return result


def build_observations(inventory):
    docker_available = inventory["docker"]["status"] == "observed"
    rows = []
    for cid in CONTROL_IDS:
        area, limitation = EVIDENCE_AREAS[cid]
        observations = []
        if cid in {"V-222430", "V-222588", "V-222596", "V-233185"} and docker_available:
            observations.append("filtered_docker_container_metadata")
        if cid in {"V-222658", "V-278968"}:
            observations.append("local_version_inventory")
            if docker_available:
                observations.append("docker_server_version")
        if cid in {"V-222620", "V-233224", "V-233290"} and docker_available:
            observations.append("limited_docker_network_categories")
        rows.append({"control_id": cid, "area": area, "review_status": "Not Reviewed",
                     "machine_outcome": None, "evidence_kind": "read_only_metadata",
                     "collected_observations": observations,
                     "assessment": "incomplete_manual_review_required",
                     "remaining": limitation})
    return rows


def make_report(repo_root=None, docker_collector=collect_docker):
    system = {"os_release": parse_os_release(),
              "kernel_release": restricted_metadata(platform.release()),
              "machine_arch": restricted_metadata(platform.machine()),
              "python_version": platform.python_version()}
    inventory = {"system": system, "docker": docker_collector(),
                 "versions": collect_local_version_inventory(repo_root)}
    return {"schema": SCHEMA, "schema_version": VERSION,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "collector_scope": "local_read_only_metadata_only",
            "execution_authorized": False,
            "observations": inventory, "controls": build_observations(inventory),
            "control_count": len(CONTROL_IDS),
            "human_findings_updated": False,
            "explicit_limitations": [
                "No security checks were executed against application, OS or network",
                "No credentials, secret values, environment variables or raw Docker inspect were collected",
                "No TLS negotiation, penetration test, DB grant test, FIPS evaluation or encryption audit performed",
                "No assessment of the actual deployed build or customer authorization provided",
                "All 13 IDs require independent applicability and evidence review",
            ]}


def write_report(report, parent):
    parent = Path(parent).expanduser().resolve()
    if not parent.exists():
        parent.mkdir(mode=0o700, parents=True)
    # Parent must be owned by the executing user, with no group/other write.
    st = parent.stat()
    if not parent.is_dir() or st.st_uid != os.getuid() or (st.st_mode & 0o022):
        raise ValueError("Output parent must be owner-controlled and not group/other writable")
    output = parent / ("vm-observation-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                       + "-" + secrets.token_hex(4))
    output.mkdir(mode=0o700)
    bytes_out = (json.dumps(report, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode()
    path = output / "vm-container-observation.json"
    with path.open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(bytes_out)
    digest = sha256(bytes_out)
    manifest = output / "SHA256SUMS"
    with manifest.open("x", encoding="ascii") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(f"{digest}  vm-container-observation.json\n")
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description="Collect local read-only STIG review metadata (no live tests)")
    parser.add_argument("--repo-root", type=Path, help="Optional trusted repository directory for Git/Compose hashes")
    parser.add_argument("--out-parent", type=Path,
                        default=Path.home() / "STIG-VM-Evidence",
                        help="Private output parent outside the repository")
    args = parser.parse_args(argv)
    os.umask(0o077)
    if os.geteuid() == 0:
        parser.error("Do not run as root; use a normal VM user with approved read-only Docker access")
    report = make_report(args.repo_root)
    folder = write_report(report, args.out_parent)
    print("Generated private read-only VM metadata:", folder)
    print("Assigned manual-review controls:", report["control_count"])
    print("Docker inspection:", report["observations"]["docker"]["status"])
    print("Security checks executed: 0; STIG PASS findings: 0")
    print("Only share output through the team's approved restricted evidence channel.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
