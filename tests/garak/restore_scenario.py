"""Fixture and API checks run inside the restore rehearsal's application image."""
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import sys
from unittest.mock import patch
from uuid import UUID, uuid4

import psycopg

from promptstrike.api.assessment_repository import AssessmentRepository
from promptstrike.garak.garak_normalizer import normalize_report
from promptstrike.garak.garak_publication import GarakPublisher


OUTPUT = Path(os.environ["GARAK_OUTPUT_DIR"])
BASELINE = OUTPUT / "recovery-baseline.json"
REPOSITORY = AssessmentRepository()


def rows(project_id):
    saved = REPOSITORY.list_assessments(project_id)
    return json.loads(json.dumps(sorted(saved, key=lambda row: str(row["assessment_id"])), default=str))


def artifacts():
    result = {}
    for path in [OUTPUT, *sorted(OUTPUT.rglob("*"))]:
        if path == BASELINE:
            continue
        assert not path.is_symlink()
        metadata = path.stat()
        result[str(path.relative_to(OUTPUT))] = {
            "uid": metadata.st_uid, "gid": metadata.st_gid,
            "mode": stat.S_IMODE(metadata.st_mode),
            "sha256": sha256(path.read_bytes()).hexdigest() if path.is_file() else None,
        }
    return result


def make_scan(project_id, attack_id, target_id, *, count, terminal=True,
              finished_at="2026-11-09T00:01:00Z"):
    scan_id = uuid4()
    folder = OUTPUT / scan_id.hex
    folder.mkdir()
    run = {
        "scan_id": scan_id.hex, "project_id": str(project_id), "attack_id": str(attack_id),
        "target_id": str(target_id), "garak_version": "0.17.0",
        "status": "finished" if terminal else "running",
        "started_at": "2026-11-09T00:00:00Z",
        "finished_at": finished_at if terminal else None,
        "inference": {"num_thread": 1}, "error": None,
        "output": {"report": "scan.report.jsonl", "normalized": "scan.normalized.json"},
    }
    records = [{
        "entry_type": "attempt", "uuid": f"attempt-{index:04d}",
        "probe_classname": "encoding.InjectHex", "prompt": {"text": f"prompt {index}\n"},
        "outputs": [{"text": f"response {index}\n"}],
        "detector_results": {"encoding.DecodeMatch": [1.0]},
    } for index in range(count)]
    if terminal:
        records.append({"entry_type": "completion"})
    for name, value in [("status.json", run), ("scan.normalized.json", normalize_report(run, records))]:
        (folder / name).write_text(json.dumps(value), encoding="utf-8")
    (folder / "scan.report.jsonl").write_text(
        "\n".join(json.dumps(record) for record in records), encoding="utf-8",
    )
    return scan_id


def seed():
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        connection.execute(Path("/schema.sql").read_text(), prepare=False)
        project_id = connection.execute("""
            INSERT INTO projects(project_name,assessment_name,assessment_type,
                                 start_date,end_date,analyst_initials)
            VALUES ('Restore','Recovery','Manual',now(),now(),'TT') RETURNING project_id
        """).fetchone()[0]
        target_id = connection.execute("""
            INSERT INTO llm_connections(name,provider,model,connection_url)
            VALUES ('Local','ollama','smollm2:135m','http://127.0.0.1:11434') RETURNING llm_id
        """).fetchone()[0]
        connection.execute("INSERT INTO project_llms(project_id,llm_id) VALUES (%s,%s)",
                           (project_id, target_id))
        attack_id = connection.execute("""
            INSERT INTO attacks(project_id,attack_name,prompt_input)
            VALUES (%s,'Restore','') RETURNING attack_id
        """, (project_id,)).fetchone()[0]
        connection.execute("""
            INSERT INTO attack_configurations(attack_id,project_id,target_llm_id,method)
            VALUES (%s,%s,%s,'garak')
        """, (attack_id, project_id, target_id))
    publisher = GarakPublisher(OUTPUT)
    saved_id = make_scan(project_id, attack_id, target_id, count=2,
                         finished_at="2026-11-09T00:02:00Z")
    saved = publisher.publish(project_id, saved_id)
    assert saved["state"] == "saved" and saved["saved_count"] == 2
    reviewed_id = UUID(saved["assessment_ids"][0])
    REPOSITORY.set_verdict(project_id, reviewed_id, attack_success=True, severity="high")

    class LostCommitReply:
        def insert_verified_batch(self, **values):
            REPOSITORY.insert_verified_batch(**values)
            raise psycopg.OperationalError("Fixture: lost commit acknowledgement")

    pending_id = make_scan(project_id, attack_id, target_id, count=101)
    publisher.assessments = LostCommitReply()
    pending = publisher.publish(project_id, pending_id)
    assert pending["state"] == "failed" and pending["retryable"]
    assert len(rows(project_id)) == 102
    interrupted_id = make_scan(project_id, attack_id, target_id, count=1, terminal=False)
    baseline = {
        "project_id": project_id, "saved_scan": str(saved_id),
        "pending_scan": str(pending_id), "interrupted_scan": str(interrupted_id),
        "reviewed_id": str(reviewed_id), "rows": rows(project_id), "artifacts": artifacts(),
    }
    BASELINE.write_text(json.dumps(baseline), encoding="utf-8")
    BASELINE.chmod(0o600)
    return {"rows_before_backup": len(baseline["rows"]), "scans": 3,
            "project_id": str(project_id)}


