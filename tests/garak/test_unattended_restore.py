"""Unattended paired restore contracts, failure handling and safe resource ownership."""
from copy import deepcopy
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

from scripts import garak_recovery as cli
from scripts.garak_recovery_common import ApiError, Evidence, RecoveryError, VmRuntime
from .test_save_recovery_script import owned_vm


def report(tmp_path):
    (tmp_path / 'VM').mkdir(exist_ok=True)
    return Evidence(None, 'test', root=tmp_path)


def runner(tmp_path):
    source = SimpleNamespace(root=tmp_path, values={'VM_INSTALLATION_ID': 'abc123',
                              'COMPOSE_PROJECT_NAME': 'source', 'APP_PORT': '18049', 'POSTGRES_PORT': '15439'},
                             redact=lambda value: value, commands=SimpleNamespace(docker=[]))
    return cli.RecoveryRun(source, report(tmp_path))


def baseline():
    sid, aid = str(uuid4()), str(uuid4())
    row = {'assessment_id': aid, 'project_id': 7, 'attack_id': str(uuid4()), 'llm_id': str(uuid4()),
           'utilized_prompt': 'actual prompt\n', 'assessment_output': 'actual response\n',
           'attack_success': True, 'severity': 'high', 'execution_status': 'completed',
           'tool_result': {'tool': 'garak', 'scan_id': sid}}
    artifact = {'uid': 100, 'gid': 101, 'mode': 0o700, 'sha256': 'original'}
    return {'rows': [row], 'projects': ['7'], 'database_version': '180006',
            'artifacts': {'.': artifact, '.volume-initialized': dict(artifact, mode=0o600),
                          f'{sid.replace("-", "")}/scan.report.jsonl': artifact},
            'scans': [{'project_id': '7', 'scan_id': sid, 'terminal': True}]}


def publication(ids):
    return {'state': 'saved', 'partial': False, 'eligible_count': len(ids), 'saved_count': len(ids),
            'skipped_count': 0, 'assessment_ids': ids, 'retryable': False, 'error': None}


def attach_verification(run, value, *, mutate=None):
    run.restored_results, run.network, run.api_env = 'restored', 'isolated', 'private.env'
    current = deepcopy(value)
    calls = []
    def request(method, path, *args, **kwargs):
        calls.append((method, path, kwargs))
        if '/publication' in path:
            if method == 'POST' and mutate:
                mutate(current)
            return {'publication': publication([row['assessment_id'] for row in current['rows']])}
        if path.endswith('/assessments'):
            return deepcopy(current['rows'])
        if path.endswith('/results'):
            return {'assessments': deepcopy(current['rows'])}
        return {'items': []}
    run.client = SimpleNamespace(request=request)
    run.capture = lambda *args: deepcopy(current)
    return current, calls


def test_restore_verifies_original_rows_verdicts_artifacts_and_two_retries(tmp_path):
    run, original = runner(tmp_path), baseline()
    current, calls = attach_verification(run, original)
    assert run.verify(original) == 'PASS'
    assert current == original
    posts = [call for call in calls if call[0] == 'POST']
    assert len(posts) == 2 and all(path.endswith('/publication/retry') for _, path, _ in posts)
    assert all(kwargs['authenticated'] for _, _, kwargs in posts)
    assert run.evidence.data['verification']['new_inference'] is False


@pytest.mark.parametrize('field,value', [('utilized_prompt', 'changed'), ('assessment_output', 'lost'),
                                         ('attack_success', False), ('severity', None), ('assessment_id', str(uuid4()))])
def test_restore_rejects_changed_original_evidence_before_any_retry(tmp_path, field, value):
    run, original = runner(tmp_path), baseline()
    current, calls = attach_verification(run, original)
    current['rows'][0][field] = value
    with pytest.raises(RecoveryError, match='baseline'):
        run.verify(original)
    assert not any(call[0] == 'POST' for call in calls)


def test_restore_catches_duplicate_rows_after_retry(tmp_path):
    run, original = runner(tmp_path), baseline()
    attach_verification(run, original, mutate=lambda current: current['rows'].append(deepcopy(current['rows'][0])))
    with pytest.raises(RecoveryError):
        run.verify(original)


def test_zero_eligible_evidence_is_not_pass(tmp_path):
    run, original = runner(tmp_path), baseline()
    original['scans'] = []
    attach_verification(run, original)
    assert run.verify(original) == 'SKIP'


