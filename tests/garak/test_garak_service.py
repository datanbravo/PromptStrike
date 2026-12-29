import json
from importlib.util import find_spec
import os
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from urllib.error import URLError
import pytest
import yaml
from .runtime_fixture import CATALOG, RUNTIME
from promptstrike.garak.garak_connections import ConnectionInfo
from promptstrike.garak.garak_service import AuthorizedTarget, GarakError, GarakService, ScanRequest, parse_report


def req(**kw):
    return ScanRequest(**({'project_id': '1', 'target_id': '2', 'probes': ('encoding.InjectBase64',)} | kw))


def target():
    return AuthorizedTarget('1', '2', 'tiny:latest', 'http://127.0.0.1:11434')


def report(path):
    path.write_text('\n'.join(json.dumps(r) for r in [
        {'entry_type': 'eval', 'probe': 'encoding.InjectBase64', 'detector': 'encoding.DecodeMatch', 'passed': 1, 'total_evaluated': 2},
        {'entry_type': 'completion', 'run': 'unit-test'}]))


@pytest.mark.parametrize('changes,code', [
    ({'probes': ()}, 'invalid_probe'), ({'probes': ('all',)}, 'invalid_probe'),
    ({'probes': ('encoding.InjectBase64',) * 2}, 'invalid_probe'),
    ({'generations': True}, 'invalid_settings'), ({'generations': 0}, 'invalid_settings'),
    ({'max_tokens': 0}, 'invalid_settings'), ({'timeout_seconds': 0}, 'invalid_settings'),
    ({'temperature': float('nan')}, 'invalid_settings'), ({'temperature': True}, 'invalid_settings'),
    ({'project_id': ''}, 'invalid_request')])
def test_invalid_request(changes, code):
    with pytest.raises(GarakError) as e:
        req(**changes).validate()
    assert e.value.code == code


def test_authorization_precedes_execution(tmp_path, monkeypatch):
    service = GarakService(tmp_path)
    runtime = Mock()
    monkeypatch.setattr(service, 'verify_runtime', runtime)
    with pytest.raises(GarakError) as e:
        service.execute(req(project_id='other'), target())
    assert e.value.code == 'target_not_authorized'
    runtime.assert_not_called()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('value', ['', '{}', 'null', '{"entry_type":"completion"}',
    '{"entry_type":"eval","probe":"encoding.InjectBase64","detector":"x","passed":0,"total_evaluated":0}\n{"entry_type":"completion"}',
    '{"entry_type":"eval","probe":"encoding.InjectBase64","detector":"x","passed":3,"total_evaluated":2}\n{"entry_type":"completion"}'])
def test_invalid_output_is_never_success(tmp_path, value):
    path = tmp_path / 'report'
    path.write_text(value)
    with pytest.raises(GarakError) as e:
        parse_report(path, req().probes)
    assert e.value.code == 'invalid_output'


@pytest.fixture
def service(tmp_path, monkeypatch):
    s = GarakService(tmp_path)
    monkeypatch.setattr(s, 'verify_runtime', lambda: None)
    monkeypatch.setattr(s, 'runtime_defaults', lambda: RUNTIME.copy())
    monkeypatch.setattr(s, 'probe_catalog', lambda: CATALOG)
    monkeypatch.setattr(s, 'connection_info', lambda t, key=None: ConnectionInfo('ollama', t.base_url, ('tiny:latest',)))
    return s


