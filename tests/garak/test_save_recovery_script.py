"""Operator CLI recovery behavior with controlled API and VM service state."""
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
from threading import Thread
from uuid import UUID, uuid4

import pytest

from scripts import garak_save_recovery as cli
from scripts.garak_recovery_common import ApiError, Evidence, NoRedirects, RecoveryError, VmRuntime
from scripts import setup_promptstrike as setup
from urllib.request import ProxyHandler, build_opener


PID = '9007199254740993'
SID, ATTACK = uuid4(), uuid4()
IDS = [str(uuid4()), str(uuid4())]


def pub(state='failed', ids=()):
    return {'state': state, 'partial': False, 'eligible_count': 2, 'saved_count': len(ids),
            'skipped_count': 0, 'assessment_ids': list(ids), 'retryable': state == 'failed', 'error': None}


class FakeRuntime:
    redact = VmRuntime.redact

    def __init__(self, root):
        self.root = root
        (root / 'VM').mkdir()
        self.values = {'COMPOSE_PROJECT_NAME': 'test-vm', 'PROMPTSTRIKE_OPERATOR_TOKEN': 'operator-secret-value',
                       'POSTGRES_PASSWORD': 'database-secret-value', 'DATABASE_URL': 'private-database-url'}
        self.calls, self.events = [], []
        self.rows = [{'assessment_id': IDS[0], 'project_id': PID, 'execution_status': 'completed',
                      'attack_success': True, 'severity': 'high',
                      'tool_result': {'tool': 'garak', 'scan_id': str(SID)}}]
        self.publication = pub(ids=IDS[:1])
        self.submitted = self.stopped = self.saved = self.restarted = False
        self.fast = self.stop_error = self.restore_error = self.poll_error = self.change_hash = False
        self.lost_history = self.corrupt_verdict = self.other_work = self.outage_missed = False

    def owned_services(self, **kwargs):
        self.events.append(('ownership', kwargs))

    def preflight(self):
        pass

    def hashes(self, *args):
        return {'scan.report.jsonl': 'changed' if self.change_hash and self.saved else 'original'}

    def prepare_outage(self):
        self.owned_services(healthy=True)
        return {'api': 'a' * 64, 'db': 'b' * 64}

    def wait_for_scan_process(self, containers, pid, sid, timeout):
        return {'observed': not self.fast, 'process_id': 12, 'scan_id': str(sid), 'project_id': pid}

    def stop_database(self, containers=None):
        self.events.append('stop')
        self.stopped = True
        if self.stop_error:
            raise KeyboardInterrupt
        return {'container_id': containers['db'], 'finished_at': '2026-11-11T17:00:00Z'}

    def restore_database(self):
        self.events.append('restore')
        self.stopped = False
        self.restarted = True
        if self.restore_error:
            raise RecoveryError('Restore failed')

    def request(self, method, path, payload=None, **options):
        self.calls.append((method, path, payload, options))
        root = f'/api/projects/{PID}'
        scan = root + '/garak/scans/' + str(SID)
        if path == '/api/health':
            return {'database': 'connected'}
        if path == '/api/projects':
            return [{'project_id': PID}]
        if path == root:
            return {'project_id': PID}
        if path == root + '/attacks/' + str(ATTACK):
            return {'project_id': PID, 'attack_id': str(ATTACK), 'configuration': {'method': 'garak'}}
        if path == root + '/garak/probes':
            return {'probes': [{'id': name} for name in cli.PROBES],
                    'profiles': {'diagnostic': {'limits': {'prompt_cap': 3, 'ollama_num_threads': 1}}}}
        if path.startswith(root + '/garak/scans?'):
            return {'items': [{'status': 'running', 'publication': pub('not_ready')}] if self.other_work else []}
        if path == root + '/assessments':
            return deepcopy(self.rows)
        if path == root + '/garak/scans' and method == 'POST':
            self.submitted = True
            return {'scan_id': str(SID)}
        if path == scan:
            if self.lost_history:
                raise ApiError(404, 'not_found')
            if self.stopped and self.poll_error:
                raise RecoveryError('API unavailable')
            if self.submitted and not self.restarted:
                state = 'finished' if self.fast or self.stopped else 'running'
            else:
                state = 'finished'
            publication = pub('saved', IDS) if self.stopped and self.outage_missed else self.publication
            return {'project_id': PID, 'scan_id': str(SID), 'status': state,
                    'publication': deepcopy(publication), 'progress': {'attempts': 1}}
        if path == scan + '/publication':
            return {'project_id': PID, 'scan_id': str(SID), 'publication': deepcopy(self.publication)}
        if path == scan + '/publication/retry':
            assert options['authenticated'] is True and method == 'POST' and payload == {}
            if len(self.rows) == 1:
                self.rows.append({'assessment_id': IDS[1], 'project_id': PID, 'execution_status': 'completed',
                                  'attack_success': None,
                                  'severity': None, 'tool_result': {'tool': 'garak', 'scan_id': str(SID)}})
            if self.corrupt_verdict:
                self.rows[0]['attack_success'] = False
            self.saved = True
            self.publication = pub('saved', IDS)
            return {'project_id': PID, 'scan_id': str(SID), 'publication': deepcopy(self.publication)}
        raise AssertionError((method, path))


