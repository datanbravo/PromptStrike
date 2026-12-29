"""Opt-in paired DB/artifact recovery on disposable Docker resources."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from uuid import uuid4

import pytest


ROOT = Path(__file__).resolve().parents[2]
LABEL = "org.promptstrike.review"


def test_paired_restore_preserves_evidence_ids_and_publication(tmp_path):
    image = os.getenv("GARAK_RESTORE_TEST_IMAGE")
    docker = shutil.which("docker")
    if not image or not docker:
        pytest.skip("Set GARAK_RESTORE_TEST_IMAGE to an app image with test dependencies; Docker required")
    prefix = "ps-restore-" + uuid4().hex[:12]
    resources = []

    def run(*args, data=None, timeout=90):
        result = subprocess.run([docker, *map(str, args)], input=data, capture_output=True,
                                timeout=timeout)
        assert result.returncode == 0, result.stderr.decode(errors="replace")
        return result.stdout

    def create(kind, name):
        run(kind, "create", "--label", f"{LABEL}={prefix}", name)
        resources.append((kind, name))
        return name

    def app(volume, db, *command, user=None, data=None):
        arguments = ["run", "--rm", "--pull=never", "--network", network,
                     "--label", f"{LABEL}={prefix}",
                     "--mount", f"type=volume,source={volume},target=/results",
                     "--mount", f"type=bind,source={ROOT / 'tests/garak'},target=/checks,readonly",
                     "--mount", f"type=bind,source={ROOT / 'schema.sql'},target=/schema.sql,readonly",
                     "--mount", f"type=bind,source={ROOT / 'VM/prepare_volumes.py'},target=/prepare.py,readonly",
                     "-e", f"DATABASE_URL=postgresql://postgres:restore-only@{db}:5432/postgres",
                     "-e", "GARAK_OUTPUT_DIR=/results",
                     "-e", "PROMPTSTRIKE_OPERATOR_TOKEN=restore-test-only"]
        if user:
            arguments += ["--user", user]
        if data is not None:
            arguments += ["-i"]
        return run(*arguments, image, *command, data=data)

    def database(name):
        run("run", "--detach", "--pull=never", "--name", name, "--network", network,
            "--label", f"{LABEL}={prefix}", "--tmpfs", "/var/lib/postgresql:rw,mode=1777",
            "-e", "POSTGRES_PASSWORD=restore-only", "postgres:18.6-alpine")
        resources.append(("container", name))
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            ready = subprocess.run([docker, "exec", name, "pg_isready", "-U", "postgres"],
                                   capture_output=True, timeout=10)
            if ready.returncode == 0:
                return name
            time.sleep(0.2)
        pytest.fail("Disposable PostgreSQL did not become ready")

    try:
        network = create("network", prefix)
        source = create("volume", prefix + "-source")
        restored = create("volume", prefix + "-restored")
        original_db = database(prefix + "-original")
        restored_db = database(prefix + "-restored")
        app(source, original_db, "python", "/prepare.py", user="root")
        seeded = json.loads(app(source, original_db, "python", "/checks/restore_scenario.py", "seed"))
        assert seeded["rows_before_backup"] == 102

        # Fixture writers have exited; both stores now describe one stable point.
        dump = run("exec", original_db, "pg_dump", "-U", "postgres", "-d", "postgres",
                   "--format=custom", "--no-owner", "--no-acl")
        archive = app(source, original_db, "tar", "--numeric-owner", "-cpf", "-", "-C", "/results", ".",
                      user="root")
        (tmp_path / "database.dump").write_bytes(dump)
        (tmp_path / "artifacts.tar").write_bytes(archive)
        run("exec", "-i", restored_db, "pg_restore", "-U", "postgres", "-d", "postgres",
            "--no-owner", "--no-acl", "--exit-on-error", data=dump)
        app(restored, restored_db, "tar", "--numeric-owner", "-xpf", "-", "-C", "/results",
            user="root", data=archive)
        app(restored, restored_db, "python", "/prepare.py", user="root")
        migrations = app(restored, restored_db, "python", "-m", "promptstrike.migrate").decode()
        assert migrations.count("Already applied:") == 2
        verified = json.loads(app(restored, restored_db, "python", "/checks/restore_scenario.py", "verify"))
        assert verified["rows_after_retry"] == 103 and verified["inference_calls"] == 0
        original = json.loads(app(source, original_db, "python", "/checks/restore_scenario.py", "original"))
        assert original["original_unchanged"] is True
        receipt = {**seeded, **verified, **original, "migration_rerun_noop": True,
                   "restored_artifact_metadata_verified": True}
        (tmp_path / "recovery-receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        print(json.dumps(receipt))
    finally:
        for kind, name in reversed(resources):
            metadata = json.loads(run(kind, "inspect", name))[0]
            labels = metadata["Config"].get("Labels", {}) if kind == "container" else metadata.get("Labels", {})
            assert labels.get(LABEL) == prefix, "Refusing cleanup of an unrelated Docker resource"
            arguments = [kind, "rm"] + (["--force"] if kind == "container" else []) + [name]
            run(*arguments)
