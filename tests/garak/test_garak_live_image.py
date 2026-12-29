"""Opt-in real scanner streaming and interruption checks on disposable Docker."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

import pytest


def test_live_evidence_and_html_outcomes():
    image = os.environ.get('GARAK_RUNTIME_TEST_IMAGE')
    if not image or shutil.which('docker') is None:
        pytest.skip('Set GARAK_RUNTIME_TEST_IMAGE to a built app image; local Docker required')
    identifier = uuid4().hex
    name = 'ps-garak-live-' + identifier[:12]
    label = 'org.promptstrike.live-test'
    fixture = Path(__file__).with_name('live_scenario.py').resolve()
    try:
        result = subprocess.run(['docker', 'run', '--rm', '--pull=never', '--name', name, '--network', 'none',
            '--label', f'{label}={identifier}', '--mount', f'type=bind,source={fixture},target=/checks/live.py,readonly',
            image, 'python', '/checks/live.py'], capture_output=True, text=True, timeout=100)
        assert result.returncode == 0, result.stdout + result.stderr
        report = json.loads(result.stdout.splitlines()[-1])
        assert report['complete']['live_response'] and report['cancel']['partial'] and report['timeout']['partial']
        assert report['html_failure']['execution'] == 'finished'
        print(json.dumps(report))
    finally:
        inspected = subprocess.run(['docker', 'container', 'inspect', name], capture_output=True, text=True, timeout=15)
        if inspected.returncode == 0:
            metadata = json.loads(inspected.stdout)[0]
            assert metadata['Config']['Labels'].get(label) == identifier
            subprocess.run(['docker', 'rm', '--force', name], capture_output=True, check=True, timeout=30)