@pytest.fixture
def runtime(tmp_path):
    return FakeRuntime(tmp_path)


def evidence(runtime):
    return Evidence(runtime, 'test', PID, SID)


@pytest.mark.parametrize('lost_history', [False, True])
def test_status_reads_memory_or_terminal_publication_without_service_actions(runtime, lost_history):
    runtime.lost_history = lost_history
    result, _ = cli.read_state(runtime, PID, SID)
    assert result['publication'] == runtime.publication
    assert result['execution_status'] == ('unavailable' if lost_history else 'finished')
    assert not runtime.events and all(call[0] == 'GET' for call in runtime.calls)


def test_repeat_retry_preserves_ids_verdicts_hashes_without_scan_launch(runtime):
    report = evidence(runtime)
    original = deepcopy(runtime.rows[0])
    first = cli.retry(runtime, PID, SID, report)
    assert cli.retry(runtime, PID, SID, report) == first
    assert first['publication']['assessment_ids'] == IDS and runtime.rows[0] == original
    assert not runtime.events
    assert all('/garak/scans' not in path or method == 'GET' or path.endswith('/publication/retry')
               for method, path, *_ in runtime.calls)


@pytest.mark.parametrize('fault', ['change_hash', 'corrupt_verdict'])
def test_retry_detects_changed_evidence_or_verdict(runtime, fault):
    setattr(runtime, fault, True)
    with pytest.raises(RecoveryError, match='changed'):
        cli.retry(runtime, PID, SID, evidence(runtime))


def test_failure_test_restores_database_and_retries_twice(runtime):
    result = cli.test_save_failure(runtime, PID, ATTACK, cli.PROBES[1], evidence(runtime))
    assert result['publication']['state'] == 'saved'
    assert runtime.events.count('stop') == runtime.events.count('restore') == 1
    submitted = [call for call in runtime.calls if call[0] == 'POST' and call[1].endswith('/garak/scans')]
    assert len(submitted) == 1
    assert submitted[0][2] == {'attack_id': str(ATTACK), 'profile': 'diagnostic', 'probes': [cli.PROBES[1]],
                               'generations': 1, 'max_tokens': 16, 'timeout_seconds': 120}
    assert sum(path.endswith('/publication/retry') for _, path, *_ in runtime.calls) == 2


@pytest.mark.parametrize('fault,exception', [('stop_error', KeyboardInterrupt), ('poll_error', RecoveryError),
                                         ('outage_missed', RecoveryError)])
def test_failure_after_stop_always_restores_database(runtime, fault, exception):
    setattr(runtime, fault, True)
    with pytest.raises(exception):
        cli.test_save_failure(runtime, PID, ATTACK, cli.PROBES[0], evidence(runtime))
    assert runtime.events.count('restore') == 1 and not runtime.stopped
    assert not any(path.endswith('/publication/retry') for _, path, *_ in runtime.calls)


def test_restore_failure_is_explicit_and_recorded(runtime):
    runtime.restore_error = True
    report = evidence(runtime)
    with pytest.raises(RecoveryError, match='Database restoration failed'):
        cli.test_save_failure(runtime, PID, ATTACK, cli.PROBES[0], report)
    assert report.data['events'][-1]['event'] == 'database_restore_failed'


def test_disk_failure_cannot_hide_database_restoration_failure(runtime, monkeypatch):
    runtime.restore_error = True
    report = evidence(runtime)
    original = report.event
    def broken(name, **values):
        if name == 'database_restore_failed':
            raise OSError('Disk full')
        return original(name, **values)
    monkeypatch.setattr(report, 'event', broken)
    with pytest.raises(RecoveryError, match='Database restoration failed'):
        cli.test_save_failure(runtime, PID, ATTACK, cli.PROBES[0], report)
    assert runtime.events.count('restore') == 1


