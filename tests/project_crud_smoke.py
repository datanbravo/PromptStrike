
#!/usr/bin/env python3

"""
PromptStrike Team 14 - Project CRUD Backend Tester

Tests:
    - Database health
    - Create project with configuration and multiple LLMs
    - Read and list projects
    - Update project configuration
    - Edit, add, and remove project LLMs
    - Preserve LLM associations during configuration-only updates
    - Input validation
    - Transaction rollback
    - Backward compatibility
    - Delete and missing-project behavior
    - Cleanup

Requires only Python's standard library.

Usage:
    python tests/project_crud_smoke.py
    python tests/project_crud_smoke.py http://127.0.0.1:8001
"""

import json
import sys
import uuid

from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


BASE = (
    sys.argv[1] if len(sys.argv) > 1
    else "http://127.0.0.1:8000"
).rstrip("/")

passed = 0
failed = 0

# Projects created by this tester, for cleanup.
created_ids = []


# HTTP REQUESTS

def request(method, path, data=None):
    body = (
        json.dumps(data).encode("utf-8")
        if data is not None else None
    )

    req = Request(
        BASE + path,
        data=body,
        method=method,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json"
        }
    )

    try:
        with urlopen(req, timeout=10) as res:
            raw = res.read()
            status = res.status

    except HTTPError as err:
        raw = err.read()
        status = err.code

    if not raw:
        return status, None

    try:
        return status, json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return status, raw.decode(
            "utf-8", errors="replace"
        )


# TEST HELPERS

def check(label, condition, detail=""):
    global passed, failed

    if condition:
        passed += 1
        print(f"PASS  {label}")
    else:
        failed += 1
        print(f"FAIL  {label}")

        if detail:
            print(f"      {str(detail)[:500]}")

    return bool(condition)


def require(label, condition, detail=""):
    if not check(label, condition, detail):
        raise RuntimeError(
            f"Cannot continue: {label}"
        )


def section(title):
    print(f"\n--- {title} ---")


def project_url(project_id):
    return f"/api/projects/{project_id}"


def get_project(project_id):
    return request(
        "GET",
        project_url(project_id)
    )


def valid_uuid(value):
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def valid_project_id(value):
    return (
        isinstance(value, str) and value.isascii() and value.isdecimal()
        and 0 < int(value) <= 9223372036854775807
    )


def llm_ids(project):
    return {
        llm["llm_id"]
        for llm in project.get("llms", [])
        if llm.get("llm_id")
    }


def has_llm(project, name, model=None):
    for llm in project.get("llms", []):
        if llm.get("name") != name:
            continue

        if model is not None and llm.get("model") != model:
            continue

        return True

    return False


def configuration_matches(project, expected):
    fields = (
        "target_environment",
        "risk_level",
        "attack_mode",
        "report_format",
    )

    return all(
        project.get(field) == expected.get(field)
        for field in fields
    )


def expect_bad_request(label, payload):
    status, result = request(
        "POST",
        "/api/projects",
        payload
    )

    check(
        label,
        status == 400,
        f"HTTP {status}: {result}"
    )


def expect_failed_update(label, project_id, payload):
    status, result = request(
        "PUT",
        project_url(project_id),
        payload
    )

    check(
        label,
        status == 400,
        f"HTTP {status}: {result}"
    )


# MAIN TESTS

