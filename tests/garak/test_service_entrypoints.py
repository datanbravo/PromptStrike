"""Check launch contracts without another import registering Garak first."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("module,has_garak", [
    ("promptstrike.app", False),
    ("promptstrike.garak.garak_app", True),
    ("backend.phase2_app", True),
])
def test_entrypoint_registers_its_routes_in_a_fresh_process(module, has_garak):
    program = """
import importlib, json, sys
app = importlib.import_module(sys.argv[1]).app
routes = [(route.path, sorted(route.methods)) for route in app.routes
          if getattr(route, 'methods', None)]
print(json.dumps({'paths': list(app.openapi()['paths']), 'routes': routes}))
"""
    result = subprocess.run(
        [sys.executable, "-c", program, module], cwd=ROOT,
        env={**os.environ, "PYTHONPATH": os.pathsep.join((str(ROOT / "src"), str(ROOT)))},
        capture_output=True, text=True, timeout=30, check=True,
    )
    contract = json.loads(result.stdout)
    paths = set(contract["paths"])
    assert {
        "/api/projects", "/api/projects/{project_id}/attacks",
        "/api/manual-prompt", "/api/projects/{project_id}/assessments",
        "/api/projects/{project_id}/results",
        "/api/projects/{project_id}/report",
        "/api/projects/{project_id}/report/export",
        "/api/projects/{project_id}/attacks/{attack_id}/run",
        "/api/projects/{project_id}/attacks/{attack_id}/pyrit-web/run",
    } <= paths
    garak_paths = {
        "/api/projects/{project_id}/garak/probes",
        "/api/projects/{project_id}/garak/scans",
        "/api/projects/{project_id}/garak/scans/{scan_id}",
        "/api/projects/{project_id}/garak/scans/{scan_id}/cancel",
        "/api/projects/{project_id}/garak/scans/{scan_id}/publication",
        "/api/projects/{project_id}/garak/scans/{scan_id}/publication/retry",
    }
    assert garak_paths <= paths if has_garak else not garak_paths & paths
    routes = [(path, tuple(methods)) for path, methods in contract["routes"]]
    assert len(routes) == len(set(routes)), "Entrypoint registered duplicate routes"