def test_active_scan_cannot_be_retried(runtime):
    runtime.submitted = True
    with pytest.raises(RecoveryError, match='still active'):
        cli.retry(runtime, PID, SID, evidence(runtime))
    assert all(method == 'GET' for method, *_ in runtime.calls)


def test_interrupted_artifact_rejection_after_restart_propagates_without_writes(runtime, monkeypatch):
    runtime.lost_history = True
    original = runtime.request
    def terminal_check(method, path, *args, **kwargs):
        if path.endswith('/publication'):
            raise ApiError(409, 'scan_not_terminal')
        return original(method, path, *args, **kwargs)
    monkeypatch.setattr(runtime, 'request', terminal_check)
    with pytest.raises(ApiError) as failed:
        cli.retry(runtime, PID, SID, evidence(runtime))
    assert failed.value.status == 409 and not runtime.events


def test_empty_evidence_is_reported_as_no_evidence(runtime, monkeypatch):
    runtime.rows = []
    runtime.publication = dict(pub('no_evidence'), eligible_count=0)
    original = runtime.request
    def no_evidence(method, path, *args, **kwargs):
        if path.endswith('/publication/retry'):
            return {'project_id': PID, 'scan_id': str(SID), 'publication': runtime.publication}
        return original(method, path, *args, **kwargs)
    monkeypatch.setattr(runtime, 'request', no_evidence)
    monkeypatch.setattr(runtime, 'hashes', lambda *_: {})
    assert cli.retry(runtime, PID, SID, evidence(runtime))['publication']['state'] == 'no_evidence'


def test_sigterm_handler_is_restored_after_interrupted_test(runtime, monkeypatch):
    runtime.stop_error = True
    previous = cli.signal.getsignal(cli.signal.SIGTERM)
    monkeypatch.setattr(cli, 'VmRuntime', lambda: runtime)
    monkeypatch.setattr(cli, 'ROOT', runtime.root)
    monkeypatch.setattr(cli, 'save_failure_phase', lambda rt, projects, report:
                        cli.test_save_failure(rt, PID, ATTACK, cli.PROBES[0], report))
    assert cli.main([]) == 130
    assert runtime.events.count('restore') == 1
    assert cli.signal.getsignal(cli.signal.SIGTERM) == previous


@pytest.mark.parametrize('fault', [dict(saved_count=True), dict(saved_count=1), dict(assessment_ids=IDS + IDS)])
def test_invalid_publication_receipts_cannot_report_saved(fault):
    with pytest.raises(RecoveryError):
        cli.publication(dict(pub('saved', IDS), **fault))


@pytest.mark.parametrize('fault', ['fast', 'other_work'])
def test_missed_window_and_known_active_work_do_not_stop_database(runtime, fault):
    setattr(runtime, fault, True)
    with pytest.raises(RecoveryError):
        cli.test_save_failure(runtime, PID, ATTACK, cli.PROBES[0], evidence(runtime))
    assert 'stop' not in runtime.events and 'restore' not in runtime.events


def test_report_and_console_redact_secrets(runtime, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'VmRuntime', lambda: runtime)
    monkeypatch.setattr(cli, 'ROOT', runtime.root)
    def failed(*_):
        raise RecoveryError(' '.join(runtime.values.values()))
    monkeypatch.setattr(cli, 'save_failure_phase', failed)
    assert cli.main([]) == 1
    report = next((runtime.root / 'VM/evidence/recovery').glob('*/summary.json'))
    output = capsys.readouterr().out + report.read_text()
    for key in ('POSTGRES_PASSWORD', 'PROMPTSTRIKE_OPERATOR_TOKEN', 'DATABASE_URL'):
        assert runtime.values[key] not in output
    assert '[redacted]' in output


@pytest.mark.parametrize('arguments', [['status', '--project-id', PID, '--scan-id', str(SID)],
                                     ['test-save-failure', '--project-id', PID, '--attack-id', str(ATTACK)]])
def test_manual_arguments_rejected_before_configuration(arguments, monkeypatch):
    monkeypatch.setattr(cli, 'VmRuntime', lambda: pytest.fail('Configuration should not be read'))
    assert cli.main(arguments) == 2


