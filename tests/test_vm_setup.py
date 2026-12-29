"""Exercise checkout dependency preparation without changing the host."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
from unittest.mock import Mock

import pytest

from scripts import setup_promptstrike as setup


@pytest.fixture
def source(tmp_path):
    files = ('Dockerfile', '.dockerignore', 'requirements.txt', 'schema.sql',
             'VM/compose.yml', 'VM/prepare_volumes.py', 'scripts/setup_promptstrike.py',
             'src/promptstrike/app.py', 'src/promptstrike/garak/garak_app.py', 'frontend-sveltekit/src/app.html',
             'frontend-sveltekit/package.json', 'frontend-sveltekit/package-lock.json',
             'frontend-sveltekit/.npmrc')
    for name in files:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('fixture\n', encoding='utf-8')
    return tmp_path


def configuration(root):
    values = setup.new_config(root)
    fingerprint = setup.source_fingerprint(root)
    values.update(APP_IMAGE='promptstrike-vm:' + fingerprint[:20], APP_BUILD_ID=fingerprint)
    return values


def image(fingerprint=None):
    return {'Id': 'sha256:fixture', 'Os': 'linux', 'Architecture': 'amd64',
            'Config': {'Labels': {setup.BUILD_LABEL: fingerprint} if fingerprint else {}}}


class FakeCommands(setup.Commands):
    """Model image preparation without running the app or a Docker engine."""
    def __init__(self, root, images=None):
        self.messages = []
        super().__init__(root, self.messages.append)
        self.calls = []
        self.images = images if images is not None else {setup.DB_IMAGE: image()}
        self.fail_build = False
        self.volumes = ''

    def run(self, arguments, label, **options):
        self.calls.append(arguments)
        self.log(label)
        output = self.volumes if 'volume' in arguments else ''
        return subprocess.CompletedProcess(arguments, 0, output, '')

    def image(self, name):
        return self.images.get(name)

    def dc(self, arguments, label, **options):
        result = self.run(arguments, label, **options)
        if arguments == ['build', 'api']:
            if self.fail_build:
                raise setup.SetupError('Controlled interrupted build.')
            self.images[self.values['APP_IMAGE']] = image(self.values['APP_BUILD_ID'])
        if arguments == ['pull', 'db']:
            self.images[setup.DB_IMAGE] = image()
        if arguments[0] == 'run':
            if '/opt/pyrit/bin/python' in arguments:
                result.stdout = json.dumps({'python_version': '3.14.7', 'pyrit_version': '1.1.0'})
            elif '/opt/garak/bin/python' in arguments:
                result.stdout = json.dumps({'python_version': '3.14.7', 'garak_version': '0.17.0',
                                            'prefix': '/opt/garak',
                                            'generator': 'ollama.OllamaGeneratorChat', 'num_thread': 1})
            else:
                result.stdout = json.dumps({'python_version': '3.14.7', 'garak_python': '/opt/garak/bin/python',
                                            'generator': 'ollama.OllamaGeneratorChat', 'num_thread': 1})
        return result


@pytest.fixture
def services(monkeypatch):
    monkeypatch.setattr(setup, 'ensure_docker', Mock())
    monkeypatch.setattr(setup, 'ensure_model', Mock())
    monkeypatch.setattr(setup, 'check_ports', Mock())
    monkeypatch.setattr(setup, 'local_json', lambda url: {'status': 'ok', 'database': 'connected'})


def test_preparation_reuses_images_without_customer_sh_or_service_start(source, services):
    first = FakeCommands(source)
    result = setup.setup(first)
    environment = source / 'VM/.env.vm'
    saved = environment.read_bytes()
    assert first.calls.count(['build', 'api']) == 1
    assert result['installation_prepared'] is True
    assert result['services_started'] is False
    assert result['python_version'] == '3.14.7'
    assert result['pyrit_python_version'] == '3.14.7'
    assert result['garak_version'] == '0.17.0'
    assert result['garak_python_version'] == '3.14.7'
    assert result['garak_python'] == '/opt/garak/bin/python'
    assert result['garak_installation'] == '/opt/garak'
    assert result['pyrit_version'] == '1.1.0'
    assert not any(message.startswith('WARNING:') for message in first.messages)
    assert result['garak_generator'] == 'ollama.OllamaGeneratorChat' and result['ollama_num_threads'] == 1
    second = FakeCommands(source, first.images)
    repeated = setup.setup(second)
    assert environment.read_bytes() == saved
    assert repeated['project'] == result['project']
    assert repeated['images'] == result['images']
    assert not any(call[0] in {'build', 'pull', 'down'} for call in second.calls)
    assert not any(call[0] in {'up', 'start', 'exec'} for call in first.calls + second.calls)
    assert any(call[:4] == ['run', '--rm', '--no-deps', '-T'] for call in first.calls)
    for call in first.calls:
        if call[0] == 'run':
            compile(call[-1], '<dependency-probe>', 'exec')
    probe = next(call[-1] for call in first.calls if call[0] == 'run')
    assert 'GarakService.from_environment' in probe and 'service.generator_type' in probe
    assert "import_module('garak.generators.' + module)" not in probe
    scanner_probe = next(call[-1] for call in first.calls if '/opt/garak/bin/python' in call)
    assert "import_module('garak.generators.' + module)" in scanner_probe
    assert 'sys.prefix != sys.base_prefix' in scanner_probe
    assert first.values['POSTGRES_PASSWORD'] not in '\n'.join(first.messages + second.messages)
    assert first.values['PROMPTSTRIKE_OPERATOR_TOKEN'] not in '\n'.join(first.messages + second.messages)


def test_dockerfile_edit_builds_one_new_image(source, services):
    first = FakeCommands(source)
    original = setup.setup(first)

    (source / 'Dockerfile').write_text('changed Dockerfile\n', encoding='utf-8')
    second = FakeCommands(source, first.images)
    updated = setup.setup(second)

    assert second.calls.count(['build', 'api']) == 1
    assert updated['build_fingerprint'] != original['build_fingerprint']
    assert second.values['APP_IMAGE'] != first.values['APP_IMAGE']

    third = FakeCommands(source, second.images)
    assert setup.setup(third)['images'] == updated['images']
    assert ['build', 'api'] not in third.calls


def test_existing_vm_gains_sdk_configuration_without_rotating_database_credentials(source, services):
    legacy = configuration(source)
    legacy.pop('PROMPTSTRIKE_OPERATOR_TOKEN')
    legacy.pop('PYRIT_ACTIVE_LLM_ID')
    setup.save_config(source / 'VM/.env.vm', legacy)
    first = FakeCommands(source)
    result = setup.setup(first)
    saved = setup.read_config(source / 'VM/.env.vm', source)
    assert saved['POSTGRES_PASSWORD'] == legacy['POSTGRES_PASSWORD']
    assert saved['DATABASE_URL'] == legacy['DATABASE_URL']
    assert len(saved['PROMPTSTRIKE_OPERATOR_TOKEN']) == 64
    assert result['pyrit_target_configured'] is False
    second = FakeCommands(source, first.images)
    setup.setup(second)
    assert setup.read_config(source / 'VM/.env.vm', source) == saved


def test_missing_sdk_dependency_is_not_reported_as_prepared(source, services, monkeypatch):
    commands = FakeCommands(source)
    original = commands.dc

    def dc(arguments, label, **options):
        if '/opt/pyrit/bin/python' in arguments:
            raise setup.SetupError('PyRIT dependency check failed.')
        return original(arguments, label, **options)

    monkeypatch.setattr(commands, 'dc', dc)
    with pytest.raises(setup.SetupError, match='PyRIT dependency'):
        setup.setup(commands)
    assert not any(call[0] == 'up' for call in commands.calls)


@pytest.mark.parametrize('fault', [{'prefix': '/usr/local'}, {'garak_version': '0.17.1'}, None])
def test_invalid_isolated_scanner_is_not_reported_as_prepared(source, services, monkeypatch, fault):
    commands = FakeCommands(source)
    original = commands.dc

    def dc(arguments, label, **options):
        result = original(arguments, label, **options)
        if '/opt/garak/bin/python' in arguments:
            payload = json.loads(result.stdout)
            result.stdout = 'invalid-json' if fault is None else json.dumps(payload | fault)
        return result

    monkeypatch.setattr(commands, 'dc', dc)
    with pytest.raises(setup.SetupError, match='isolated Garak dependency'):
        setup.setup(commands)
    assert not any(call[0] == 'up' for call in commands.calls)


def test_missing_isolated_scanner_dependency_stops_preparation(source, services, monkeypatch):
    commands = FakeCommands(source)
    original = commands.dc

    def dc(arguments, label, **options):
        if '/opt/garak/bin/python' in arguments:
            raise setup.SetupError('Isolated Garak import failed.')
        return original(arguments, label, **options)

    monkeypatch.setattr(commands, 'dc', dc)
    with pytest.raises(setup.SetupError, match='Isolated Garak import failed'):
        setup.setup(commands)
    assert not any(call[0] == 'up' for call in commands.calls)


def test_interrupted_build_keeps_environment_and_can_retry(source, services):
    first = FakeCommands(source)
    first.fail_build = True
    with pytest.raises(setup.SetupError, match='interrupted'):
        setup.setup(first)
    original = (source / 'VM/.env.vm').read_bytes()
    second = FakeCommands(source, first.images)
    setup.setup(second)
    assert (source / 'VM/.env.vm').read_bytes() == original
    assert not any('down' in call or 'rm' in call for call in first.calls + second.calls)


def test_missing_environment_with_existing_volumes_does_not_create_password(source, services):
    commands = FakeCommands(source)
    commands.volumes = 'retained-database-volume\n'
    with pytest.raises(setup.SetupError, match='recover the original'):
        setup.setup(commands)
    assert not (source / 'VM/.env.vm').exists()
    assert not any(call[0] in {'up', 'build', 'pull'} for call in commands.calls)


def test_changed_source_rebuilds_image_but_preserves_database_settings(source, services):
    first = FakeCommands(source)
    setup.setup(first)
    values = setup.read_config(source / 'VM/.env.vm', source)
    (source / 'src/promptstrike/app.py').write_text('new code', encoding='utf-8')
    second = FakeCommands(source, first.images)
    setup.setup(second)
    saved = setup.read_config(source / 'VM/.env.vm', source)
    for key in ('POSTGRES_PASSWORD', 'DATABASE_URL', 'COMPOSE_PROJECT_NAME', 'POSTGRES_PORT', 'APP_PORT'):
        assert saved[key] == values[key]
    assert second.calls.count(['build', 'api']) == 1
    assert not any(call[0] in {'up', 'start'} for call in second.calls)


def test_dependency_failure_is_not_reported_as_prepared(source, services, monkeypatch):
    commands = FakeCommands(source)
    original = commands.dc

    def dc(arguments, label, **options):
        if arguments[0] == 'run':
            raise setup.SetupError('Garak dependency check failed.')
        return original(arguments, label, **options)

    monkeypatch.setattr(commands, 'dc', dc)
    with pytest.raises(setup.SetupError, match='dependency check failed'):
        setup.setup(commands)
    assert not any(call[0] == 'up' for call in commands.calls)


@pytest.mark.parametrize('change', [
    {'DATABASE_URL': 'postgresql://wrong:wrong@127.0.0.1:15439/other'},
    {'POSTGRES_PASSWORD': 'unsafe$value' * 4},
    {'APP_PORT': '11434'},
    {'VM_INSTALLATION_ID': 'another-installation'},
])
def test_inconsistent_existing_configuration_is_rejected_without_overwrite(source, change):
    values = configuration(source)
    values.update(change)
    path = source / 'VM/.env.vm'
    setup.save_config(path, values)
    original = path.read_bytes()
    with pytest.raises(setup.SetupError):
        setup.read_config(path, source)
    assert path.read_bytes() == original


def test_config_rejects_duplicate_and_unknown_keys(source):
    path = source / 'VM/.env.vm'
    setup.save_config(path, configuration(source))
    original = path.read_text(encoding='utf-8')
    for extra in ('APP_PORT=18049\n', 'EXTRA_KEY=value\n'):
        path.write_text(original + extra, encoding='utf-8')
        with pytest.raises(setup.SetupError, match='unknown, duplicate'):
            setup.read_config(path, source)


def test_source_identity_ignores_private_and_generated_files_but_detects_code(source):
    original = setup.source_fingerprint(source)
    (source / 'VM/.env.vm').write_text('secret', encoding='utf-8')
    generated = source / 'frontend-sveltekit/node_modules/tool/index.js'
    generated.parent.mkdir(parents=True)
    generated.write_text('generated', encoding='utf-8')
    assert setup.source_fingerprint(source) == original
    (source / 'src/promptstrike/garak/garak_app.py').write_text('changed code', encoding='utf-8')
    assert setup.source_fingerprint(source) != original


def test_shell_variables_cannot_override_private_compose_values(source, monkeypatch):
    monkeypatch.setenv('POSTGRES_PASSWORD', 'wrong-shell-password')
    monkeypatch.setenv('COMPOSE_FILE', 'wrong-compose.yml')
    monkeypatch.setenv('DOCKER_HOST', 'tcp://other-host:2375')
    run = Mock(return_value=subprocess.CompletedProcess([], 0, '', ''))
    monkeypatch.setattr(setup.subprocess, 'run', run)
    commands = setup.Commands(source, lambda message: None)
    commands.values = configuration(source)
    commands.dc(['config', '--quiet'], 'Validate VM', capture=True)
    arguments = run.call_args.args[0]
    environment = run.call_args.kwargs['env']
    assert arguments[:4] == ['sudo', 'docker', '--host', 'unix:///var/run/docker.sock']
    assert str(source / 'VM/compose.yml') in arguments
    assert environment['POSTGRES_PASSWORD'] == commands.values['POSTGRES_PASSWORD']
    assert 'COMPOSE_FILE' not in environment and 'DOCKER_HOST' not in environment


def test_failed_command_does_not_disclose_captured_configuration(source, monkeypatch):
    secret = 'private-captured-output'
    monkeypatch.setattr(setup.subprocess, 'run', Mock(return_value=subprocess.CompletedProcess([], 1, secret, secret)))
    messages = []
    commands = setup.Commands(source, messages.append)
    with pytest.raises(setup.SetupError) as error:
        commands.dc(['config', '--quiet'], 'Validate VM', capture=True)
    assert secret not in str(error.value) + '\n'.join(messages)


@pytest.mark.parametrize('metadata', [
    {'Os': 'linux', 'Architecture': 'arm64'},
    {'Os': 'windows', 'Architecture': 'amd64'},
    image('wrong-source'),
])
def test_existing_mismatched_image_is_preserved_for_review(source, metadata):
    commands = FakeCommands(source)
    commands.values = configuration(source)
    commands.images[commands.values['APP_IMAGE']] = metadata
    with pytest.raises(setup.SetupError):
        setup.ensure_images(commands, commands.values['APP_BUILD_ID'])
    assert commands.calls == []


def test_preparation_only_fetches_missing_image(source):
    commands = FakeCommands(source, images={})
    commands.values = configuration(source)
    commands.images[commands.values['APP_IMAGE']] = image(commands.values['APP_BUILD_ID'])
    setup.ensure_images(commands, commands.values['APP_BUILD_ID'])
    assert commands.calls == [['pull', 'db']]


def test_existing_docker_and_model_are_reused_without_installing(source, monkeypatch):
    messages = []
    commands = setup.Commands(source, messages.append)
    calls = []

    def run(arguments, label, **options):
        calls.append(arguments)
        output = ('Docker version 29.7.2, build fixture' if '--version' in arguments else
                  '5.6.1' if 'compose' in arguments else '29.7.2' if 'version' in arguments else 'linux')
        return subprocess.CompletedProcess(arguments, 0, output, '')

    monkeypatch.setattr(commands, 'run', run)
    monkeypatch.setattr(setup.shutil, 'which', lambda name: '/usr/bin/' + name)
    install = Mock()
    monkeypatch.setattr(setup, 'install_docker', install)
    monkeypatch.setattr(setup, 'local_json', lambda url: {'models': [{'name': setup.MODEL}]})
    setup.ensure_docker(commands)
    setup.ensure_model(commands)
    install.assert_not_called()
    assert not any('apt-get' in call or 'pull' in call or 'systemctl' in call for call in calls)
    assert not any(message.startswith('WARNING:') for message in messages)


def test_missing_model_is_pulled_and_verified(source, monkeypatch):
    monkeypatch.setattr(setup.shutil, 'which', lambda name: '/usr/bin/' + name)
    monkeypatch.setattr(setup, 'local_json', Mock(side_effect=[{'models': []}, {'models': [{'name': setup.MODEL}]}]))
    commands = FakeCommands(source)
    setup.ensure_model(commands)
    assert commands.calls == [['ollama', 'pull', setup.MODEL]]


def test_installed_but_stopped_engine_can_start(source, monkeypatch):
    commands = setup.Commands(source, lambda message: None)
    calls = []
    attempts = iter([1, 0])

    def run(arguments, label, **options):
        calls.append(arguments)
        if '--version' in arguments:
            return subprocess.CompletedProcess(arguments, 0, 'Docker version 29.7.2, build fixture', '')
        if 'version' in arguments:
            return subprocess.CompletedProcess(arguments, 0, '5.6.1' if 'compose' in arguments else '29.7.2', '')
        if 'info' in arguments:
            return subprocess.CompletedProcess(arguments, next(attempts), 'linux', '')
        return subprocess.CompletedProcess(arguments, 0, '', '')

    monkeypatch.setattr(commands, 'run', run)
    monkeypatch.setattr(setup.shutil, 'which', lambda name: '/usr/bin/' + name)
    setup.ensure_docker(commands)
    assert ['sudo', 'systemctl', 'start', 'docker'] in calls
    assert not any('apt-get' in call for call in calls)


def test_missing_docker_invokes_installation_and_rechecks_tools(source, monkeypatch):
    monkeypatch.setattr(setup.shutil, 'which', lambda name: None if name == 'docker' else '/usr/bin/' + name)
    commands = FakeCommands(source)
    original = commands.run

    def run(arguments, label, **options):
        result = original(arguments, label, **options)
        result.stdout = ('Docker version 29.7.2, build fixture' if '--version' in arguments else
                         '5.6.1' if 'compose' in arguments else '29.7.2' if 'version' in arguments else 'linux')
        return result

    monkeypatch.setattr(commands, 'run', run)
    install = Mock()
    monkeypatch.setattr(setup, 'install_docker', install)
    setup.ensure_docker(commands)
    install.assert_called_once_with(commands)
    assert any('version' in call for call in commands.calls)
    assert any('info' in call for call in commands.calls)


@pytest.mark.parametrize('component', ['client', 'engine'])
@pytest.mark.parametrize('version', ['27.4.0', '29.7.3', '29.7.2-rc.1', ''])
def test_mismatched_docker_warns_and_continues(source, monkeypatch, component, version):
    commands = FakeCommands(source)
    monkeypatch.setattr(setup.shutil, 'which', lambda name: '/usr/bin/' + name)

    def run(arguments, label, **options):
        commands.calls.append(arguments)
        if '--version' in arguments:
            output = 'Docker version ' + (version if component == 'client' else '29.7.2') + ', build fixture'
        elif 'compose' in arguments:
            output = '5.6.1'
        elif 'version' in arguments:
            output = version if component == 'engine' else '29.7.2'
        else:
            output = 'linux'
        return subprocess.CompletedProcess(arguments, 0, output, '')

    monkeypatch.setattr(commands, 'run', run)
    install = Mock()
    monkeypatch.setattr(setup, 'install_docker', install)
    setup.ensure_docker(commands)
    warnings = [message for message in commands.messages if message.startswith('WARNING:')]
    assert len(warnings) == 1
    assert ('Docker CLI' if component == 'client' else 'Docker Engine') in warnings[0]
    assert '29.7.2' in warnings[0]
    install.assert_not_called()
    assert not any('apt-get' in call or 'systemctl' in call for call in commands.calls)


def test_fresh_docker_installation_pins_engine_and_cli(source, tmp_path, monkeypatch):
    host = tmp_path / 'host'
    key = host / 'etc/apt/keyrings/promptstrike-docker.asc'
    key.parent.mkdir(parents=True)
    key.write_text('existing repository key')
    (source / 'VM/evidence').mkdir()
    monkeypatch.setattr(setup, 'Path', lambda path:
                        host / str(path).lstrip('/') if str(path).startswith('/etc/') else Path(path))
    commands = FakeCommands(source)
    setup.install_docker(commands)
    install = next(call for call in commands.calls if 'docker-compose-plugin' in call)
    assert 'docker-ce=5:29.7.2-1~debian.13~trixie' in install
    assert 'docker-ce-cli=5:29.7.2-1~debian.13~trixie' in install
    assert '--no-upgrade' in install
    assert 'docker-ce' not in install and 'docker-ce-cli' not in install


def test_foreign_compose_project_is_rejected(source, monkeypatch):
    commands = setup.Commands(source, lambda message: None)
    commands.values = configuration(source)
    monkeypatch.setattr(commands, 'run', Mock(return_value=subprocess.CompletedProcess([], 0, 'container-id', '')))
    monkeypatch.setattr(commands, 'metadata', Mock(return_value=[{'Config': {'Labels': {
        'com.docker.compose.service': 'db',
        'com.docker.compose.project.working_dir': '/another/install/VM',
    }}}]))
    with pytest.raises(setup.SetupError, match='another setup'):
        setup.owned_containers(commands)


@pytest.mark.parametrize('role', ['api', 'database', 'helper1'])
def test_legacy_recovery_labels_do_not_mask_source_services(source, monkeypatch, role):
    commands = setup.Commands(source, lambda message: None)
    commands.values = configuration(source)
    identity = commands.values['VM_INSTALLATION_ID']
    original = {'Name': '/source-api', 'Config': {'Labels': {
        'com.docker.compose.service': 'api',
        setup.INSTALL_LABEL: identity,
        'com.docker.compose.project.working_dir': str(source / 'VM'),
    }}}
    recovery = {'Name': f'/ps-garak-recovery-{identity}-' + 'a' * 32 + '-' + role,
                'Config': {'Labels': {
                    'com.docker.compose.service': 'api',
                    'com.docker.compose.project': commands.values['COMPOSE_PROJECT_NAME'],
                    'org.promptstrike.garak-recovery.installation': identity,
                    'org.promptstrike.garak-recovery.run': 'a' * 32,
                    'org.promptstrike.garak-recovery.role': role,
                }}}
    monkeypatch.setattr(commands, 'run', Mock(return_value=subprocess.CompletedProcess([], 0, 'source recovery', '')))
    monkeypatch.setattr(commands, 'metadata', Mock(return_value=[original, recovery]))
    assert setup.owned_containers(commands) == [original]
    assert commands.run.call_count == 1  # Discovery does not delete the older recovery.


@pytest.mark.parametrize('fault', ['name', 'owner', 'run', 'role', 'installation'])
def test_recovery_markers_cannot_hide_foreign_or_ambiguous_containers(source, monkeypatch, fault):
    commands = setup.Commands(source, lambda message: None)
    commands.values = configuration(source)
    identity = commands.values['VM_INSTALLATION_ID']
    container = {'Name': f'/ps-garak-recovery-{identity}-' + 'a' * 32 + '-api',
                 'Config': {'Labels': {
                     'com.docker.compose.service': 'api',
                     'org.promptstrike.garak-recovery.installation': identity,
                     'org.promptstrike.garak-recovery.run': 'a' * 32,
                     'org.promptstrike.garak-recovery.role': 'api',
                 }}}
    if fault == 'name':
        container['Name'] = '/other-installation-api'
    else:
        key = {'owner': 'org.promptstrike.garak-recovery.installation',
               'run': 'org.promptstrike.garak-recovery.run',
               'role': 'org.promptstrike.garak-recovery.role',
               'installation': setup.INSTALL_LABEL}[fault]
        container['Config']['Labels'][key] = 'foreign'
    monkeypatch.setattr(commands, 'run', Mock(return_value=subprocess.CompletedProcess([], 0, 'foreign', '')))
    monkeypatch.setattr(commands, 'metadata', Mock(return_value=[container]))
    with pytest.raises(setup.SetupError, match='another setup'):
        setup.owned_containers(commands)
    assert commands.run.call_count == 1


@pytest.mark.parametrize('entrypoint', ['promptstrike.garak.garak_app:app',
                                      'backend.garak.garak_app:app', 'backend.garak_app:app'])
def test_busy_ports_require_matching_healthy_services(source, monkeypatch, entrypoint):
    listener = Mock()
    listener.__enter__ = Mock(return_value=listener)
    listener.__exit__ = Mock(return_value=False)
    listener.bind.side_effect = OSError('already in use')
    monkeypatch.setattr(setup.socket, 'socket', Mock(return_value=listener))
    values = configuration(source)
    containers = [
        {'Config': {'Labels': {'com.docker.compose.service': 'db'}},
         'State': {'Running': True, 'Health': {'Status': 'healthy'}},
         'NetworkSettings': {'Ports': {'5432/tcp': [{'HostIp': '127.0.0.1', 'HostPort': values['POSTGRES_PORT']}]}}},
        {'Config': {'Labels': {'com.docker.compose.service': 'api'},
                    'Cmd': ['sh', '-c', f'exec python -m uvicorn {entrypoint} --host 127.0.0.1 --port 18049 --workers 1']},
         'State': {'Running': True, 'Health': {'Status': 'healthy'}},
         'HostConfig': {'NetworkMode': 'host'}},
    ]
    setup.check_ports(values, containers)
    containers[1]['State']['Health']['Status'] = 'unhealthy'
    with pytest.raises(setup.SetupError, match='occupied without a matching healthy'):
        setup.check_ports(values, containers)
    with pytest.raises(setup.SetupError, match='occupied without a matching healthy'):
        setup.check_ports(values, [])
    containers[1]['State']['Health']['Status'] = 'healthy'
    containers[1]['Config']['Cmd'] = ['unrelated.service:app']
    with pytest.raises(setup.SetupError, match='occupied without a matching healthy'):
        setup.check_ports(values, containers)


def test_port_probe_allows_recently_closed_connections(source, monkeypatch):
    listener = Mock()
    listener.__enter__ = Mock(return_value=listener)
    listener.__exit__ = Mock(return_value=False)

    def bind(_address):
        if not listener.setsockopt.called:
            raise OSError('recently closed connection still reserves the port')

    listener.bind.side_effect = bind
    monkeypatch.setattr(setup.socket, 'socket', Mock(return_value=listener))
    setup.check_ports(configuration(source), [])
    listener.setsockopt.assert_called_with(setup.socket.SOL_SOCKET, setup.socket.SO_REUSEADDR, 1)


def test_guest_only_command_has_help_on_other_hosts_and_no_side_effects(source, monkeypatch):
    monkeypatch.setattr(setup.platform, 'system', lambda: 'Windows')
    with pytest.raises(setup.SetupError, match='inside the customer Kali'):
        setup.validate_host(source)
    result = subprocess.run([os.sys.executable, str(Path(setup.__file__)), '--help'],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0
    assert '--offline' not in result.stdout and '--no-browser' not in result.stdout


@pytest.mark.parametrize('version', ['2026.2', '"2026.2"', "'2026.2'", '2026.1', '2026.3', 'rolling', None])
def test_host_warns_for_non_srs_kali_release(monkeypatch, version):
    monkeypatch.setattr(setup.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(setup.platform, 'machine', lambda: 'x86_64')
    monkeypatch.setattr(setup.os, 'geteuid', lambda: 1000, raising=False)
    release = 'ID=kali\n' + (f'VERSION_ID={version}\n' if version is not None else '')
    monkeypatch.setattr(Path, 'read_text', lambda path: release)
    run = Mock()
    monkeypatch.setattr(setup.subprocess, 'run', run)
    messages = []
    setup.validate_host(log=messages.append)
    expected_warning = version not in {'2026.2', '"2026.2"', "'2026.2'"}
    assert len(messages) == int(expected_warning)
    if expected_warning:
        assert messages[0].startswith('WARNING: Kali Linux')
        assert '2026.2' in messages[0]
    run.assert_not_called()


@pytest.mark.parametrize('host_warning', [None, 'WARNING: Kali Linux version rolling differs from SRS 3.2.5.7 (2026.2)'])
def test_installer_prepares_its_checkout_from_an_unrelated_working_directory(source, tmp_path, monkeypatch, host_warning):
    caller = tmp_path / 'unrelated'
    caller.mkdir()
    monkeypatch.chdir(caller)
    monkeypatch.setattr(setup, '__file__', str(source / 'scripts/setup_promptstrike.py'))
    monkeypatch.setattr(setup.sys, 'argv', ['setup_promptstrike.py'])
    validate = Mock(side_effect=lambda root, log: log(host_warning) if host_warning else None)
    prepare = Mock(return_value={'installation_prepared': True, 'services_started': False})
    monkeypatch.setattr(setup, 'validate_host', validate)
    monkeypatch.setattr(setup, 'setup', prepare)
    monkeypatch.setattr(setup, 'installation_lock', lambda path: nullcontext())
    assert setup.main() == 0
    validate.assert_called_once()
    assert validate.call_args.args == (source,)
    assert prepare.call_args.args[0].root == source
    assert list((source / 'VM/evidence').glob('*.json'))
    logs = list((source / 'VM/evidence').glob('*.log'))
    assert len(logs) == 1
    if host_warning:
        assert logs[0].read_text().count(host_warning) == 1
    assert not (caller / 'VM').exists()


@pytest.mark.parametrize('name', ['Dockerfile', 'schema.sql'])
def test_checkout_validation_names_missing_file(source, monkeypatch, name):
    monkeypatch.setattr(setup.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(setup.platform, 'machine', lambda: 'x86_64')
    monkeypatch.setattr(setup.os, 'geteuid', lambda: 1000, raising=False)
    read_text = Path.read_text
    monkeypatch.setattr(Path, 'read_text', lambda path, *args, **kwargs:
                        'ID=kali\nVERSION_ID="2026.2"\n' if path.as_posix() == '/etc/os-release'
                        else read_text(path, *args, **kwargs))
    (source / name).unlink()
    with pytest.raises(setup.SetupError, match=f'missing {name}'):
        setup.validate_host(source)


@pytest.mark.parametrize('environment', ['app', 'garak', 'pyrit'])
@pytest.mark.parametrize('reported_version', ['3.11.14', '3.14.8', None])
def test_preparation_warns_for_wrong_or_missing_python_version(
    source, services, monkeypatch, environment, reported_version
):
    commands = FakeCommands(source)
    original = commands.dc

    def dc(arguments, label, **options):
        result = original(arguments, label, **options)
        selected = 'pyrit' if '/opt/pyrit/bin/python' in arguments else 'garak' if '/opt/garak/bin/python' in arguments else 'app'
        if arguments[0] == 'run' and selected == environment:
            payload = json.loads(result.stdout)
            if reported_version is None:
                payload.pop('python_version')
            else:
                payload['python_version'] = reported_version
            result.stdout = json.dumps(payload)
        return result

    monkeypatch.setattr(commands, 'dc', dc)
    result = setup.setup(commands)
    assert result['installation_prepared'] is True
    key = {'app': 'python_version', 'garak': 'garak_python_version', 'pyrit': 'pyrit_python_version'}[environment]
    assert result[key] == reported_version
    warnings = [message for message in commands.messages if message.startswith('WARNING:')]
    assert len(warnings) == 1
    assert {'app': 'Application Python', 'garak': 'Garak Python', 'pyrit': 'PyRIT Python'}[environment] in warnings[0]
    assert '3.14.7' in warnings[0]
    assert not any(call[0] in {'up', 'start'} for call in commands.calls)


@pytest.mark.parametrize('architecture,release', [('arm64', 'ID=kali\n'), ('x86_64', 'ID=debian\n')])
def test_unsupported_host_still_stops_setup(monkeypatch, architecture, release):
    monkeypatch.setattr(setup.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(setup.platform, 'machine', lambda: architecture)
    monkeypatch.setattr(setup.os, 'geteuid', lambda: 1000, raising=False)
    monkeypatch.setattr(Path, 'read_text', lambda path: release)
    with pytest.raises(setup.SetupError):
        setup.validate_host()


def test_unusable_docker_still_stops_setup(source, monkeypatch):
    monkeypatch.setattr(setup.subprocess, 'run', Mock(return_value=subprocess.CompletedProcess([], 1, '', 'failed')))
    with pytest.raises(setup.SetupError):
        setup.check_docker_client(setup.Commands(source, lambda message: None))