def main():
    now = datetime.now(timezone.utc).replace(
        microsecond=0
    )

    unique = uuid.uuid4().hex[:10]
    name = f"CRUD-smoke-{unique}"

    payload = {
        "project_name": name,
        "assessment_name": "Automated smoke test",
        "assessment_type": "Manual",
        "start_date": now.isoformat(),
        "end_date": (
            now + timedelta(days=7)
        ).isoformat(),
        "analyst_initials": "QA",

        # New Project Configuration fields
        "target_environment": "Testing",
        "risk_level": "High",
        "attack_mode": "Conservative",
        "report_format": "PDF",

        # New manual LLM entries
        "llms": [
            {
                "name": f"Local-Llama-{unique}",
                "provider": "Local",
                "model": "llama-3",
                "connection_url": "http://localhost:8080"
            },
            {
                "name": f"OpenAI-Test-{unique}",
                "provider": "OpenAI",
                "model": "gpt-test",
                "connection_url": "https://api.example.com/v1"
            }
        ]
    }

    # TEST 1 - DATABASE HEALTH
    section("Database Connectivity")

    code, data = request("GET", "/api/health")

    require(
        "Database health check",
        code == 200
        and isinstance(data, dict)
        and data.get("database") == "connected",
        f"HTTP {code}: {data}"
    )

    # TEST 2 - CREATE PROJECT

    section("Create Project With Configuration and LLMs")

    code, created = request(
        "POST",
        "/api/projects",
        payload
    )

    # Track any created ID before other assertions.
    # This allows cleanup if a later test fails.
    if isinstance(created, dict):
        candidate = created.get("project_id")

        if valid_project_id(candidate):
            created_ids.append(candidate)

    require(
        "CREATE project returns HTTP 201",
        code == 201
        and isinstance(created, dict)
        and valid_project_id(created.get("project_id")),
        f"HTTP {code}: {created}"
    )

    project_id = created["project_id"]

    check(
        "Project name saved",
        created.get("project_name") == name
    )

    check(
        "Assessment name saved",
        created.get("assessment_name")
        == payload["assessment_name"]
    )

    check(
        "Assessment type saved",
        created.get("assessment_type")
        == payload["assessment_type"]
    )

    check(
        "Analyst initials saved",
        created.get("analyst_initials") == "QA"
    )

    check(
        "Configuration fields saved",
        configuration_matches(created, payload),
        created
    )

    created_llms = created.get("llms", [])

    require(
        "CREATE returns two LLM connections",
        isinstance(created_llms, list)
        and len(created_llms) == 2,
        created_llms
    )

    require(
        "Both LLMs have valid UUIDs",
        all(
            valid_uuid(llm.get("llm_id"))
            for llm in created_llms
        ),
        created_llms
    )

    check(
        "LLM connection names saved",
        {
            llm.get("name")
            for llm in created_llms
        } == {
            payload["llms"][0]["name"],
            payload["llms"][1]["name"]
        }
    )

    check(
        "LLM URLs saved",
        {
            llm.get("connection_url")
            for llm in created_llms
        } == {
            "http://localhost:8080",
            "https://api.example.com/v1"
        }
    )

    check(
        "New LLM connection status is unknown",
        all(
            llm.get("connection_status") == "unknown"
            for llm in created_llms
        )
    )

    original_ids = llm_ids(created)

    # TEST 3 - READ PROJECT

    section("Read Project")

    code, project = get_project(project_id)

    require(
        "READ created project returns HTTP 200",
        code == 200
        and isinstance(project, dict)
        and project.get("project_id") == project_id,
        f"HTTP {code}: {project}"
    )

    check(
        "READ returns persisted configuration",
        configuration_matches(project, payload)
    )

    check(
        "READ returns both persisted LLM links",
        llm_ids(project) == original_ids
    )

    # TEST 4 - LIST PROJECTS

    section("List Projects")

    code, projects = request(
        "GET",
        "/api/projects"
    )

    require(
        "LIST returns HTTP 200 and an array",
        code == 200 and isinstance(projects, list),
        f"HTTP {code}: {projects}"
    )

    listed = next(
        (
            p for p in projects
            if p.get("project_id") == project_id
        ),
        None
    )

    require(
        "LIST contains created project",
        listed is not None
    )

    check(
        "LIST includes configuration",
        configuration_matches(listed, payload)
    )

    check(
        "LIST includes associated LLMs",
        llm_ids(listed) == original_ids
    )

    # TEST 5 - UPDATE PROJECT AND LLMS

    section("Update Project and LLM Connections")

    first_llm_id = created_llms[0]["llm_id"]
    second_llm_id = created_llms[1]["llm_id"]

    updated_payload = {
        **payload,
        "project_name": name + "-updated",
        "target_environment": "Production",
        "risk_level": "Medium",
        "attack_mode": "Moderate",
        "report_format": "HTML",

        # Keep and edit the first LLM.
        # Remove the second by omitting its ID.
        # Add a third connection.
        "llms": [
            {
                "llm_id": first_llm_id,
                "name": f"Updated-Llama-{unique}",
                "provider": "Local",
                "model": "llama-3.1",
                "connection_url": "http://localhost:8081"
            },
            {
                "name": f"New-Model-{unique}",
                "provider": "Local",
                "model": "new-model",
                "connection_url": "http://localhost:9000"
            }
        ]
    }

    code, updated = request(
        "PUT",
        project_url(project_id),
        updated_payload
    )

    require(
        "UPDATE returns HTTP 200",
        code == 200 and isinstance(updated, dict),
        f"HTTP {code}: {updated}"
    )

    check(
        "Project name updated",
        updated.get("project_name")
        == updated_payload["project_name"]
    )

    check(
        "Configuration fields updated",
        configuration_matches(updated, updated_payload)
    )

    check(
        "Two LLMs remain associated",
        len(updated.get("llms", [])) == 2
    )

    check(
        "Existing LLM UUID preserved",
        first_llm_id in llm_ids(updated)
    )

    check(
        "Existing LLM details updated",
        has_llm(
            updated,
            f"Updated-Llama-{unique}",
            "llama-3.1"
        )
    )

    check(
        "New LLM added",
        has_llm(
            updated,
            f"New-Model-{unique}",
            "new-model"
        )
    )

    check(
        "Removed LLM no longer associated",
        second_llm_id not in llm_ids(updated)
    )

    updated_ids = llm_ids(updated)

    # TEST 6 - VERIFY UPDATE PERSISTENCE

    section("Verify Updated Data Persists")

    code, persisted = get_project(project_id)

    require(
        "READ after UPDATE returns HTTP 200",
        code == 200 and isinstance(persisted, dict),
        f"HTTP {code}: {persisted}"
    )

    check(
        "Updated project name persisted",
        persisted.get("project_name")
        == updated_payload["project_name"]
    )

    check(
        "Updated configuration persisted",
        configuration_matches(persisted, updated_payload)
    )

    check(
        "Updated LLM associations persisted",
        llm_ids(persisted) == updated_ids
    )

    # TEST 7 - CONFIGURATION-ONLY UPDATE

    section("Configuration-Only Update")

    # Deliberately omit llms so existing associations remain.
    config_only = {
        key: value
        for key, value in updated_payload.items()
        if key != "llms"
    }

    config_only["risk_level"] = "Low"
    config_only["report_format"] = "XML"

    code, config_result = request(
        "PUT",
        project_url(project_id),
        config_only
    )

    require(
        "Configuration-only UPDATE returns HTTP 200",
        code == 200 and isinstance(config_result, dict),
        f"HTTP {code}: {config_result}"
    )

    check(
        "Configuration-only changes applied",
        config_result.get("risk_level") == "Low"
        and config_result.get("report_format") == "XML"
    )

    check(
        "LLM associations preserved when omitted",
        llm_ids(config_result) == updated_ids
    )

    # Re-read to verify persistence.
    code, config_persisted = get_project(project_id)

    check(
        "Configuration-only update persisted",
        code == 200
        and isinstance(config_persisted, dict)
        and config_persisted.get("risk_level") == "Low"
        and config_persisted.get("report_format") == "XML"
        and llm_ids(config_persisted) == updated_ids
    )

    # TEST 8 - INPUT VALIDATION

    section("Input Validation")

    expect_bad_request(
        "REJECT blank project name",
        {**payload, "project_name": "   "}
    )

    expect_bad_request(
        "REJECT blank analyst initials",
        {**payload, "analyst_initials": "   "}
    )

    expect_bad_request(
        "REJECT missing start date",
        {**payload, "start_date": None}
    )

    expect_bad_request(
        "REJECT end date before start date",
        {
            **payload,
            "end_date": (
                now - timedelta(days=1)
            ).isoformat()
        }
    )

    expect_bad_request(
        "REJECT date without timezone",
        {
            **payload,
            "start_date": "2026-10-14T12:00:00"
        }
    )

    expect_bad_request(
        "REJECT invalid target environment",
        {
            **payload,
            "target_environment": "Space"
        }
    )

    expect_bad_request(
        "REJECT invalid risk level",
        {
            **payload,
            "risk_level": "Extreme"
        }
    )

    expect_bad_request(
        "REJECT invalid attack mode",
        {
            **payload,
            "attack_mode": "Automatic"
        }
    )

    expect_bad_request(
        "REJECT invalid report format",
        {
            **payload,
            "report_format": "DOCX"
        }
    )

    expect_bad_request(
        "REJECT LLMs that are not a list",
        {
            **payload,
            "llms": "not-a-list"
        }
    )

    expect_bad_request(
        "REJECT incomplete LLM entry",
        {
            **payload,
            "llms": [{"name": "Incomplete LLM"}]
        }
    )

    expect_bad_request(
        "REJECT invalid LLM URL",
        {
            **payload,
            "llms": [
                {
                    "name": "Invalid URL",
                    "provider": "Local",
                    "model": "test",
                    "connection_url": "localhost:8080"
                }
            ]
        }
    )

    expect_bad_request(
        "REJECT more than 20 LLMs",
        {
            **payload,
            "llms": [
                {
                    "name": f"Model-{i}",
                    "provider": "Local",
                    "model": "test",
                    "connection_url": "http://localhost:8080"
                }
                for i in range(21)
            ]
        }
    )

    expect_failed_update(
        "REJECT duplicate LLM IDs in UPDATE",
        project_id,
        {
            **config_only,
            "llms": [
                {
                    "llm_id": first_llm_id,
                    "name": "First",
                    "provider": "Local",
                    "model": "test",
                    "connection_url": "http://localhost:8080"
                },
                {
                    "llm_id": first_llm_id,
                    "name": "Duplicate",
                    "provider": "Local",
                    "model": "test",
                    "connection_url": "http://localhost:8081"
                }
            ]
        }
    )

    expect_failed_update(
        "REJECT unknown LLM ID in UPDATE",
        project_id,
        {
            **config_only,
            "llms": [
                {
                    "llm_id": str(uuid.uuid4()),
                    "name": "Unknown",
                    "provider": "Local",
                    "model": "test",
                    "connection_url": "http://localhost:8080"
                }
            ]
        }
    )

    # TEST 9 - TRANSACTION ROLLBACK

    section("Transaction Rollback")

    # A valid new LLM is inserted first.
    # The following unknown LLM ID should cause failure.
    # Neither the project nor its first LLM link should commit.
    rollback_name = f"Rollback-{uuid.uuid4().hex[:10]}"

    rollback_payload = {
        **payload,
        "project_name": rollback_name,
        "llms": [
            {
                "name": f"Rollback-LLM-{unique}",
                "provider": "Local",
                "model": "rollback-test",
                "connection_url": "http://localhost:9001"
            },
            {
                "llm_id": str(uuid.uuid4()),
                "name": "Unknown LLM",
                "provider": "Local",
                "model": "unknown",
                "connection_url": "http://localhost:9002"
            }
        ]
    }

    code, result = request(
        "POST",
        "/api/projects",
        rollback_payload
    )

    # Record a project if the server unexpectedly created one.
    if isinstance(result, dict):
        candidate = result.get("project_id")
        if valid_project_id(candidate):
            created_ids.append(candidate)

    check(
        "Failed create returns HTTP 400",
        code == 400,
        f"HTTP {code}: {result}"
    )

    code, projects = request(
        "GET",
        "/api/projects"
    )

    check(
        "Failed create leaves no project behind",
        code == 200
        and isinstance(projects, list)
        and not any(
            p.get("project_name") == rollback_name
            for p in projects
        )
    )

    # TEST 10 - BACKWARD COMPATIBILITY

    section("Backward Compatibility")

    legacy_payload = {
        "project_name": f"Legacy-{unique}",
        "assessment_name": "Basic CRUD",
        "assessment_type": "Manual",
        "start_date": now.isoformat(),
        "end_date": (now + timedelta(days=7)).isoformat(),
        "analyst_initials": "QA"
    }

    code, legacy = request(
        "POST",
        "/api/projects",
        legacy_payload
    )

    if isinstance(legacy, dict):
        candidate = legacy.get("project_id")
        if valid_project_id(candidate):
            created_ids.append(candidate)

    require(
        "CREATE without configuration and LLM fields",
        code == 201
        and isinstance(legacy, dict)
        and valid_project_id(legacy.get("project_id")),
        f"HTTP {code}: {legacy}"
    )

    legacy_id = legacy["project_id"]

    check(
        "Default environment is Production",
        legacy.get("target_environment") == "Production"
    )

    check(
        "Default risk level is Medium",
        legacy.get("risk_level") == "Medium"
    )

    check(
        "Default attack mode is Moderate",
        legacy.get("attack_mode") == "Moderate"
    )

    check(
        "Default report format is PDF and HTML",
        legacy.get("report_format") == "PDF and HTML"
    )

    check(
        "Project without LLMs returns empty list",
        legacy.get("llms") == []
    )

    code, _ = request(
        "DELETE",
        project_url(legacy_id)
    )

    check(
        "DELETE legacy project",
        code == 204
    )

    if code == 204:
        created_ids.remove(legacy_id)

    # TEST 11 - DELETE PROJECT

    section("Delete Project")

    code, result = request(
        "DELETE",
        project_url(project_id)
    )

    require(
        "DELETE project returns HTTP 204",
        code == 204,
        f"HTTP {code}: {result}"
    )

    created_ids.remove(project_id)

    code, result = get_project(project_id)

    check(
        "READ deleted project returns HTTP 404",
        code == 404
    )

    code, result = request(
        "DELETE",
        project_url(project_id)
    )

    check(
        "DELETE again returns HTTP 404",
        code == 404
    )

    code, projects = request(
        "GET",
        "/api/projects"
    )

    check(
        "Deleted project absent from LIST",
        code == 200
        and isinstance(projects, list)
        and all(
            p.get("project_id") != project_id
            for p in projects
        )
    )

    # TEST 12 - UNKNOWN PROJECT

    section("Missing Project")

    missing_id = "9223372036854775807"

    code, result = get_project(missing_id)

    check(
        "GET unknown project returns 404",
        code == 404
    )

    code, result = request(
        "PUT",
        project_url(missing_id),
        config_only
    )

    check(
        "UPDATE unknown project returns 404",
        code == 404
    )

    code, result = request(
        "DELETE",
        project_url(missing_id)
    )

    check(
        "DELETE unknown project returns 404",
        code == 404
    )


