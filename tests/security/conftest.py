"""Attach reproducible, non-secret metadata to the assessment check results."""
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONTROLS = {"V-222585", "V-222604", "V-222609", "V-222612"}


def assessment_evidence_environment():
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT))
    files = {}
    for directory in (ROOT / "src/promptstrike", ROOT / "tests/security"):
        for path in sorted(directory.rglob("*.py")):
            files[path.relative_to(ROOT).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    for name in ("pytest.ini", "scripts/collect_assessment_evidence.py", "tests/test_assessment_evidence.py"):
        files[name] = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
    metadata = {
        "repository_commit": commit,
        "working_tree_dirty": dirty,
        "tested_source_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
        "source_files": files,
        "environment": {
            "python": platform.python_version(), "system": platform.system(),
            "release": platform.release(), "machine": platform.machine(),
            "packages": {name: importlib.metadata.version(name)
                         for name in ("pytest", "fastapi", "pydantic", "psycopg")},
            "target_kind": "isolated controlled fixtures; no live scanner or customer VM",
        },
    }
    return json.dumps(metadata, sort_keys=True)


def pytest_collection_modifyitems(items):
    checks = [item for item in items if item.path.is_relative_to(Path(__file__).parent)]
    if not checks:
        return
    metadata = assessment_evidence_environment()
    for index, item in enumerate(checks):
        marker = item.get_closest_marker("stig")
        if marker is None or len(marker.args) != 1 or marker.args[0] not in CONTROLS:
            raise pytest.UsageError("Every assessment security check must name one assigned V-ID")
        item.user_properties.extend([
            ("v_id", marker.args[0]), ("check_id", item.nodeid),
            ("evidence_owner", "Christian Lopez-Matulessy"),
        ])
        if index == 0:
            item.user_properties.append(("assessment_evidence_metadata", metadata))
