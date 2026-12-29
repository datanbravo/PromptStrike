"""Opt-in real operator-script orchestration against disposable source stores."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from time import monotonic, sleep
from urllib.request import ProxyHandler, build_opener
from uuid import uuid4

import pytest

from scripts import garak_recovery as cli
from scripts import garak_save_recovery as save_cli
from scripts.garak_recovery_common import Evidence, RecoveryError, VmRuntime
from scripts import setup_promptstrike as setup


def test_operator_restoration_twice_preserves_original_and_reclaims_only_owned(tmp_path):
    image = os.environ.get('GARAK_RESTORE_TEST_IMAGE')
    if not image or shutil.which('docker') is None:
        pytest.skip('Set GARAK_RESTORE_TEST_IMAGE to an existing app image; local Docker required')
    identity = uuid4().hex[:16]
    label = 'org.promptstrike.operator-restore-test'
    prefix = 'ps-operator-source-' + identity
    resources = []
    root = tmp_path / 'source'
    (root / 'VM').mkdir(parents=True)
    shutil.copyfile(cli.ROOT / 'VM/prepare_volumes.py', root / 'VM/prepare_volumes.py')
    commands = setup.Commands(root, lambda value: None)
    commands.docker = ['docker']
    commands.values = {'COMPOSE_PROJECT_NAME': prefix, 'VM_INSTALLATION_ID': identity}
    def docker(*args, check=True):
        return commands.run(['docker', *map(str, args)], 'Disposable operator rehearsal',
                            capture=True, check=check, timeout=120)
    def create(kind, name, *extra):
        docker(kind, 'create', '--label', f'{label}={identity}', *extra, name)
        resources.append((kind, name))
        return name
    def inspect(kind, name):
        return json.loads(docker(kind, 'inspect', name).stdout)[0]
    def reserve():
        with socket.socket() as value:
            value.bind(('127.0.0.1', 0))
            return value.getsockname()[1]
    run = None
    try:
        build = tmp_path / 'image'
        build.mkdir()
        (build / 'Dockerfile').write_text(
            f'FROM {image}\nLABEL com.docker.compose.project="{prefix}" '
            f'com.docker.compose.service="api" {label}="{identity}"\n')
        image = prefix + ':compose-labeled'
        docker('build', '--pull=false', '--tag', image, build)
        resources.append(('image', image))
        network = create('network', prefix)
        source_labels = ['--label', f'{setup.INSTALL_LABEL}={identity}',
                         '--label', f'com.docker.compose.project={prefix}']
        volume = create('volume', prefix + '-results', *source_labels)
        data = create('volume', prefix + '-data', *source_labels)
        env_file = root / 'VM/.env.vm'
        env_file.write_text('POSTGRES_USER=postgres\nPOSTGRES_PASSWORD=restore-test-only\nPOSTGRES_DB=postgres\n'
                            'DATABASE_URL=postgresql://postgres:restore-test-only@database:5432/postgres\n'
                            'GARAK_OUTPUT_DIR=/results\nPROMPTSTRIKE_OPERATOR_TOKEN=source-test-only\n')
        database = prefix + '-db'
        service_labels = ['--label', f'com.docker.compose.project.working_dir={root / "VM"}']
        docker('run', '-d', '--pull=never', '--name', database, '--label', f'{label}={identity}',
               *source_labels, *service_labels, '--label', 'com.docker.compose.service=db',
               '--network', network, '--network-alias', 'database', '--env-file', env_file,
               '--mount', f'type=volume,source={data},target=/var/lib/postgresql', 'postgres:18.6-alpine')
        resources.append(('container', database))
        deadline = monotonic() + 45
        while docker('exec', database, 'pg_isready', '-h', '127.0.0.1', '-U', 'postgres', check=False).returncode:
            assert monotonic() < deadline
            sleep(0.5)
        def app(*command, user=None, mounts=()):
            args = ['run', '--rm', '--pull=never', '--network', network, '--env-file', str(env_file),
                    '--label', f'{label}={identity}', '--mount', f'type=volume,source={volume},target=/results']
            for mount in mounts:
                args += ['--mount', mount]
            if user:
                args += ['--user', user]
            return docker(*args, image, *command).stdout
        app('python', '/bootstrap/prepare_volumes.py', user='root',
            mounts=[f'type=bind,source={root / "VM/prepare_volumes.py"},target=/bootstrap/prepare_volumes.py,readonly'])
        seeded = json.loads(app('python', '/checks/restore_scenario.py', 'seed', mounts=[
            f'type=bind,source={cli.ROOT / "tests/garak"},target=/checks,readonly',
            f'type=bind,source={cli.ROOT / "schema.sql"},target=/schema.sql,readonly']))
        assert seeded['rows_before_backup'] == 102
        port = reserve()
        api = prefix + '-api'
        docker('run', '-d', '--pull=never', '--name', api, '--label', f'{label}={identity}',
               *source_labels, *service_labels, '--label', 'com.docker.compose.service=api',
               '--network', network, '--publish', f'127.0.0.1:{port}:8000', '--env-file', env_file,
               '--mount', f'type=volume,source={volume},target=/results', image,
               'python', '-m', 'uvicorn', 'promptstrike.garak.garak_app:app',
               '--host', '0.0.0.0', '--port', '8000', '--workers', '1')
        resources.append(('container', api))
        source = object.__new__(VmRuntime)
        source.root, source.commands = root, commands
        source.opener = build_opener(ProxyHandler({}))
        source.base = f'http://127.0.0.1:{port}'
        source.values = {'COMPOSE_PROJECT_NAME': prefix, 'VM_INSTALLATION_ID': identity,
                         'APP_PORT': str(port), 'POSTGRES_PORT': '15439',
                         'POSTGRES_PASSWORD': 'restore-test-only', 'POSTGRES_USER': 'postgres', 'POSTGRES_DB': 'postgres',
                         'DATABASE_URL': 'postgresql://postgres:restore-test-only@database:5432/postgres',
                         'PROMPTSTRIKE_OPERATOR_TOKEN': 'source-test-only'}
        def services(**options):
            values = {item['Config']['Labels']['com.docker.compose.service']: item
                      for item in setup.owned_containers(commands)}
            assert set(values) == {'api', 'db'}
            assert all(value['Config']['Labels'][label] == identity for value in values.values())
            return values
        source.owned_services = services
        def healthy(message):
            deadline = monotonic() + 45
            while monotonic() < deadline:
                try:
                    if source.request('GET', '/api/health')['database'] == 'connected':
                        return
                except RecoveryError:
                    pass
                sleep(0.5)
            (root / 'api-startup.log').write_text(docker('logs', api, check=False).stderr, encoding='utf-8')
            pytest.fail(message + '; see private api-startup.log')
        source.wait_healthy = healthy
        def preflight(**options):
            services()
            healthy('Source API did not start')
        source.preflight = preflight
        def compose(arguments, message, **options):
            if arguments[:3] == ['exec', '-T', 'api']:
                return docker('exec', api, *arguments[3:])
            if arguments == ['restart', 'api']:
                return docker('restart', api)
            pytest.fail('Unexpected Compose operation in isolated source: ' + str(arguments))
        commands.dc = compose
        healthy('Source API did not start')
        def restart_check():
            source.preflight()
            receipt = Evidence(source, 'script1-restart-around-restoration')
            receipt.data['phases'] = []
            phase = save_cli.restart_phase(source, [str(seeded['project_id'])], receipt)
            assert phase['status'] == 'PASS', phase
            assert all(case['baseline_preserved'] for case in phase['cases'])
        restart_check()
        class LocalRun(cli.RecoveryRun):
            def capture(self, volume, selected_network, env):
                return super().capture(volume, network if selected_network == 'host' else selected_network, env)
        first_resources = None
        reports = []
        for index in range(2):
            evidence = Evidence(source, 'real-operator-rehearsal')
            run = LocalRun(source, evidence)
            assert run.execute() == 'PASS'
            restart_check()
            metadata = json.loads((run.path / 'backup.json').read_text())
            assert metadata['complete'] and metadata['database_version'] == '180006'
            assert evidence.data['verification']['preserved_assessments'] == 102
            assert evidence.data['verification']['retried_scans'] == 2
            assert any(case.get('interrupted_rejected') for case in evidence.data['verification']['cases'])
            restored = run.capture(run.restored_results, run.network, run.api_env)
            assert len(restored['rows']) == 103
            assert any(row['attack_success'] is True and row['severity'] == 'high' for row in restored['rows'])
            original = json.loads(app('python', '/checks/restore_scenario.py', 'original', mounts=[
                f'type=bind,source={cli.ROOT / "tests/garak"},target=/checks,readonly']))
            assert original['original_unchanged']
            assert inspect('container', api)['State']['Running']
            if first_resources:
                for kind, name in first_resources:
                    assert docker(kind, 'inspect', name, check=False).returncode != 0
            first_resources = [(item['kind'], item['name']) for item in run.resources if 'helper' not in item['name']]
            reports.append(str(run.path))
            evidence.data['status'] = 'PASS'
            evidence.event('completed')
            if index == 0:
                legacy_run = uuid4().hex
                legacy_name = f'ps-garak-recovery-{identity}-{legacy_run}-helper1'
                docker('create', '--name', legacy_name, '--label', f'{label}={identity}',
                       '--label', f'{cli.OWNER}={identity}', '--label', f'{cli.RUN}={legacy_run}',
                       '--label', f'{cli.ROLE}=helper1', image, 'python', '-c', 'pass')
                resources.append(('container', legacy_name))
                # The old image label is deliberately inherited, as on the customer VM.
                assert inspect('container', legacy_name)['Config']['Labels']['com.docker.compose.project'] == prefix
                source.preflight()
            else:
                assert docker('container', 'inspect', legacy_name, check=False).returncode != 0
        assert (Path(reports[0]) / 'database.dump').is_file()
        assert env_file.read_text().endswith('PROMPTSTRIKE_OPERATOR_TOKEN=source-test-only\n')
        print(json.dumps({'reports': reports, 'original_rows': 102, 'restored_rows': 103,
                          'runs': 2, 'verdicts_preserved': True, 'owned_reclaim_verified': True,
                          'compose_image_labels_exercised': True,
                          'script1_restart_before_and_after_restore': True,
                          'legacy_recovery_reclaimed': True}))
    finally:
        if run:
            run.reclaim(current_only=True)
        for kind, name in reversed(resources):
            found = docker(kind, 'inspect', name, check=False)
            if found.returncode:
                continue
            value = json.loads(found.stdout)[0]
            labels = value['Config'].get('Labels') if kind in {'container', 'image'} else value.get('Labels')
            assert labels[label] == identity
            docker(kind, 'rm', *(['--force'] if kind == 'container' else []), name)
