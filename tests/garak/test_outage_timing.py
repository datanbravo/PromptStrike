"""Exercise early process detection and confirmed database outages without larger scans."""
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

from scripts import garak_save_recovery as cli
from scripts.garak_recovery_common import RecoveryError, SCAN_PROCESS_WATCHER, VmRuntime
from .test_save_recovery_script import owned_vm, runtime, PID, SID, ATTACK, evidence


def process_fixture(tmp_path, *, command=None, configuration=None):
    scope = {'__name__': 'process_watcher_test'}
    exec(SCAN_PROCESS_WATCHER, scope)
    folder = tmp_path / SID.hex
    folder.mkdir()
    (folder / 'status.json').write_text(json.dumps({'scan_id': SID.hex, 'project_id': PID, 'status': 'running'}))
    proc = tmp_path / 'proc'
    process = proc / '123'
    process.mkdir(parents=True)
    (process / 'cmdline').write_bytes(command or b'/usr/local/bin/python\0-m\0garak\0')
    (process / 'environ').write_bytes(b'PRIVATE_TOKEN=never-output\0XDG_CONFIG_HOME=' +
                                    str(configuration or folder / 'config').encode() + b'\0')
    return scope['find_process'], folder, proc


@pytest.mark.parametrize('executable', [b'/usr/local/bin/python', b'/opt/garak/bin/python'])
def test_actual_subprocess_is_seen_before_any_attempt_report(tmp_path, executable):
    find, folder, proc = process_fixture(tmp_path, command=executable + b'\0-m\0garak\0')
    result = find(folder, PID, SID, proc)
    assert result['observed'] and result['process_id'] == 123
    assert result['scan_id'] == str(SID) and result['project_id'] == PID and result['observed_at']
    assert not (folder / 'scan.report.jsonl').exists()
    assert 'never-output' not in json.dumps(result)


@pytest.mark.parametrize('matching', [True, False])
@pytest.mark.parametrize('module', [b'garak', b'promptstrike.garak.garak_runtime\0scan'])
def test_yaml_config_process_must_belong_to_the_same_scan(tmp_path, matching, module):
    folder = tmp_path / SID.hex
    config = (folder if matching else tmp_path / uuid4().hex) / 'scan.config.yaml'
    command = b'/opt/garak/bin/python\0-m\0' + module + b'\0--config\0' + str(config).encode() + b'\0'
    find, actual_folder, proc = process_fixture(tmp_path, command=command)
    result = find(actual_folder, PID, SID, proc)
    assert bool(result and result.get('observed')) == matching


@pytest.mark.parametrize('command,configuration', [(None, Path('/results') / uuid4().hex / 'config'),
                                                   (b'python\0-c\0garak\0', None),
                                                   (b'python\0-m\0other_tool\0', None)])
def test_process_detection_rejects_other_scans_and_other_commands(tmp_path, command, configuration):
    find, folder, proc = process_fixture(tmp_path, command=command, configuration=configuration)
    assert find(folder, PID, SID, proc) is None


def test_missing_partial_status_and_finished_scan_do_not_claim_live_execution(tmp_path):
    find, folder, proc = process_fixture(tmp_path)
    status = folder / 'status.json'
    original = status.read_text()
    status.unlink()
    assert find(folder, PID, SID, proc) is None
    status.write_text('{')
    assert find(folder, PID, SID, proc) is None
    value = json.loads(original)
    value['status'] = 'finished'
    status.write_text(json.dumps(value))
    assert find(folder, PID, SID, proc)['observed'] is False


def test_scan_artifacts_must_match_project_and_scan(tmp_path):
    find, folder, proc = process_fixture(tmp_path)
    with pytest.raises(RuntimeError, match='identity'):
        find(folder, '999', SID, proc)


def test_launch_to_stop_does_not_wait_for_delayed_report_progress(runtime, monkeypatch):
    original = runtime.request
    def no_progress(method, path, *args, **kwargs):
        result = original(method, path, *args, **kwargs)
        if path == cli.scan_path(PID, SID):
            result['progress'] = {'attempts': 0}
        return result
    monkeypatch.setattr(runtime, 'request', no_progress)
    report = evidence(runtime)
    assert cli.test_save_failure(runtime, PID, ATTACK, cli.PROBES[0], report)['publication']['state'] == 'saved'
    names = [event['event'] for event in report.data['events']]
    assert names.index('outage_ownership_validated') < names.index('scan_submitted')
    assert names.index('scan_process_observation') < names.index('database_stop_requested')
    assert names.index('database_stopped') < names.index('failed_save_observed') < names.index('database_restored')