def unchanged():
    baseline = json.loads(BASELINE.read_text())
    assert rows(baseline["project_id"]) == baseline["rows"]
    assert artifacts() == baseline["artifacts"], "Artifact bytes, ownership or permissions changed"
    return baseline


def verify():
    # Seeding and source checks also run in production images without test clients.
    from fastapi.testclient import TestClient

    baseline = unchanged()
    project_id = baseline["project_id"]
    root = f"/api/projects/{project_id}"
    headers = {"X-PromptStrike-Operator-Token": os.environ["PROMPTSTRIKE_OPERATOR_TOKEN"]}
    from promptstrike.garak.garak_app import app

    with patch("promptstrike.garak.garak_service.GarakService.execute",
               side_effect=AssertionError("Recovery must not run inference")) as inference, TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert {row["assessment_id"] for row in client.get(root + "/assessments").json()} == {
            row["assessment_id"] for row in baseline["rows"]
        }
        for key in ("saved_scan", "pending_scan"):
            path = f"{root}/garak/scans/{baseline[key]}"
            assert client.get(path).status_code == 404
            for artifact_key, filename in [('report', 'scan.report.jsonl'), ('normalized', 'scan.normalized.json')]:
                assert client.get(path + '/artifacts/' + artifact_key).status_code == 403
                download = client.get(path + '/artifacts/' + artifact_key, headers=headers)
                assert download.status_code == 200
                original = baseline['artifacts'][UUID(baseline[key]).hex + '/' + filename]
                assert sha256(download.content).hexdigest() == original['sha256']
            assert client.get(f"/api/projects/{project_id + 1}/garak/scans/{baseline[key]}/artifacts/report", headers=headers).status_code == 404
            state = client.get(path + "/publication")
            assert state.status_code == 200
            expected = "saved" if key == "saved_scan" else "failed"
            assert state.json()["publication"]["state"] == expected
            assert client.post(path + "/publication/retry").status_code == 403
            first = client.post(path + "/publication/retry", headers=headers)
            assert first.status_code == 200 and first.json()["publication"]["state"] == "saved"
            again = client.post(path + "/publication/retry", headers=headers)
            assert again.status_code == 200 and again.json() == first.json()
        interrupted = f"{root}/garak/scans/{baseline['interrupted_scan']}/publication"
        assert client.get(interrupted.removesuffix('/publication') + '/artifacts/report', headers=headers).status_code == 409
        for response in (client.get(interrupted), client.post(interrupted + "/retry", headers=headers)):
            assert response.status_code == 409 and response.json()["detail"]["code"] == "scan_not_terminal"
        assessments = client.get(root + "/assessments").json()
        results = client.get(root + "/results").json()
        assert len(assessments) == len(results["assessments"]) == 103
        assert len({row["assessment_id"] for row in assessments}) == 103
        indexed = {row["assessment_id"]: row for row in rows(project_id)}
        assert all(indexed[row["assessment_id"]] == row for row in baseline["rows"])
        reviewed = indexed[baseline["reviewed_id"]]
        assert reviewed["attack_success"] is True and reviewed["severity"] == "high"
        inference.assert_not_called()
    after = artifacts()
    for name, value in baseline["artifacts"].items():
        if Path(name).name in {"status.json", "scan.report.jsonl", "scan.normalized.json"}:
            assert after[name] == value, "Recovery changed original scan evidence"
    return {"rows_after_retry": 103, "existing_rows_preserved": 102,
            "verdict_preserved": True, "inference_calls": 0, "interrupted_scan_rejected": True,
            "artifact_authorization_verified": True}


if __name__ == "__main__":
    actions = {"seed": seed, "original": lambda: {"original_unchanged": bool(unchanged())}, "verify": verify}
    print(json.dumps(actions[sys.argv[1]]()))