def test_standard_library_cli_help_from_another_directory(tmp_path):
    script = Path(cli.__file__).resolve()
    result = subprocess.run([sys.executable, '-S', str(script), '--help'], cwd=tmp_path,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0 and 'Run without arguments' in result.stdout


def test_private_config_is_reused_without_modification(tmp_path):
    (tmp_path / 'VM').mkdir()
    values = setup.new_config(tmp_path)
    values.update(APP_IMAGE='review:local', APP_BUILD_ID='test-build')
    path = tmp_path / 'VM/.env.vm'
    setup.save_config(path, values)
    before = path.read_bytes()
    actual = VmRuntime(tmp_path)
    assert actual.values == values and path.read_bytes() == before


@pytest.fixture
def owned_vm(tmp_path, monkeypatch):
    (tmp_path / 'VM').mkdir()
    values = setup.new_config(tmp_path)
    values.update(APP_IMAGE='review:local', APP_BUILD_ID='test-build')
    setup.save_config(tmp_path / 'VM/.env.vm', values)
    runtime = VmRuntime(tmp_path)
    services = []
    for name in ('api', 'db'):
        services.append({'Config': {'Labels': {
            'com.docker.compose.service': name,
            'com.docker.compose.project': values['COMPOSE_PROJECT_NAME'],
            setup.INSTALL_LABEL: values['VM_INSTALLATION_ID'],
        }, 'Cmd': ['sh', '-c', 'exec python -m uvicorn promptstrike.garak.garak_app:app '
                  '--host 127.0.0.1 --port 18049 --workers 1'],
            'Env': [f'DATABASE_URL={values["DATABASE_URL"]}', 'GARAK_OUTPUT_DIR=/results',
                    f'PROMPTSTRIKE_OPERATOR_TOKEN={values["PROMPTSTRIKE_OPERATOR_TOKEN"]}']},
            'HostConfig': {'NetworkMode': 'host',
                           'PortBindings': {'5432/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '15439'}]}},
            'State': {'Running': True, 'Health': {'Status': 'healthy'}}})
    monkeypatch.setattr(setup, 'owned_containers', lambda _: services)
    return runtime, services


@pytest.mark.parametrize('fault', ['label', 'port', 'entrypoint', 'token'])
def test_wrong_installation_metadata_prevents_database_stop(owned_vm, monkeypatch, fault):
    runtime, services = owned_vm
    if fault == 'label':
        services[1]['Config']['Labels'][setup.INSTALL_LABEL] = 'another-installation'
    elif fault == 'port':
        services[1]['HostConfig']['PortBindings']['5432/tcp'][0]['HostPort'] = '9999'
    elif fault == 'token':
        services[0]['Config']['Env'][-1] = 'PROMPTSTRIKE_OPERATOR_TOKEN=other-token'
    else:
        services[0]['Config']['Cmd'] = ['uvicorn', 'other:app']
    monkeypatch.setattr(runtime.commands, 'dc', lambda *_args, **_kwargs: pytest.fail('Must not stop services'))
    with pytest.raises(RecoveryError):
        runtime.stop_database()


def test_stopped_owned_database_can_restart_using_persisted_port_bindings(owned_vm, monkeypatch):
    runtime, services = owned_vm
    services[1]['State'] = {'Running': False}
    services[1]['NetworkSettings'] = {'Ports': {}}
    def start(arguments, *_args, **_kwargs):
        assert arguments == ['up', '-d', '--no-deps', '--pull', 'never', 'db']
        services[1]['State'] = {'Running': True, 'Health': {'Status': 'healthy'}}
    monkeypatch.setattr(runtime.commands, 'dc', start)
    monkeypatch.setattr(runtime, 'request', lambda *_args: {'database': 'connected'})
    runtime.restore_database()


def test_http_token_gate_and_redirect_rejection(runtime):
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, self.headers.get('X-PromptStrike-Operator-Token')))
            self.send_response(302 if self.path == '/redirect' else 200)
            if self.path == '/redirect':
                self.send_header('Location', '/unexpected')
            self.end_headers()
            self.wfile.write(b'{}')

        def do_POST(self):
            self.do_GET()

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever)
    thread.start()
    actual = VmRuntime.__new__(VmRuntime)
    actual.values = runtime.values
    actual.opener = build_opener(ProxyHandler({}), NoRedirects())
    actual.base = f'http://127.0.0.1:{server.server_port}'
    try:
        actual.request('GET', '/status')
        actual.request('POST', '/retry', {}, authenticated=True)
        with pytest.raises(ApiError) as redirected:
            actual.request('GET', '/redirect')
        assert redirected.value.status == 302
        assert requests == [('/status', None), ('/retry', runtime.values['PROMPTSTRIKE_OPERATOR_TOKEN']),
                            ('/redirect', None)]
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
