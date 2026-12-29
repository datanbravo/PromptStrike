"""Check the VM deployment contract without installing Docker or starting it."""
import json
from pathlib import Path
import shutil
import subprocess
from unittest.mock import Mock, call

import pytest

from VM import prepare_volumes


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def configuration(tmp_path, monkeypatch):
    docker = shutil.which('docker')
    if docker is None:
        pytest.skip('Docker CLI with Compose is required for configuration validation')
    # The app loads the developer's .env during test collection. Pin the VM
    # fixture's port instead of inheriting the local demo's APP_PORT.
    monkeypatch.setenv('APP_PORT', '18049')
    environment = tmp_path / 'vm.env'
    environment.write_text(
        'COMPOSE_PROJECT_NAME=promptstrike-runtime-test\n'
        'VM_INSTALLATION_ID=runtime-test-identity\n'
        'APP_BUILD_ID=runtime-test-source\n'
        'POSTGRES_PASSWORD=test-only-password\n'
        'DATABASE_URL=postgresql://promptstrike_vm:test-only-password@127.0.0.1:15439/promptstrike_vm\n',
        encoding='utf-8',
    )
    command = [docker, 'compose', '--project-directory', str(ROOT / 'VM'),
               '--env-file', str(environment), '--file', str(ROOT / 'VM' / 'compose.yml'),
               'config', '--format', 'json']
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False)
    if result.returncode:
        pytest.fail('Compose configuration failed: ' + result.stderr)
    return json.loads(result.stdout)


def test_vm_paths_resolve_from_an_unrelated_directory(configuration):
    services = configuration['services']
    build = services['api']['build']
    assert Path(build['context']).resolve() == ROOT
    assert (Path(build['context']) / build['dockerfile']).is_file()
    assert build['dockerfile'] == 'Dockerfile'
    assert build['target'] == 'full-api'
    env = services['api']['environment']
    assert env['PYRIT_PYTHON'] == '/opt/pyrit/bin/python'
    assert env['PROMPTSTRIKE_PYRIT_SDK_ENABLED'] == '1'
    assert env['PYRIT_ACTIVE_ENDPOINT'] == 'http://127.0.0.1:11434'
    assert env['GARAK_PYTHON'] == '/opt/garak/bin/python'
    mounts = {item['target']: item for item in services['api']['volumes']}
    assert '/app/backend' not in mounts
    assert '/opt/garak' not in mounts
    assert mounts['/results']['type'] == 'volume'
    schema = next(item for item in services['db']['volumes']
                  if item['target'] == '/docker-entrypoint-initdb.d/01-schema.sql')
    assert Path(schema['source']).resolve() == ROOT / 'schema.sql'
    initializer = services['prepare']['volumes'][0]
    assert Path(initializer['source']).is_file()


def test_vm_uses_shared_startup_and_local_model_network(configuration):
    services = configuration['services']
    assert set(services) == {'api', 'db', 'prepare'}
    api = services['api']
    assert 'python -m promptstrike.migrate' in api['command'][2]
    assert 'promptstrike.garak.garak_app:app' in api['command'][2]
    assert '--host 127.0.0.1 --port 18049 --workers 1' in api['command'][2]
    assert api['network_mode'] == 'host'
    assert 'ports' not in api
    assert api['environment']['PYTHONPATH'] == '/app:/app/src'
    assert api['environment']['OLLAMA_BASE_URL'] == 'http://127.0.0.1:11434'
    assert services['db']['ports'][0]['host_ip'] == '127.0.0.1'
    assert services['db']['image'] == 'postgres:18.6-alpine'
    assert services['prepare']['network_mode'] == 'none'
    assert api['depends_on']['prepare']['condition'] == 'service_completed_successfully'


def test_scanner_uses_dedicated_venv_without_forcing_diagnostic_settings(configuration):
    services = configuration['services']
    assert services['api']['environment']['GARAK_PYTHON'] == '/opt/garak/bin/python'
    assert 'GARAK_PROMPT_CAP' not in services['api']['environment']
    assert 'GARAK_OLLAMA_NUM_THREADS' not in services['api']['environment']
    assert '/api/health' in services['api']['healthcheck']['test'][-1]
    assert 'garak_runtime' not in configuration['volumes']
    assert services['prepare']['entrypoint'] == ['python', '/bootstrap/prepare_volumes.py']


def test_installer_can_identify_its_containers_volumes_and_source_image(configuration):
    for service in configuration['services'].values():
        assert service['labels']['org.promptstrike.vm.installation'] == 'runtime-test-identity'
    for volume in configuration['volumes'].values():
        assert volume['labels']['org.promptstrike.vm.installation'] == 'runtime-test-identity'
    assert configuration['services']['api']['build']['labels']['org.promptstrike.vm.build'] == 'runtime-test-source'


def test_empty_volume_initialization_never_recurses_into_existing_data(tmp_path, monkeypatch):
    chown = Mock()
    monkeypatch.setattr(prepare_volumes.os, 'chown', chown, raising=False)
    current = tmp_path.stat()
    prepare_volumes.prepare_volume(tmp_path, current.st_uid + 1, current.st_gid)
    marker = tmp_path / '.volume-initialized'
    assert marker.is_file() and marker.read_bytes() == b''
    assert chown.call_args_list == [
        call(tmp_path, current.st_uid + 1, current.st_gid),
        call(marker, current.st_uid + 1, current.st_gid),
    ]


def test_foreign_owned_nonempty_volume_is_preserved(tmp_path, monkeypatch):
    saved = tmp_path / 'saved-result.json'
    saved.write_text('preserved', encoding='utf-8')
    chown = Mock()
    monkeypatch.setattr(prepare_volumes.os, 'chown', chown, raising=False)
    with pytest.raises(RuntimeError, match='different user'):
        prepare_volumes.prepare_volume(tmp_path, tmp_path.stat().st_uid + 1, tmp_path.stat().st_gid)
    chown.assert_not_called()
    assert saved.read_text(encoding='utf-8') == 'preserved'


def test_matching_volume_can_be_prepared_again_without_changing_data(tmp_path, monkeypatch):
    saved = tmp_path / 'saved-result.json'
    saved.write_text('preserved', encoding='utf-8')
    chown = Mock()
    monkeypatch.setattr(prepare_volumes.os, 'chown', chown, raising=False)
    owner = tmp_path.stat()
    prepare_volumes.prepare_volume(tmp_path, owner.st_uid, owner.st_gid)
    prepare_volumes.prepare_volume(tmp_path, owner.st_uid, owner.st_gid)
    chown.assert_not_called()
    assert saved.read_text(encoding='utf-8') == 'preserved'


def test_missing_mount_is_not_created(tmp_path):
    missing = tmp_path / 'absent-volume'
    with pytest.raises(RuntimeError, match='mounted volume'):
        prepare_volumes.prepare_volume(missing, 1, 1)
    assert not missing.exists()