def test_interrupted_scan_must_reject_get_and_retry_without_inference(tmp_path):
    run, original = runner(tmp_path), baseline()
    original['scans'][0]['terminal'] = False
    _, calls = attach_verification(run, original)
    request = run.client.request
    def reject(method, path, *args, **kwargs):
        if '/publication' in path:
            calls.append((method, path, kwargs))
            raise ApiError(409, 'scan_not_terminal')
        return request(method, path, *args, **kwargs)
    run.client.request = reject
    assert run.verify(original) == 'SKIP'
    assert [call[0] for call in calls if '/publication' in call[1]] == ['GET', 'POST']
    assert run.evidence.data['verification']['cases'][0]['interrupted_rejected']


@pytest.mark.parametrize('failure', [RuntimeError('backup failed'), KeyboardInterrupt()])
@pytest.mark.parametrize('running', [True, False])
def test_backup_restores_previous_api_state_on_failure_or_interrupt(tmp_path, failure, running):
    run = runner(tmp_path)
    run.services = {'api': {'Id': 'original-api', 'State': {'Running': running}}}
    run.source_results = 'original-storage'
    actions = []
    run.source.owned_services = lambda **kwargs: None
    run.source.wait_healthy = lambda message: actions.append('healthy')
    run.source.request = lambda *args: []
    run.docker = lambda args: actions.append(args)
    def fail(*args):
        raise failure
    run.capture = fail
    with pytest.raises(type(failure)):
        run.backup()
    assert actions == ([['stop', 'original-api'], ['start', 'original-api'], 'healthy'] if running else [])


def test_failed_source_restoration_is_explicit(tmp_path):
    run = runner(tmp_path)
    run.services = {'api': {'Id': 'original', 'State': {'Running': True}}}
    run.source_results = 'original'
    run.source.owned_services = lambda **kwargs: None
    run.source.request = lambda *args: []
    run.capture = lambda *args: baseline()
    def fail(args):
        if args[0] == 'start':
            raise RecoveryError('cannot start')
    run.docker = fail
    run.stream = lambda *args: (_ for _ in ()).throw(RecoveryError('failed dump'))
    with pytest.raises(RecoveryError, match='Source API restoration failed'):
        run.backup()
    assert not (run.path / 'backup.json').exists()


def test_known_active_database_rows_block_backup_and_restore_api(tmp_path):
    run = runner(tmp_path)
    run.services = {'api': {'Id': 'original', 'State': {'Running': False}}}
    run.source_results = 'original'
    value = baseline()
    value['rows'][0]['execution_status'] = 'running'
    run.capture = lambda *args: value
    run.stream = lambda *args: pytest.fail('No archive should begin')
    with pytest.raises(RecoveryError, match='active'):
        run.backup()


def test_backup_manifest_rejects_incomplete_missing_and_corrupt_archives(tmp_path):
    with pytest.raises(FileNotFoundError):
        cli.check_backup(tmp_path)
    cli.private_json(tmp_path / 'backup.json', {'complete': False})
    with pytest.raises(RecoveryError, match='incomplete'):
        cli.check_backup(tmp_path)
    for name in ('database.dump', 'artifacts.tar', 'baseline.json'):
        (tmp_path / name).write_bytes(b'content')
    manifest = {'complete': True, 'checksums': {name: cli.digest(tmp_path / name) for name in
                                                ('database.dump', 'artifacts.tar', 'baseline.json')}}
    cli.private_json(tmp_path / 'backup.json', manifest)
    assert cli.check_backup(tmp_path) == manifest
    (tmp_path / 'artifacts.tar').write_bytes(b'truncated')
    with pytest.raises(RecoveryError, match='checksum'):
        cli.check_backup(tmp_path)


def test_streaming_archive_never_captures_payload_in_memory(tmp_path):
    run = runner(tmp_path)
    archive = tmp_path / 'archive'
    run.stream([sys.executable, '-c', "import sys; sys.stdout.buffer.write(b'x' * 3000000)"], archive)
    assert archive.stat().st_size == 3000000
    run.stream([sys.executable, '-c', 'import sys; assert len(sys.stdin.buffer.read()) == 3000000'], archive, restore=True)


def test_stream_failure_never_marks_backup_complete(tmp_path):
    run = runner(tmp_path)
    with pytest.raises(RecoveryError, match='failed'):
        run.stream([sys.executable, '-c', 'raise SystemExit(1)'], tmp_path / 'archive')
    assert not (run.path / 'backup.json').exists()