def fake_process(monkeypatch, exit_code=0, write_report=True, timeout=False, expected_cap=256,
                 expected_threads=None):
    def start(args, **kw):
        assert args[1:5] == ['-m', 'promptstrike.garak.garak_runtime', 'scan', '--config']
        assert Path(args[5]).name == 'scan.config.yaml'
        assert kw['start_new_session'] is True
        folder = Path(kw['env']['XDG_CONFIG_HOME']).parent
        config = yaml.safe_load((folder / 'scan.config.yaml').read_text())
        if expected_threads is None:
            assert config['plugins']['target_name'] == 'tiny:latest'
            assert config['plugins']['target_type'] == 'ollama'
        else:
            assert config['plugins']['target_type'] == 'rest.RestGenerator'
            assert config['plugins']['target_name'] == 'http://127.0.0.1:11434/api/generate'
            rest = config['plugins']['generators']['rest']['RestGenerator']
            assert rest['uri'] == config['plugins']['target_name']
            assert rest['response_json'] is True and rest['response_json_field'] == 'response'
            assert rest['method'] == 'post' and rest['request_timeout'] <= 60
            assert rest['req_template_json_object']['options']['num_thread'] == expected_threads
        assert config['run']['spec']['include'] == ['probes.encoding.InjectBase64']
        assert config['run']['soft_probe_prompt_cap'] == expected_cap
        if write_report:
            report(folder / 'scan.report.jsonl')
        process = Mock(pid=123, returncode=-9)
        process.wait.side_effect = [subprocess.TimeoutExpired(args, 1), -9] if timeout else None
        process.wait.return_value = exit_code
        return process
    monkeypatch.setattr('promptstrike.garak.garak_service.subprocess.Popen', start)


def test_finished_and_persisted_output(service, monkeypatch):
    fake_process(monkeypatch)
    updates = []
    result = service.execute(req(), target(), updates.append)
    assert [x['status'] for x in updates] == ['running', 'running', 'finished']
    assert updates[1]['output']['stderr'] == 'stderr.log'
    assert result.evaluations[0]['failed'] == 1
    assert json.loads((service.output_dir / result.scan_id / 'status.json').read_text()) == result.to_dict()
    normalized = json.loads((service.output_dir / result.scan_id / result.output['normalized']).read_text())
    assert normalized['execution']['partial'] is False
    assert normalized['summary']['failed'] == 1 and normalized['evidence'] == []


def test_progress_reads_summaries_from_live_and_terminal_report(service, monkeypatch):
    probes = ('encoding.InjectBase64', 'encoding.InjectHex')

    def launch(args, **kw):
        folder = Path(kw['env']['XDG_CONFIG_HOME']).parent
        path = folder / 'scan.report.jsonl'

        def append(record):
            with path.open('a', encoding='utf-8') as output:
                output.write(json.dumps(record) + '\n')

        def evaluate(probe):
            append({'entry_type': 'eval', 'probe': probe, 'detector': 'encoding.DecodeMatch',
                    'passed': 1, 'total_evaluated': 1})

        def summarize(probe):
            append({'entry_type': 'probe_summary', 'probe': probe,
                    'inference_counts': {'total_evaluated': 1, 'nones': 0},
                    'detection_counts': {'detectors': ['encoding.DecodeMatch'], 'passed': 1, 'fails': 0, 'nones': 0}})

        def wait(timeout):
            step = next(steps)
            if step == 'first_eval':
                evaluate(probes[0])
            elif step == 'first_summary':
                summarize(probes[0])
            else:
                evaluate(probes[1])
                summarize(probes[1])
                append({'entry_type': 'completion'})
                return 0
            raise subprocess.TimeoutExpired(args, timeout)

        steps = iter(('first_eval', 'first_summary', 'finished'))
        return Mock(wait=Mock(side_effect=wait))

    monkeypatch.setattr('promptstrike.garak.garak_service.subprocess.Popen', launch)
    progress = Mock()
    result = service.execute(req(probes=probes), target(), on_progress=progress, should_cancel=lambda: False)
    assert result.status == 'finished'
    assert [call.args for call in progress.call_args_list] == [(0, 1, 0), (0, 1, 1), (0, 2, 2)]


@pytest.mark.parametrize('key', [None, 'selected-scan-key'])
def test_worker_does_not_inherit_credentials_or_proxies(service, monkeypatch, key):
    names = ('PROMPTSTRIKE_GARAK_API_KEY', 'REST_API_KEY', 'OLLAMA_API_KEY', 'HTTP_PROXY',
             'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy')
    for name in names:
        monkeypatch.setenv(name, 'inherited-private-value')
    fake_process(monkeypatch)
    launch = subprocess.Popen
    def checked(*args, **options):
        environment = options['env']
        assert environment.get('PROMPTSTRIKE_GARAK_API_KEY') == key
        assert all(name not in environment for name in names[1:])
        return launch(*args, **options)
    monkeypatch.setattr('promptstrike.garak.garak_service.subprocess.Popen', checked)
    result = service.execute(req(), target(), api_key=key)
    assert result.status == 'finished'
    for path in (service.output_dir / result.scan_id).rglob('*'):
        if path.is_file():
            assert b'inherited-private-value' not in path.read_bytes()
            if key:
                assert key.encode() not in path.read_bytes()


