"""Opt-in real scanner checks for registered native and compatible model APIs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

import pytest


def test_registered_provider_transports_and_credential_redaction():
    image = os.environ.get('GARAK_RUNTIME_TEST_IMAGE')
    if not image or shutil.which('docker') is None:
        pytest.skip('Set GARAK_RUNTIME_TEST_IMAGE to a built app image; local Docker required')
    identity = uuid4().hex
    name = 'ps-garak-providers-' + identity[:12]
    label = 'org.promptstrike.provider-test'
    root = Path(__file__).resolve().parents[2]
    try:
        result = subprocess.run(['docker', 'run', '--rm', '--pull=never', '--name', name,
            '--label', f'{label}={identity}', '--network', 'none',
            '--mount', f'type=bind,source={root},target=/workspace,readonly', '--workdir', '/workspace',
            '-e', 'PYTHONPATH=/workspace:/workspace/src', '-e', 'PYTHONDONTWRITEBYTECODE=1',
            image, 'python', '-m', 'tests.garak.providers_scenario'],
            capture_output=True, text=True, timeout=100)
        assert result.returncode == 0, result.stdout + result.stderr
        report = json.loads(result.stdout.splitlines()[-1])
        assert report['responses'] == 15 and all(row['secret_absent'] for row in report['scans'])
    finally:
        inspected = subprocess.run(['docker', 'container', 'inspect', name], capture_output=True, text=True, timeout=15)
        if inspected.returncode == 0:
            metadata = json.loads(inspected.stdout)[0]
            assert metadata['Config']['Labels'].get(label) == identity
            subprocess.run(['docker', 'rm', '--force', name], capture_output=True, check=True, timeout=30)
