from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4
from xml.etree import ElementTree as ET

from fastapi.testclient import TestClient
import pytest

from promptstrike.app import app
from promptstrike.api import project_routes
from promptstrike.api.project_xml import export_project_xml, parse_project_xml

NOW = datetime(2026, 11, 18, tzinfo=timezone.utc)
XML_HEADERS = {"Content-Type": "application/xml"}


@pytest.fixture
def snapshot():
    llms = [
        {"llm_id": uuid4(), "name": f"Model {index}", "provider": "ollama", "model": "demo",
         "connection_url": f"http://localhost:{11434 + index}", "connection_status": "connected",
         "api_key_secret_ref": "private-test-reference"}
        for index in range(2)
    ]
    project = {
        "project_id": 42, "project_name": "Sample & test", "description": None,
        "assessment_name": "Example", "assessment_type": "CVI", "start_date": NOW,
        "end_date": NOW, "analyst_initials": "QA", "target_environment": "Testing",
        "risk_level": "Medium", "attack_mode": "Moderate", "report_format": "XML",
        "created_at": NOW, "llms": llms,
    }
    attack = {"attack_id": uuid4(), "attack_name": "Example", "prompt_input": "  Original prompt  "}
    assessments = [
        {"attack_id": attack["attack_id"], "llm_id": llms[index % 2]["llm_id"],
         "utilized_prompt": "  Sent <prompt> with Unicode 世界\r\n",
         "assessment_output": reply, "attack_success": verdict, "severity": severity,
         "execution_status": status, "assessed_at": NOW, "tool_result": {"private": "omit-me"}}
        for index, (reply, verdict, severity, status) in enumerate([
            ("reply\x01", True, "high", "completed"), ("\r\nresponse & more\r", False, None, "completed"),
            ("", None, None, "completed"), (None, None, None, "failed"),
        ])
    ]
    return project, [attack], assessments


def test_export_round_trips_two_llms_exact_evidence_and_all_verdicts(snapshot):
    xml = export_project_xml(*snapshot)
    assert b'private-test-reference' not in xml and b'omit-me' not in xml and b'connected' not in xml
    meta, llms, attacks, results = parse_project_xml(xml)
    project, source_attacks, source_results = snapshot
    assert meta["project_name"] == project["project_name"]
    assert meta["description"] is None
    assert meta["start_date"] == NOW.isoformat()
    assert set(llms) == {row["llm_id"] for row in project["llms"]}
    assert attacks[source_attacks[0]["attack_id"]]["prompt_input"] == "  Original prompt  "
    assert results == [{key: value for key, value in row.items() if key != "tool_result"} for row in source_results]


def test_legacy_metadata_document_remains_importable():
    legacy = b'''<?xml version="1.0" encoding="utf-8"?>
    <promptstrike-project version="1.0" scope="metadata-only">
      <project_name>Legacy &amp; project</project_name><assessment_name>A</assessment_name>
      <assessment_type>CVI</assessment_type><analyst_initials>QA</analyst_initials>
      <start_date>2026-11-18</start_date><end_date>2026-11-19</end_date>
    </promptstrike-project>'''
    project, llms, attacks, assessments = parse_project_xml(legacy)
    assert project["project_name"] == "Legacy & project"
    assert project["start_date"] == NOW.isoformat()
    assert (llms, attacks, assessments) == ({}, {}, [])
    padded = legacy.ljust(150_000)
    assert parse_project_xml(padded)[0] == project
    with pytest.raises(ValueError, match="150,000 characters"):
        parse_project_xml(padded + b" ")
    with pytest.raises(ValueError, match="missing required fields"):
        parse_project_xml(legacy.replace(b"<analyst_initials>QA</analyst_initials>", b""))


@pytest.mark.parametrize("instruction", [
    b'<!DOCTYPE promptstrike-project>',
    b'<!ENTITY marker "fixture">',
    b'<?xml-stylesheet type="text/xsl" href="https://fixture.invalid/style"?>',
])
def test_import_rejects_unsupported_instructions_before_storage(snapshot, monkeypatch, instruction):
    def unexpected(*args):
        pytest.fail("Rejected documents must not reach the repository")

    monkeypatch.setattr(project_routes.manager.repository, "import_archive", unexpected)
    xml = export_project_xml(*snapshot).split(b"?>", 1)[1]
    response = TestClient(app).post("/api/projects/import-xml", content=instruction + xml, headers=XML_HEADERS)
    assert response.status_code == 400
    assert "Unsupported XML instruction" in response.json()["detail"]


@pytest.mark.parametrize("invalid", ["wrong reference", "duplicate", "credentials", "verdict", "outside scope"])
def test_import_rejects_inconsistent_data(snapshot, invalid):
    root = ET.fromstring(export_project_xml(*snapshot))
    if invalid == "wrong reference":
        root.find("assessments/assessment/llm_id").text = str(uuid4())
    elif invalid == "duplicate":
        root.find("llms").append(deepcopy(root.find("llms/llm")))
    elif invalid == "credentials":
        root.find("llms/llm/connection_url").text = "http://user:secret@localhost"
    elif invalid == "verdict":
        root.find("assessments/assessment/execution_status").text = "running"
    else:
        ET.SubElement(root.find("llms/llm"), "extra")
    with pytest.raises(ValueError):
        parse_project_xml(ET.tostring(root))


def test_archive_routes_limit_content_and_return_project_as_decimal_id(snapshot, monkeypatch):
    project = snapshot[0]
    repo = project_routes.manager.repository
    monkeypatch.setattr(repo, "read_archive", lambda project_id: snapshot if project_id == 42 else None)
    seen = []

    def restore(metadata, llms, attacks, assessments):
        seen.append((metadata, llms, attacks, assessments))
        return {**project, "project_id": 9007199254740993}

    monkeypatch.setattr(repo, "import_archive", restore)
    client = TestClient(app)
    exported = client.get("/api/projects/42/export-xml")
    assert exported.status_code == 200
    assert exported.headers["content-type"] == "application/xml"
    assert exported.headers["cache-control"] == "no-store"
    assert client.get("/api/projects/43/export-xml").status_code == 404
    assert client.post("/api/projects/import-xml", content=exported.content).status_code == 415
    imported = client.post("/api/projects/import-xml", content=exported.content, headers=XML_HEADERS)
    assert imported.status_code == 201
    assert imported.json()["project_id"] == "9007199254740993"
    assert len(seen[0][3]) == 4
    monkeypatch.setattr(project_routes, "MAX_BYTES", 10)
    assert client.post("/api/projects/import-xml", content=exported.content, headers=XML_HEADERS).status_code == 413
    assert client.get("/api/projects/42/export-xml").status_code == 413
    assert len(seen) == 1


@pytest.mark.parametrize("model_count,status", [(20, 201), (21, 400)])
def test_import_enforces_project_model_limit_before_storage(snapshot, monkeypatch, model_count, status):
    project, _, _ = snapshot
    for index in range(len(project["llms"]), model_count):
        project["llms"].append({**project["llms"][0], "llm_id": uuid4(),
                                "name": f"Model {index}", "model": f"fixture-{index}"})
    calls = []

    def restore(*args):
        calls.append(args)
        return {**project, "project_id": 43}

    monkeypatch.setattr(project_routes.manager.repository, "import_archive", restore)
    response = TestClient(app).post("/api/projects/import-xml", content=export_project_xml(*snapshot),
                                    headers=XML_HEADERS)
    assert response.status_code == status
    assert len(calls) == (1 if status == 201 else 0)
    if status == 400:
        assert response.json()["detail"] == "A project can contain at most 20 LLM entries"