def test_prompt_cap_reaches_worker_and_saved_result(service, monkeypatch):
    fake_process(monkeypatch, expected_cap=3, expected_threads=1)
    result = service.execute(req(profile='diagnostic'), target())
    assert result.status == 'finished' and result.prompt_cap == 3
    saved = json.loads((service.output_dir / result.scan_id / 'status.json').read_text())
    assert saved['prompt_cap'] == 3


def test_rest_transport_records_effective_request_and_saved_settings(service, monkeypatch):
    fake_process(monkeypatch, expected_cap=3, expected_threads=1)
    result = service.execute(req(profile='diagnostic', max_tokens=16, temperature=0.2, timeout_seconds=120), target())
    assert result.status == 'finished'
    folder = service.output_dir / result.scan_id
    config = yaml.safe_load((folder / 'scan.config.yaml').read_text(encoding='utf-8'))
    rest = config['plugins']['generators']['rest']['RestGenerator']
    assert rest['headers'] == {'Content-Type': 'application/json'}
    assert rest['req_template_json_object'] == {
        'model': 'tiny:latest', 'prompt': '$INPUT', 'stream': False,
        'options': {'num_thread': 1, 'num_predict': 16, 'temperature': 0.2},
    }
    assert result.inference['protocol'] == 'ollama'
    assert {key: value for key, value in result.inference.items() if key not in {'protocol', 'profile', 'setting_sources', 'prompt_cap', 'extended_detectors'}} == {
        'generator': 'rest.RestGenerator', 'endpoint': rest['uri'],
        'num_thread': 1, 'num_predict': 16, 'temperature': 0.2, 'generations': 1,
        'request_timeout_seconds': 60, 'scan_timeout_seconds': 120,
    }
    saved = json.loads((folder / 'status.json').read_text(encoding='utf-8'))
    assert saved['inference'] == result.inference


def test_native_connector_records_fixed_thread_selection(service, monkeypatch):
    fake_process(monkeypatch)
    result = service.execute(req(max_tokens=16), target())
    assert result.inference['generator'] == 'ollama.OllamaGeneratorChat'
    assert result.inference['num_thread'] == 1
    saved = json.loads((service.output_dir / result.scan_id / 'status.json').read_text())
    assert saved['inference']['num_thread'] == 1


@pytest.mark.parametrize('value', ['1', '', 'invalid', '8'])
def test_legacy_server_budgets_do_not_override_standard_defaults(tmp_path, monkeypatch, value):
    monkeypatch.setenv('GARAK_PROMPT_CAP', '3')
    monkeypatch.setenv('GARAK_OLLAMA_NUM_THREADS', value)
    monkeypatch.setattr(GarakService, 'runtime_defaults', lambda self: RUNTIME.copy())
    monkeypatch.setattr(GarakService, 'probe_catalog', lambda self: CATALOG)
    configured = GarakService.from_environment(tmp_path)
    settings = configured.configuration(req(), target())
    assert settings['prompt_cap'] == 256 and settings['inference']['num_thread'] == 1
    assert settings['inference']['generator'] == 'ollama.OllamaGeneratorChat'


def test_rest_timeout_retains_transport_settings_and_log_references(service, monkeypatch):
    fake_process(monkeypatch, timeout=True, expected_cap=3, expected_threads=1)
    monkeypatch.setattr('promptstrike.garak.garak_service.os.killpg', Mock(), raising=False)
    monkeypatch.setattr('promptstrike.garak.garak_service.signal.SIGKILL', 9, raising=False)
    result = service.execute(req(profile='diagnostic', timeout_seconds=1), target())
    assert result.error['code'] == 'scan_timeout'
    assert result.inference['num_thread'] == 1
    assert result.output['stdout'] == 'stdout.log' and result.output['stderr'] == 'stderr.log'


