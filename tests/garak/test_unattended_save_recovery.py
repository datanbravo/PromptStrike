"""Unattended selection and immutable pre-restart evidence with controlled services."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from scripts import garak_save_recovery as cli
from scripts.garak_recovery_common import ApiError, Evidence, RecoveryError, VmRuntime
from .test_save_recovery_script import owned_vm


class BatchRuntime:
    redact = VmRuntime.redact

    def __init__(self, root, projects=('2', '10', '9007199254740993', '1')):
        self.root = root
        (root / 'VM').mkdir(exist_ok=True)
        self.values = {'COMPOSE_PROJECT_NAME': 'test-only', 'POSTGRES_PASSWORD': 'secret-password',
                       'PROMPTSTRIKE_OPERATOR_TOKEN': 'secret-token', 'DATABASE_URL': 'secret-url'}
        self.projects = list(projects)
        self.targets = {pid: str(uuid4()) for pid in projects}
        self.attacks = {pid: [{'project_id': pid, 'attack_id': str(uuid4()),
                              'created_at': '2026-11-09T00:00:00Z',
                              'configuration': {'method': 'garak', 'target_llm_id': self.targets[pid]}}]
                        for pid in projects}
        self.scans, self.calls, self.actions = {}, [], []
        self.db_up, self.memory = True, True
        self.fast, self.no_models, self.restore_error = False, False, False
        self.on_restart = lambda: None
        self.preflight_error = None
        for pid in projects:
            self.make_scan(pid, '2026-11-09T00:01:00Z', saved=True)

    def make_scan(self, pid, finished, *, saved):
        sid = str(uuid4())
        rows = [{'project_id': pid, 'assessment_id': str(uuid4()), 'execution_status': 'completed',
                 'utilized_prompt': 'actual prompt', 'assessment_output': 'actual response',
                 'attack_success': True, 'severity': 'high',
                 'tool_result': {'tool': 'garak', 'scan_id': sid, 'scan_status': 'finished',
                                 'finished_at': finished}}]
        self.scans[sid] = {'pid': pid, 'status': 'finished' if saved else 'running', 'saved': saved,
                           'rows': rows, 'hashes': {name: 'original' for name in cli.REQUIRED_ARTIFACTS}}
        return sid

    def preflight(self):
        if self.preflight_error:
            raise RecoveryError(self.preflight_error)

    def owned_services(self, **options):
        if options.get('healthy') and not self.db_up:
            raise RecoveryError('Database is down')

    def native_models(self):
        return set() if self.no_models else {'tiny:latest'}

    def hashes(self, pid, sid):
        assert self.scans[str(sid)]['pid'] == pid
        return deepcopy(self.scans[str(sid)]['hashes'])

    def scan_inventory(self):
        return sorted(self.scans)

    def prepare_outage(self):
        self.owned_services(healthy=True)
        return {'api': 'a' * 64, 'db': 'b' * 64}

    def wait_for_scan_process(self, containers, pid, sid, timeout):
        return {'observed': not self.fast, 'process_id': 12, 'scan_id': str(sid), 'project_id': pid}

    def stop_database(self, containers=None):
        self.actions.append('stop-db')
        self.db_up = False
        return {'container_id': containers['db']}

    def restore_database(self):
        self.actions.append('restore-db')
        if self.restore_error:
            raise RecoveryError('Database restoration failed')
        self.db_up = True

    def restart_api(self):
        self.actions.append('restart-api')
        self.memory = False
        self.on_restart()

    def request(self, method, path, payload=None, **options):
        self.calls.append((method, path))
        if path == '/api/health':
            return {'database': 'connected' if self.db_up else 'disconnected'}
        if path == '/api/projects':
            return [{'project_id': pid} for pid in self.projects]
        parts = path.split('/')
        pid = parts[3]
        root = f'/api/projects/{pid}'
        if path == root:
            return {'project_id': pid, 'llms': [{'llm_id': self.targets[pid], 'provider': 'Local / Ollama',
                                                'model': 'tiny', 'connection_url': 'http://127.0.0.1:11434'}]}
        if path == root + '/attacks':
            return deepcopy(self.attacks[pid])
        if path.startswith(root + '/attacks/'):
            return next(deepcopy(item) for item in self.attacks[pid] if item['attack_id'] == parts[-1])
        if path == root + '/garak/probes':
            return {'probes': [{'id': probe} for probe in cli.PROBES],
                    'profiles': {'diagnostic': {'limits': {'prompt_cap': 3, 'ollama_num_threads': 1}}}}
        if path == root + '/assessments':
            return deepcopy([row for scan in self.scans.values() if scan['pid'] == pid and scan['saved']
                             for row in scan['rows']])
        if '?' in path:
            return {'items': [{'scan_id': sid, 'status': scan['status'],
                               'publication': self.publication(scan)}
                              for sid, scan in self.scans.items() if scan['pid'] == pid] if self.memory else []}
        if method == 'POST' and path == root + '/garak/scans':
            sid = self.make_scan(pid, '2026-11-10T00:01:00Z', saved=False)
            if self.fast:
                self.scans[sid].update(status='finished', saved=True)
            return {'scan_id': sid}
        sid = parts[6]
        scan = self.scans[sid]
        if len(parts) == 7:
            if not self.memory:
                raise ApiError(404, 'scan_not_found')
            if not self.db_up:
                scan['status'] = 'finished'
            return {'project_id': pid, 'scan_id': sid, 'status': scan['status'],
                    'publication': self.publication(scan), 'progress': {'attempts': 1}}
        if method == 'POST':
            assert path.endswith('/publication/retry') and options['authenticated']
            assert self.db_up
            scan['saved'] = True
        return {'project_id': pid, 'scan_id': sid, 'publication': self.publication(scan)}

    @staticmethod
    def publication(scan):
        saved = scan['saved']
        state = 'saved' if saved else 'not_ready' if scan['status'] == 'running' else 'failed'
        return {'state': state, 'partial': False, 'eligible_count': 1, 'saved_count': int(saved),
                'skipped_count': 0, 'assessment_ids': [scan['rows'][0]['assessment_id']] if saved else [],
                'retryable': state == 'failed', 'error': None}


@pytest.fixture
def batch(tmp_path):
    return BatchRuntime(tmp_path)


def report(batch):
    evidence = Evidence(batch, 'test')
    evidence.data['phases'] = []
    return evidence


def test_numeric_top_three_and_fewer_projects_do_not_use_lexical_order(batch):
    assert cli.recent_projects(batch) == ['9007199254740993', '10', '2']
    batch.projects = ['2', '10']
    assert cli.recent_projects(batch) == ['10', '2']


@pytest.mark.parametrize('endpoint', ['http://other-machine:11434', 'http://user:password@127.0.0.1:11434',
                                    'http://127.0.0.1:11434/not-the-native-root'])
def test_automatic_attack_discovery_does_not_select_other_endpoints(batch, monkeypatch, endpoint):
    original = batch.request
    def project(method, path, *args, **options):
        value = original(method, path, *args, **options)
        if path == '/api/projects/2':
            value['llms'][0]['connection_url'] = endpoint
        return value
    monkeypatch.setattr(batch, 'request', project)
    with pytest.raises(cli.CaseSkipped, match='native Ollama'):
        cli.discover_attack(batch, '2')
    assert not batch.actions and all(method == 'GET' for method, _ in batch.calls)


def test_no_input_runs_both_phases_once_and_does_not_backfill(batch, monkeypatch):
    batch.attacks['10'] = []
    monkeypatch.setattr(cli, 'VmRuntime', lambda: batch)
    monkeypatch.setattr(cli, 'ROOT', batch.root)
    assert cli.main([]) == 0
    summary = json.loads(next((batch.root / 'VM/evidence/recovery').glob('*/summary.json')).read_text())
    assert summary['selected_projects'] == ['9007199254740993', '10', '2']
    assert summary['phases'][0]['cases'][1]['status'] == 'SKIP'
    assert batch.actions.count('stop-db') == batch.actions.count('restore-db') == 2
    assert batch.actions.count('restart-api') == 1
    assert not any(method == 'POST' and path.startswith('/api/projects/1/') for method, path in batch.calls)
    for secret in (batch.values[key] for key in ('POSTGRES_PASSWORD', 'PROMPTSTRIKE_OPERATOR_TOKEN', 'DATABASE_URL')):
        assert secret not in json.dumps(summary)


@pytest.mark.parametrize('empty', [True, False])
def test_unexercised_save_phase_cannot_pass_even_if_restart_passes(batch, monkeypatch, empty):
    if empty:
        batch.projects = []
    else:
        batch.fast = True
    monkeypatch.setattr(cli, 'VmRuntime', lambda: batch)
    monkeypatch.setattr(cli, 'ROOT', batch.root)
    assert cli.main([]) == 2
    assert 'stop-db' not in batch.actions
    summary = json.loads(next((batch.root / 'VM/evidence/recovery').glob('*/summary.json')).read_text())
    assert summary['status'] == 'SKIP' and summary['phases'][0]['status'] == 'SKIP'
    assert batch.actions.count('restart-api') == (0 if empty else 1)


def test_missing_latest_artifact_skips_project_without_older_fallback(batch):
    pid = batch.projects[0]
    latest = batch.make_scan(pid, '2026-11-10T00:01:00Z', saved=True)
    batch.scans[latest]['hashes'] = {}
    phase = cli.restart_phase(batch, [pid], report(batch))
    assert phase['status'] == 'SKIP' and 'no older scan' in phase['cases'][0]['reason']
    assert 'restart-api' not in batch.actions


@pytest.mark.parametrize('fault', ['row', 'verdict', 'hash', 'missing'])
def test_post_restart_loss_is_compared_to_original_baseline_before_retry(batch, fault):
    pid = batch.projects[0]
    sid = next(sid for sid, scan in batch.scans.items() if scan['pid'] == pid)
    evidence = report(batch)
    def damaged():
        captured = json.loads((evidence.path / 'summary.json').read_text())
        assert captured['phases'][0]['baselines'][pid]['count'] == 1
        if fault == 'row':
            batch.scans[sid]['rows'][0]['assessment_output'] = 'changed reply'
        elif fault == 'verdict':
            batch.scans[sid]['rows'][0]['severity'] = 'low'
        elif fault == 'hash':
            batch.scans[sid]['hashes']['scan.report.jsonl'] = 'changed'
        else:
            batch.scans[sid]['saved'] = False
    batch.on_restart = damaged
    phase = cli.restart_phase(batch, [pid], evidence)
    assert phase['status'] == 'FAIL' and batch.actions.count('restart-api') == 1
    assert not any(method == 'POST' for method, _ in batch.calls)


def test_restart_preserves_baseline_across_both_retries_without_scan_submission(batch):
    projects = cli.recent_projects(batch)
    phase = cli.restart_phase(batch, projects, report(batch))
    assert phase['status'] == 'PASS' and len(phase['baselines']) == 3
    assert batch.actions == ['restart-api']
    writes = [path for method, path in batch.calls if method == 'POST']
    assert len(writes) == 6 and all(path.endswith('/publication/retry') for path in writes)


def test_new_scan_inventory_after_restart_fails_no_inference_verification(batch):
    batch.on_restart = lambda: batch.make_scan('1', '2026-11-10T00:01:00Z', saved=True)
    with pytest.raises(RecoveryError, match='inventory changed'):
        cli.restart_phase(batch, ['2'], report(batch))


def test_database_restore_failure_aborts_remaining_projects(batch, monkeypatch):
    batch.restore_error = True
    monkeypatch.setattr(cli, 'VmRuntime', lambda: batch)
    monkeypatch.setattr(cli, 'ROOT', batch.root)
    assert cli.main([]) == 1
    assert batch.actions == ['stop-db', 'restore-db']


def test_preflight_failure_still_creates_report_without_mutation(batch, monkeypatch):
    batch.preflight_error = 'Noninteractive Docker access required'
    monkeypatch.setattr(cli, 'VmRuntime', lambda: batch)
    monkeypatch.setattr(cli, 'ROOT', batch.root)
    assert cli.main([]) == 1 and not batch.actions
    summary = json.loads(next((batch.root / 'VM/evidence/recovery').glob('*/summary.json')).read_text())
    assert summary['status'] == 'FAIL'


def test_missing_configuration_still_creates_report(tmp_path, monkeypatch):
    (tmp_path / 'VM').mkdir()
    monkeypatch.setattr(cli, 'ROOT', tmp_path)
    monkeypatch.setattr(cli, 'VmRuntime', lambda: VmRuntime(tmp_path))
    assert cli.main([]) == 1
    summary = json.loads(next((tmp_path / 'VM/evidence/recovery').glob('*/summary.json')).read_text())
    assert summary['status'] == 'FAIL' and summary['phases'] == []


def test_no_argument_script_resolves_its_checkout_from_unrelated_directory(tmp_path):
    checkout = tmp_path / 'checkout'
    (checkout / 'scripts').mkdir(parents=True)
    (checkout / 'VM').mkdir()
    source = Path(cli.__file__).resolve().parent
    for name in ('garak_save_recovery.py', 'garak_recovery_common.py', 'setup_promptstrike.py'):
        shutil.copyfile(source / name, checkout / 'scripts' / name)
    unrelated = tmp_path / 'elsewhere'
    unrelated.mkdir()
    checked = subprocess.run([sys.executable, '-S', str(checkout / 'scripts/garak_save_recovery.py')],
                             cwd=unrelated, stdin=subprocess.DEVNULL, capture_output=True,
                             text=True, timeout=20)
    assert checked.returncode == 1
    assert not list(unrelated.iterdir())
    summary = json.loads(next((checkout / 'VM/evidence/recovery').glob('*/summary.json')).read_text())
    assert summary['status'] == 'FAIL' and summary['phases'] == []


def test_owned_api_restart_is_a_single_service_operation(owned_vm, monkeypatch):
    runtime, _ = owned_vm
    operations = []
    monkeypatch.setattr(runtime.commands, 'dc', lambda arguments, *_args, **_kwargs: operations.append(arguments))
    monkeypatch.setattr(runtime, 'request', lambda *_: {'database': 'connected'})
    runtime.restart_api()
    assert operations == [['restart', 'api']]


@pytest.mark.parametrize('allowed', [True, False])
def test_docker_permission_fallback_is_noninteractive_only(owned_vm, monkeypatch, allowed):
    runtime, containers = owned_vm
    for item in containers:
        item['Config']['Image'] = 'prepared:local'
    calls = []
    def checked(arguments, *_, **options):
        calls.append(arguments)
        success = arguments[0] == 'sudo' and allowed
        return SimpleNamespace(returncode=0 if success else 1, stdout='linux' if success else '')
    monkeypatch.setattr(cli.setup.shutil, 'which', lambda name: '/bin/' + name)
    monkeypatch.setattr(runtime.commands, 'run', checked)
    monkeypatch.setattr(runtime.commands, 'image', lambda _: {'Id': 'local'})
    monkeypatch.setattr(runtime, 'request', lambda *_: {'database': 'connected'})
    if allowed:
        runtime.preflight()
    else:
        with pytest.raises(RecoveryError, match='Noninteractive access'):
            runtime.preflight()
    assert len(calls) == 2 and calls[1][:2] == ['sudo', '-n']
    assert all('stop' not in arguments and 'up' not in arguments for arguments in calls)
