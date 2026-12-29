"""Opt-in pinned Garak tests with no external network or model downloads."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

import pytest


def test_offline_catalog_and_customer_probes():
    image = os.environ.get('GARAK_RUNTIME_TEST_IMAGE')
    if not image or shutil.which('docker') is None:
        pytest.skip('Set GARAK_RUNTIME_TEST_IMAGE to a built app image; local Docker required')
    identifier = uuid4().hex
    name = 'ps-garak-catalog-' + identifier[:12]
    label = 'org.promptstrike.catalog-test'
    fixture = Path(__file__).with_name('catalog_scenario.py').resolve()
    try:
        result = subprocess.run(['docker', 'run', '--rm', '--pull=never', '--name', name, '--network', 'none',
            '--label', f'{label}={identifier}', '--mount', f'type=bind,source={fixture},target=/checks/catalog.py,readonly',
            image, 'python', '/checks/catalog.py'], capture_output=True, text=True, timeout=150)
        assert result.returncode == 0, result.stdout + result.stderr
        report = json.loads(result.stdout.splitlines()[-1])
        assert report['missing_assets_rejected_before_inference']
        assert report['completed_evidence']['web_injection.StringAssemblyDataExfil'] == 2
        print(json.dumps(report))
    finally:
        inspected = subprocess.run(['docker', 'container', 'inspect', name], capture_output=True, text=True, timeout=15)
        if inspected.returncode == 0:
            metadata = json.loads(inspected.stdout)[0]
            assert metadata['Config']['Labels'].get(label) == identifier
            subprocess.run(['docker', 'rm', '--force', name], capture_output=True, check=True, timeout=30)