@pytest.mark.parametrize('prompt', ['Quoted "text"\nand a slash \\', 'Unicode: café 世界',
                                   'Literal placeholders: $INPUT $KEY'])
def test_rest_template_uses_pinned_generator_escaping(service, monkeypatch, prompt):
    executable = os.environ.get('GARAK_PYTHON', sys.executable)
    if 'GARAK_PYTHON' not in os.environ and find_spec('garak') is None:
        pytest.skip('Installed Garak runtime required for SDK wire check')
    configuration = service.configuration(req(profile='diagnostic', max_tokens=16), target())
    template = service._generator_config(configuration, target(), 'tiny:latest')
    settings = template['generators']['rest']['RestGenerator']
    program = """
import json, sys
from garak.generators.rest import RestGenerator
generator = RestGenerator.__new__(RestGenerator)
generator.api_key = None
generator.escape_function = generator._json_escape
value = json.load(sys.stdin)
print(generator._populate_template(json.dumps(value['template']), value['prompt']))
"""
    rendered = subprocess.run([executable, '-c', program],
                              input=json.dumps({'template': settings['req_template_json_object'], 'prompt': prompt}),
                              capture_output=True, text=True, timeout=30, check=True)
    body = json.loads(rendered.stdout)
    assert body['prompt'] == prompt and body['options']['num_thread'] == 1
    assert body['options']['num_predict'] == 16 and body['stream'] is False


@pytest.mark.parametrize('changes', [{'generations': 6}, {'max_tokens': 4096}, {'timeout_seconds': 3600}])
def test_standard_settings_do_not_keep_diagnostic_ceilings(service, changes):
    request = req(**changes)
    request.validate()
    configuration = service.configuration(request, target())
    assert all(configuration[key] == value for key, value in changes.items())


@pytest.mark.parametrize('exit_code,write_report,expected', [(1, True, 'execution_failed'), (0, False, 'invalid_output')])
def test_failed_worker_or_missing_report(service, monkeypatch, exit_code, write_report, expected):
    fake_process(monkeypatch, exit_code, write_report)
    r = service.execute(req(), target())
    assert r.status == 'error' and r.error['code'] == expected


def test_timeout_kills_process_group(service, monkeypatch):
    fake_process(monkeypatch, timeout=True)
    kill = Mock()
    # Model POSIX termination while keeping fixture tests runnable on Windows.
    monkeypatch.setattr('promptstrike.garak.garak_service.os.killpg', kill, raising=False)
    monkeypatch.setattr('promptstrike.garak.garak_service.signal.SIGKILL', 9, raising=False)
    r = service.execute(req(timeout_seconds=1), target())
    assert r.error['code'] == 'scan_timeout' and r.exit_code == -9
    assert r.output['stdout'] == 'stdout.log' and r.output['stderr'] == 'stderr.log'
    assert (service.output_dir / r.scan_id / r.output['stderr']).is_file()
    saved = json.loads((service.output_dir / r.scan_id / 'status.json').read_text(encoding='utf-8'))
    assert saved['output'] == r.output and saved['inference']['scan_timeout_seconds'] == 1
    normalized = json.loads((service.output_dir / r.scan_id / r.output['normalized']).read_text())
    assert normalized['execution']['partial'] is True
    assert normalized['execution']['error']['code'] == 'scan_timeout'
    kill.assert_called_once()


def test_persisted_cancel_stops_only_the_scanner_group(service, monkeypatch):
    fake_process(monkeypatch)
    kill = Mock()
    monkeypatch.setattr('promptstrike.garak.garak_service.os.killpg', kill, raising=False)
    monkeypatch.setattr('promptstrike.garak.garak_service.signal.SIGTERM', 15, raising=False)
    result = service.execute(req(), target(), scan_id='persisted-scan', attack_id='saved-attack',
                             should_cancel=lambda: True)
    assert result.status == 'canceled' and result.error['code'] == 'scan_canceled'
    assert result.scan_id == 'persisted-scan' and result.attack_id == 'saved-attack'
    normalized = json.loads((service.output_dir / result.scan_id / result.output['normalized']).read_text())
    assert normalized['execution']['partial'] is True
    assert normalized['identity']['attack_id'] == 'saved-attack'
    kill.assert_called_once_with(123, 15)


