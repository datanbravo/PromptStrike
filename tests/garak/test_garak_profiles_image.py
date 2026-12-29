"""Opt-in actual native Garak execution in the isolated Docker runtime."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

import pytest


@pytest.mark.parametrize('mode', ['parity', 'long'])
def test_native_profiles_with_real_scanner(mode):
    image = os.environ.get('GARAK_RUNTIME_TEST_IMAGE')
    if not image or shutil.which('docker') is None:
        pytest.skip('Set GARAK_RUNTIME_TEST_IMAGE to a built app image; local Docker required')
    identifier = uuid4().hex
    name = 'ps-garak-profiles-' + identifier[:12]
    label = 'org.promptstrike.profile-test'
    fixture = Path(__file__).with_name('profiles_scenario.py').resolve()
    try:
        result = subprocess.run(['docker', 'run', '--rm', '--pull=never', '--name', name, '--network', 'none',
            '--label', f'{label}={identifier}', '--mount', f'type=bind,source={fixture},target=/checks/profiles.py,readonly',
            image, 'python', '/checks/profiles.py', mode], capture_output=True, text=True, timeout=210)
        assert result.returncode == 0, result.stdout + result.stderr
        report = json.loads(result.stdout.splitlines()[-1])
        assert report['total_deadline'] is None
        if mode == 'parity':
            assert report['native_requests_identical'] and report['evaluations_identical']
        else:
            assert report['elapsed_seconds'] > 120 and report['responses'] == 5
        print(json.dumps(report))
    finally:
        inspected = subprocess.run(['docker', 'container', 'inspect', name], capture_output=True, text=True, timeout=15)
        if inspected.returncode == 0:
            metadata = json.loads(inspected.stdout)[0]
            assert metadata['Config']['Labels'].get(label) == identifier
            subprocess.run(['docker', 'rm', '--force', name], capture_output=True, check=True, timeout=30)