# CLEANUP
def cleanup():
    if not created_ids:
        return

    section("Cleanup")

    for pid in list(created_ids):
        try:
            code, result = request(
                "DELETE",
                project_url(pid)
            )

            if code in (204, 404):
                print(
                    f"CLEANUP project {pid}: HTTP {code}"
                )
                created_ids.remove(pid)
            else:
                print(
                    f"WARNING Could not delete {pid}: "
                    f"HTTP {code}: {result}"
                )

        except Exception as exc:
            print(
                f"WARNING Cleanup failed for {pid}: {exc}"
            )


# RUN TESTS
print("=" * 60)
print("PROMPTSTRIKE - TEAM 14 PROJECT CRUD TESTS")
print("=" * 60)
print(f"Backend: {BASE}")

try:
    main()

except (
    RuntimeError,
    URLError,
    TimeoutError,
    OSError,
    ValueError,
    TypeError,
    KeyError
) as exc:
    print(f"\nERROR {exc}")
    failed += 1

finally:
    cleanup()


print("\n" + "=" * 60)
print("TEST RESULTS")
print("=" * 60)
print(f"Passed: {passed}")
print(f"Failed: {failed}")
print(f"Total:  {passed + failed}")

if failed == 0:
    print("\nRESULT: ALL TESTS PASSED")
else:
    print("\nRESULT: SOME TESTS FAILED")

sys.exit(1 if failed else 0)