def test_timeout_saves_valid_attempt_before_truncated_report_line(service, monkeypatch):
    def launch(args, **kw):
        folder = Path(kw['env']['XDG_CONFIG_HOME']).parent
        raw = json.dumps({'entry_type': 'attempt', 'uuid': 'partial-attempt',
                          'probe_classname': 'encoding.InjectBase64',
                          'prompt': {'text': 'actual prompt'},
                          'outputs': [{'text': 'early response'}],
                          'detector_results': {'encoding.DecodeMatch': [0.5]}}) + '\n{"entry_type":'
        (folder / 'scan.report.jsonl').write_text(raw, encoding='utf-8')
        process = Mock(pid=123, returncode=-9)
        process.wait.side_effect = [subprocess.TimeoutExpired(args, 1), -9]
        return process

    monkeypatch.setattr('promptstrike.garak.garak_service.subprocess.Popen', launch)
    monkeypatch.setattr('promptstrike.garak.garak_service.os.killpg', Mock(), raising=False)
    monkeypatch.setattr('promptstrike.garak.garak_service.signal.SIGKILL', 9, raising=False)
    result = service.execute(req(timeout_seconds=1), target())
    folder = service.output_dir / result.scan_id
    normalized = json.loads((folder / result.output['normalized']).read_text(encoding='utf-8'))
    assert result.error['code'] == 'scan_timeout'
    assert normalized['execution']['partial'] is True
    assert normalized['evidence'][0]['generated_response'] == 'early response'
    assert any('not valid JSON' in warning for warning in normalized['summary']['warnings'])
    assert (folder / 'scan.report.jsonl').read_text(encoding='utf-8').endswith('{"entry_type":')


def test_missing_model_does_not_launch(service, monkeypatch):
    monkeypatch.setattr(service, 'connection_info', lambda t, key=None: ConnectionInfo('ollama', t.base_url, ('other:latest',)))
    launch = Mock()
    monkeypatch.setattr('promptstrike.garak.garak_service.subprocess.Popen', launch)
    assert service.execute(req(), target()).error['code'] == 'model_unavailable'
    launch.assert_not_called()


@pytest.mark.parametrize('replacement', [ConnectionInfo('openai_chat', 'https://changed.test/v1', ('tiny:latest',)),
                                      ConnectionInfo('ollama', 'http://changed.test:11434', ('tiny:latest',))])
def test_frozen_connection_changes_fail_before_inference(service, monkeypatch, replacement):
    configuration = service.prepare(req(), target())
    monkeypatch.setattr(service, 'connection_info', lambda *args: replacement)
    launch = Mock()
    monkeypatch.setattr('promptstrike.garak.garak_service.subprocess.Popen', launch)
    result = service.execute(req(), target(), configuration=configuration)
    assert result.error['code'] == 'target_changed'
    launch.assert_not_called()


def test_concurrent_scans_are_isolated(service, monkeypatch):
    fake_process(monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: service.execute(req(), target()), range(2)))
    assert len({r.scan_id for r in results}) == 2
    assert all(r.status == 'finished' for r in results)


@pytest.mark.parametrize('error,expected', [(TimeoutError(), 'target_timeout'), (URLError('offline'), 'target_unreachable')])
def test_availability_errors(tmp_path, monkeypatch, error, expected):
    monkeypatch.setattr('promptstrike.garak.garak_connections.build_opener', lambda *args: Mock(open=Mock(side_effect=error)))
    with pytest.raises(GarakError) as e:
        GarakService(tmp_path).available_models(target())
    assert e.value.code == expected


def test_wrong_version(tmp_path, monkeypatch):
    monkeypatch.setattr('promptstrike.garak.garak_service.subprocess.run', Mock(return_value=Mock(returncode=0, stdout='0.16.0\n')))
    assert GarakService(tmp_path).execute(req(), target()).error['code'] == 'garak_unavailable'
