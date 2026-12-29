"""Profile precedence, recorded defaults and deadline behavior without inference."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from unittest.mock import Mock

import pytest
import yaml

from promptstrike.garak.garak_connections import ConnectionInfo
from promptstrike.garak import garak_profiles
from promptstrike.garak.garak_service import AuthorizedTarget, GarakError, GarakService, ScanRequest
from .runtime_fixture import CATALOG, RUNTIME


@pytest.fixture
def service(tmp_path, monkeypatch):
    value = GarakService(tmp_path)
    monkeypatch.setattr(value, 'runtime_defaults', lambda: deepcopy(RUNTIME))
    monkeypatch.setattr(value, 'probe_catalog', lambda: CATALOG)
    return value


def target():
    return AuthorizedTarget('12', 'target', 'tiny:latest', 'http://127.0.0.1:11434')


def test_standard_uses_native_defaults_and_no_total_deadline(service):
    settings = service.configuration(ScanRequest('12', 'target'), target())
    assert {key: settings[key] for key in garak_profiles.FIELDS} == {
        'generations': 5, 'max_tokens': 150, 'temperature': None, 'timeout_seconds': None}
    assert settings['extended_detectors'] is True and settings['prompt_cap'] == 256
    assert settings['inference']['generator'] == 'ollama.OllamaGeneratorChat'
    assert settings['inference']['endpoint'].endswith('/api/chat')
    assert settings['inference']['num_thread'] == 1
    assert settings['inference']['setting_sources']['num_thread'] == 'shared_default'
    assert settings['inference']['setting_sources']['max_tokens'] == 'garak_default'


def test_explicit_values_then_saved_attack_then_profile_then_tool_defaults(service):
    request = ScanRequest('12', 'target', generations=1, max_tokens=32, temperature=0, timeout_seconds=1801)
    settings = service.configuration(request, target(), saved_attack_tokens=64)
    assert settings['max_tokens'] == 32
    assert settings['inference']['setting_sources']['max_tokens'] == 'request'
    assert settings['timeout_seconds'] == 1801
    inherited = service.configuration(ScanRequest('12', 'target'), target(), saved_attack_tokens=64)
    assert inherited['max_tokens'] == 64
    assert inherited['inference']['setting_sources']['max_tokens'] == 'saved_attack'
    diagnostic = service.configuration(ScanRequest('12', 'target', profile='diagnostic'), target())
    assert diagnostic['max_tokens'] == 16 and diagnostic['generations'] == 1
    assert diagnostic['inference']['setting_sources']['max_tokens'] == 'profile'


@pytest.mark.parametrize('values', [{'generations': 2}, {'max_tokens': 17}, {'timeout_seconds': 121}, {'temperature': 3}])
def test_diagnostic_limits_remain_bounded(service, values):
    with pytest.raises(GarakError, match='Diagnostic'):
        service.configuration(ScanRequest('12', 'target', profile='diagnostic', **values), target())


def test_profile_values_are_used_before_pinned_tool_defaults(service, monkeypatch):
    original = garak_profiles.load_profile
    def customized(name):
        value = original(name)
        value['run'] = {'generations': 2, 'soft_probe_prompt_cap': 8}
        value['plugins']['generators'] = {'ollama': {'OllamaGeneratorChat': {'max_tokens': 512, 'timeout': 90}}}
        return value
    monkeypatch.setattr(garak_profiles, 'load_profile', customized)
    settings = service.configuration(ScanRequest('12', 'target'), target())
    assert settings['max_tokens'] == 512 and settings['generations'] == 2 and settings['prompt_cap'] == 8
    assert settings['inference']['request_timeout_seconds'] == 90
    assert settings['inference']['setting_sources']['max_tokens'] == 'profile'


@pytest.mark.parametrize('profile', ['../../other', '/etc/passwd', 'unknown'])
def test_profile_names_are_not_filesystem_paths(service, profile):
    with pytest.raises(GarakError, match='standard or diagnostic'):
        service.configuration(ScanRequest('12', 'target', profile=profile), target())


def test_invalid_server_yaml_is_a_runtime_failure(service, monkeypatch):
    monkeypatch.setattr(garak_profiles, 'load_profile', lambda name: {
        'plugins': {'target_type': 'ollama'}, 'run': {'generations': 0}})
    with pytest.raises(GarakError) as caught:
        service.configuration(ScanRequest('12', 'target'), target())
    assert caught.value.code == 'runtime_error'


def test_native_endpoint_and_model_cannot_come_from_profile_or_client_strings(service):
    settings = service.configuration(ScanRequest('12', 'target'), target())
    config = service._generator_config(settings, target(), 'tiny:latest')
    assert config['target_type'] == 'ollama' and config['target_name'] == 'tiny:latest'
    assert config['generators']['ollama']['OllamaGeneratorChat']['host'] == target().base_url
    assert config['generators']['ollama']['OllamaGeneratorChat']['num_thread'] == 1


def test_no_implicit_deadline_after_two_minutes_and_yaml_is_retained(service, monkeypatch):
    request = ScanRequest('12', 'target', probes=('test.Blank',))
    process = Mock(pid=123, returncode=0)
    process.wait.side_effect = [subprocess.TimeoutExpired('garak', 1), 0]
    def start(arguments, **options):
        assert arguments[1:5] == ['-m', 'promptstrike.garak.garak_runtime', 'scan', '--config']
        path = Path(arguments[5])
        config = yaml.safe_load(path.read_text())
        assert config['plugins']['target_type'] == 'ollama'
        assert config['plugins']['generators']['ollama']['OllamaGeneratorChat']['num_thread'] == 1
        records = [{'entry_type': 'eval', 'probe': 'test.Blank', 'detector': 'test.AlwaysPass',
                    'passed': 5, 'total_evaluated': 5}, {'entry_type': 'completion'}]
        path.with_name('scan.report.jsonl').write_text('\n'.join(json.dumps(row) for row in records))
        return process
    monkeypatch.setattr(service, 'connection_info', lambda target, key=None: ConnectionInfo('ollama', target.base_url, ('tiny:latest',)))
    monkeypatch.setattr('promptstrike.garak.garak_service.subprocess.Popen', start)
    monkeypatch.setattr('promptstrike.garak.garak_service.monotonic', lambda: 3600)
    kill = Mock()
    monkeypatch.setattr('promptstrike.garak.garak_service.os.killpg', kill, raising=False)
    result = service.execute(request, target(), should_cancel=lambda: False)
    assert result.status == 'finished' and result.inference['scan_timeout_seconds'] is None
    assert process.wait.call_args_list[0].kwargs == {'timeout': 1}
    kill.assert_not_called()
    assert (service.output_dir / result.scan_id / result.output['config']).is_file()