def test_missed_window_after_real_stop_stays_skip_and_restores_database(runtime):
    runtime.outage_missed = True
    report = evidence(runtime)
    with pytest.raises(cli.CaseSkipped, match='publication was saved'):
        cli.test_save_failure(runtime, PID, ATTACK, cli.PROBES[0], report)
    assert runtime.events.count('restore') == 1
    event = next(event for event in report.data['events'] if event['event'] == 'outage_window_missed')
    assert event['state']['publication']['state'] == 'saved'


def test_stop_uses_prevalidated_immutable_id_without_rediscovery(owned_vm, monkeypatch):
    actual, services = owned_vm
    for index, service in enumerate(services):
        service['Id'] = str(index + 1) * 64
    containers = actual.prepare_outage()
    monkeypatch.setattr(actual, 'owned_services', lambda **kwargs: pytest.fail('No late ownership discovery'))
    monkeypatch.setattr(actual.commands, 'dc', lambda *args, **kwargs: pytest.fail('No Compose in stop window'))
    calls = []
    def command(arguments, *args, **kwargs):
        calls.append(arguments)
        return SimpleNamespace(stdout='', returncode=0)
    monkeypatch.setattr(actual.commands, 'run', command)
    monkeypatch.setattr(actual.commands, 'metadata', lambda *args: [
        {'Id': containers['db'], 'State': {'Running': False, 'Status': 'exited', 'FinishedAt': '2026-11-11T17:00:00Z'}}])
    result = actual.stop_database(containers)
    assert calls == [actual.commands.docker + ['stop', containers['db']]]
    assert result['finished_at'] == '2026-11-11T17:00:00Z' and result['verified_at']


def test_unconfirmed_database_stop_is_failure_and_always_restored(runtime, monkeypatch):
    def unconfirmed(containers):
        runtime.stopped = True
        raise RecoveryError('Database outage was not confirmed')
    monkeypatch.setattr(runtime, 'stop_database', unconfirmed)
    with pytest.raises(RecoveryError, match='not confirmed'):
        cli.test_save_failure(runtime, PID, ATTACK, cli.PROBES[0], evidence(runtime))
    assert not runtime.stopped and runtime.events.count('restore') == 1


@pytest.mark.parametrize('state', [{'Running': True, 'Status': 'running'}, {'Running': False, 'Status': 'dead'}])
def test_docker_stop_must_be_confirmed_exited(owned_vm, monkeypatch, state):
    actual, _ = owned_vm
    monkeypatch.setattr(actual.commands, 'run', lambda *args, **kwargs: None)
    monkeypatch.setattr(actual.commands, 'metadata', lambda *args: [{'Id': 'b' * 64, 'State': state}])
    with pytest.raises(RecoveryError, match='not confirmed'):
        actual.stop_database({'api': 'a' * 64, 'db': 'b' * 64})


def test_mismatched_process_witness_is_rejected_before_database_stop(owned_vm, monkeypatch):
    actual, _ = owned_vm
    witness = {'observed': True, 'project_id': '999', 'scan_id': str(SID), 'process_id': 3}
    monkeypatch.setattr(actual.commands, 'run', lambda *args, **kwargs: SimpleNamespace(stdout=json.dumps(witness)))
    with pytest.raises(RecoveryError, match='belonging to this scan'):
        actual.wait_for_scan_process({'api': 'a' * 64, 'db': 'b' * 64}, PID, SID, 2)


@pytest.mark.skipif(sys.platform != 'linux', reason='Actual /proc process observation requires Linux')
def test_real_linux_subprocess_is_identified_without_report_progress(tmp_path):
    find, folder, _ = process_fixture(tmp_path)
    # A bounded stand-in avoids model inference while exercising the real kernel /proc files.
    (tmp_path / 'garak.py').write_text('import time\nprint("ready", flush=True)\ntime.sleep(20)\n')
    environment = dict(os.environ, PYTHONPATH=str(tmp_path), XDG_CONFIG_HOME=str(folder / 'config'))
    process = subprocess.Popen([sys.executable, '-m', 'garak'], env=environment,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert process.stdout.readline().strip() == 'ready'
        witness = find(folder, PID, SID)
        assert witness['observed'] and witness['process_id'] == process.pid
    finally:
        process.terminate()
        process.communicate(timeout=5)