def resource(run, kind, role='api', *, foreign=False):
    labels = {cli.OWNER: 'foreign' if foreign else run.identity, cli.RUN: run.run_id, cli.ROLE: role}
    return {'Name': run.prefix + '-' + role,
            **({'Config': {'Labels': labels}} if kind == 'container' else {'Labels': labels})}


def test_cleanup_validates_every_owner_before_removing_any_resource(tmp_path):
    run = runner(tmp_path)
    calls = []
    def docker(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(stdout='owned foreign' if args[0] == 'ps' else '', returncode=0)
    run.docker = docker
    run.inspect = lambda kind, name: resource(run, kind, foreign=name == 'foreign')
    with pytest.raises(RecoveryError, match='foreign'):
        run.reclaim()
    assert not any('rm' in args for args in calls)


def test_cleanup_removes_only_labeled_exact_names(tmp_path):
    run = runner(tmp_path)
    calls = []
    def docker(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(stdout='owned' if args[:2] == ['ps', '-aq'] else '', returncode=0)
    run.docker = docker
    run.inspect = lambda kind, name: resource(run, kind)
    assert run.reclaim(current_only=True) == 1
    assert ['container', 'rm', '--force', run.prefix + '-api'] in calls
    assert all(f'label={cli.RUN}={run.run_id}' in args for args in calls if '--filter' in args)


def test_matching_label_with_foreign_name_is_rejected(tmp_path):
    run = runner(tmp_path)
    value = resource(run, 'container')
    value['Name'] = 'live-application'
    with pytest.raises(RecoveryError):
        run.owned('container', value)


@pytest.mark.parametrize('role', ['api', 'database', 'helper1', 'results', 'network'])
def test_recovery_namespace_overrides_source_image_labels(tmp_path, role):
    run = runner(tmp_path)
    labels = {'com.docker.compose.project': 'source', 'com.docker.compose.service': 'api'}
    arguments = run.labels(role)
    for index, argument in enumerate(arguments):
        if argument == '--label':
            key, value = arguments[index + 1].split('=', 1)
            labels[key] = value
    assert labels['com.docker.compose.project'] == run.prefix
    assert labels['com.docker.compose.service'] == role
    assert labels[cli.OWNER] == run.identity and labels[cli.RUN] == run.run_id


@pytest.mark.parametrize('project', [None, 'source', 'recovery'])
def test_cleanup_accepts_owned_legacy_and_isolated_recovery_namespaces(tmp_path, project):
    run = runner(tmp_path)
    value = resource(run, 'container')
    if project is not None:
        value['Config']['Labels']['com.docker.compose.project'] = run.prefix if project == 'recovery' else project
    assert run.owned('container', value) == run.prefix + '-api'


def test_recovery_ownership_never_accepts_a_foreign_compose_namespace(tmp_path):
    run = runner(tmp_path)
    value = resource(run, 'container')
    value['Config']['Labels']['com.docker.compose.project'] = 'unrelated-deployment'
    with pytest.raises(RecoveryError, match='foreign'):
        run.owned('container', value)


def test_occupied_port_is_clear_failure():
    with socket.socket() as occupied:
        occupied.bind(('127.0.0.1', 0))
        occupied.listen()
        with pytest.raises(RecoveryError, match='occupied'):
            with cli.available_port(occupied.getsockname()[1]):
                pytest.fail('Occupied port was accepted')


def test_private_runtime_credentials_never_enter_helper_arguments(tmp_path):
    run = runner(tmp_path)
    run.app_image = 'sha256:existing'
    env = run.environment('runtime.env', {'PASSWORD': 'private-password', 'TOKEN': 'private-token'})
    arguments = run.helper('new-volume', 'new-network', env, ['python', '-m', 'promptstrike.migrate'])
    assert 'private-password' not in str(arguments) and 'private-token' not in str(arguments)
    assert '--pull=never' in arguments and '--env-file' in arguments
    if os.name != 'nt':
        assert env.stat().st_mode & 0o777 == 0o600
    assert run.redact({'log': 'private-password private-token'}) == {'log': '[redacted] [redacted]'}


def test_artifact_comparison_preserves_ownership_marker_and_raw_hashes():
    original = baseline()['artifacts']
    current = deepcopy(original)
    current['new/scan.publication.json'] = {}
    cli.compare_artifacts(original, current, publication_writes=True)
    current['.volume-initialized']['mode'] = 0o644
    with pytest.raises(RecoveryError):
        cli.compare_artifacts(original, current, publication_writes=True)


def test_no_argument_main_from_another_directory_reports_missing_configuration(tmp_path):
    root = tmp_path / 'clone'
    scripts = root / 'scripts'
    scripts.mkdir(parents=True)
    (root / 'VM').mkdir()
    for name in ('garak_recovery.py', 'garak_save_recovery.py', 'garak_recovery_common.py', 'setup_promptstrike.py'):
        (scripts / name).write_bytes((cli.ROOT / 'scripts' / name).read_bytes())
    completed = subprocess.run([sys.executable, '-S', str(scripts / 'garak_recovery.py')],
                               cwd=tmp_path, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
    assert completed.returncode == 1 and 'FAIL:' in completed.stdout
    summaries = list((root / 'VM/evidence/recovery').glob('*/summary.json'))
    assert len(summaries) == 1 and json.loads(summaries[0].read_text())['status'] == 'FAIL'


def test_cli_has_no_modes_or_required_input():
    assert cli.main(['--help']) == 0
    assert cli.main(['restore']) == 2


@pytest.mark.parametrize('state,allowed', [({'Running': False}, True),
    ({'Running': True, 'Paused': True}, False), ({'Running': True, 'Restarting': True}, False),
    ({'Running': True, 'Health': {'Status': 'unhealthy'}}, False)])
def test_preflight_allows_stopped_api_but_not_paused_or_unhealthy(owned_vm, monkeypatch, state, allowed):
    runtime, services = owned_vm
    services[0]['State'] = state
    for service in services:
        service['Config']['Image'] = 'existing-local-image'
    monkeypatch.setattr(cli.shutil, 'which', lambda name: '/usr/bin/' + name)
    monkeypatch.setattr(runtime.commands, 'run', lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout='linux'))
    monkeypatch.setattr(runtime.commands, 'image', lambda name: {})
    monkeypatch.setattr(runtime, 'request', lambda *args: pytest.fail('Stopped API cannot be queried'))
    if allowed:
        runtime.preflight(allow_stopped_api=True)
    else:
        with pytest.raises(RecoveryError):
            runtime.preflight(allow_stopped_api=True)


def test_missing_image_blocks_backup_before_service_control(tmp_path):
    run = runner(tmp_path)
    run.source.preflight = lambda **kwargs: None
    run.source.owned_services = lambda: {'api': {'Image': 'missing'}, 'db': {'Image': 'existing'}}
    run.source.commands.image = lambda name: None
    run.docker = lambda *args: pytest.fail('No recovery resources or source operations allowed')
    with pytest.raises(RecoveryError, match='unavailable locally'):
        run.prepare()


def test_foreign_source_volume_blocks_backup(tmp_path):
    run = runner(tmp_path)
    run.services = {'api': {'Mounts': [{'Destination': '/results', 'Type': 'volume', 'Name': 'source'}]}}
    run.inspect = lambda *args: {'Labels': {cli.setup.INSTALL_LABEL: 'foreign'}}
    with pytest.raises(RecoveryError, match='ownership'):
        run.source_storage('api', '/results')


def test_failure_cleans_only_current_disposable_resources_and_retains_report(tmp_path):
    run = runner(tmp_path)
    actions = []
    run.prepare = lambda: None
    def fail():
        raise KeyboardInterrupt
    run.backup = fail
    run.reclaim = lambda **kwargs: actions.append(kwargs)
    with pytest.raises(KeyboardInterrupt):
        run.execute()
    assert actions == [{'current_only': True}]
    assert (run.path / 'summary.json').exists()
    assert run.evidence.data['phases'] == [{'name': 'backup', 'status': 'FAIL'}]


@pytest.mark.parametrize('status,exit_code', [('PASS', 0), ('SKIP', 2)])
def test_unattended_main_never_prompts_and_writes_final_report(tmp_path, monkeypatch, status, exit_code):
    source = SimpleNamespace(values={'VM_INSTALLATION_ID': 'unit'}, redact=lambda value: value)
    monkeypatch.setattr(cli, 'ROOT', tmp_path)
    (tmp_path / 'VM').mkdir()
    monkeypatch.setattr(cli, 'VmRuntime', lambda: source)
    from contextlib import nullcontext
    monkeypatch.setattr(cli.setup, 'installation_lock', lambda path: nullcontext())
    monkeypatch.setattr(cli.RecoveryRun, 'execute', lambda self: status)
    monkeypatch.setattr('builtins.input', lambda *args: pytest.fail('No interactive input'))
    assert cli.main([]) == exit_code
    result = json.loads(next((tmp_path / 'VM/evidence/recovery').glob('*/summary.json')).read_text())
    assert result['status'] == status
    assert bool(result['url']) == (status == 'PASS')
