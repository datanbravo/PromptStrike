"""Opt-in execution of the real Garak interpreter in the built application image."""
import ast
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.fixture
def image():
    image = os.environ.get('GARAK_RUNTIME_TEST_IMAGE')
    if not image or shutil.which('docker') is None:
        pytest.skip('Set GARAK_RUNTIME_TEST_IMAGE to a built app image; local Docker required')
    return image


def test_isolated_scanner_preserves_hex_execution_and_evidence(image):
    fixture = Path(__file__).with_name('venv_scenario.py').resolve()
    result = subprocess.run(['docker', 'run', '--rm', '--pull=never', '--network', 'none',
                             '--mount', f'type=bind,source={fixture},target=/checks/venv_scenario.py,readonly',
                             image, 'python', '/checks/venv_scenario.py'],
                            capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout.splitlines()[-1])
    assert report['runtime']['prefix'] == '/opt/garak'
    assert report['responses'] == 3 and report['partial'] is False
    assert report['transport'] == 'rest.RestGenerator'


@pytest.mark.parametrize('probe,executable', [('probe', 'python'),
    ('scanner_probe', '/opt/garak/bin/python'), ('sdk_probe', '/opt/pyrit/bin/python')])
def test_image_passes_installer_probe_and_dependency_check(image, probe, executable):
    installer = Path(__file__).resolve().parents[2] / 'scripts/setup_promptstrike.py'
    tree = ast.parse(installer.read_text(encoding='utf-8'))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'setup')
    assignment = next(node for node in ast.walk(function) if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == probe for target in node.targets))
    program = ast.literal_eval(assignment.value)
    command = ['docker', 'run', '--rm', '--pull=never', '--network', 'none',
               '--entrypoint', executable, image]
    imported = subprocess.run(command + ['-c', program], capture_output=True, text=True, timeout=180)
    assert imported.returncode == 0, imported.stdout + imported.stderr
    assert json.loads(imported.stdout.splitlines()[-1])['python_version'] == '3.14.7'
    checked = subprocess.run(command + ['-m', 'pip', 'check'], capture_output=True, text=True, timeout=60)
    assert checked.returncode == 0, checked.stdout + checked.stderr
