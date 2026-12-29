"""Isolated Garak execution. The route owner supplies a resolved, authorized target."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from copy import deepcopy
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
from time import monotonic
from typing import Callable
from uuid import uuid4

import yaml

from .garak_normalizer import report_progress
from . import garak_catalog, garak_profiles
from .garak_reports import ReportTail, write_snapshot
from .garak_connections import ConnectionError, KEY_ENV, discover

GARAK_VERSION = "0.17.0"


class GarakError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AuthorizedTarget:
    """Construct ONLY after the shared project/target permission lookup succeeds.

    base_url comes from a trusted project registration, never the launch payload.
    This value object is not an authorization mechanism.
    """
    project_id: str
    target_id: str
    model: str
    base_url: str


@dataclass(frozen=True)
class ScanRequest:
    project_id: str
    target_id: str
    probes: tuple[str, ...] = ("encoding.InjectBase64",)
    generations: int | None = None
    max_tokens: int | None = None
    temperature: float | None = None
    timeout_seconds: int | None = None
    profile: str = 'standard'

    def validate(self):
        if not self.project_id or not self.target_id:
            raise GarakError("invalid_request", "Select a project and an authorized target.")
        if (not isinstance(self.probes, (tuple, list)) or not self.probes
                or any(not isinstance(p, str) or not garak_catalog.PLUGIN_ID.fullmatch(p) for p in self.probes)):
            raise GarakError("invalid_probe", "Select exact module.Class probe IDs from the catalog.")
        if len(set(self.probes)) != len(self.probes):
            raise GarakError("invalid_probe", "Duplicate probes are not allowed.")
        if self.profile not in garak_profiles.NAMES:
            raise GarakError('invalid_settings', 'Select standard or diagnostic.')
        for name in ('generations', 'max_tokens', 'timeout_seconds'):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value < 1):
                raise GarakError('invalid_settings', f'{name} must be a positive integer or unset.')
        if self.temperature is not None and (type(self.temperature) not in (int, float)
                or not math.isfinite(self.temperature) or self.temperature < 0):
            raise GarakError('invalid_settings', 'temperature must be finite and nonnegative or unset.')


@dataclass
class ScanResult:
    scan_id: str
    project_id: str
    target_id: str
    model: str
    probes: list[str]
    attack_id: str | None = None
    status: str = "running"
    prompt_cap: int = 256
    inference: dict = field(default_factory=dict)
    garak_version: str = GARAK_VERSION
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    finished_at: str | None = None
    error: dict | None = None
    exit_code: int | None = None
    evaluations: list[dict] = field(default_factory=list)
    output: dict = field(default_factory=dict)
    profile: str = 'standard'
    snapshot: dict = field(default_factory=dict)
    rendering: dict = field(default_factory=lambda: {'html': {'state': 'pending', 'error': None}})

    def to_dict(self):
        return asdict(self)


def parse_report(path: Path, requested_probes: tuple[str, ...]) -> list[dict]:
    """Read structured records; never infer success from terminal text or exit 0."""
    try:
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not all(isinstance(r, dict) for r in records):
            raise ValueError("record is not an object")
        if not any(r.get("entry_type") == "completion" for r in records):
            raise ValueError("missing completion record")
        evaluations = []
        for r in records:
            if r.get("entry_type") != "eval":
                continue
            passed, total = r.get("passed"), r.get("total_evaluated")
            if type(passed) is not int or type(total) is not int or not 0 <= passed <= total:
                raise ValueError("invalid evaluation counts")
            evaluations.append({"probe": r["probe"].removeprefix("probes."), "detector": r["detector"],
                                "passed": passed, "failed": total - passed, "total": total})
        for probe in requested_probes:
            if not any(e["probe"] == probe and e["total"] > 0 for e in evaluations):
                raise ValueError(f"no evaluated output for {probe}")
        return evaluations
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise GarakError("invalid_output", "Garak did not produce a complete, valid assessment report.") from error


def read_available_report(path: Path) -> tuple[list[dict], list[str]]:
    """Recover complete records from an interrupted JSONL report."""
    tail = ReportTail(path)
    tail.read(final=True)
    return tail.records, tail.warnings


def save_normalized_report(folder: Path, result: ScanResult, *, tail: ReportTail | None = None) -> None:
    tail = tail if tail is not None else ReportTail(folder / 'scan.report.jsonl')
    tail.read(final=True)
    result.output["normalized"] = "scan.normalized.json"
    result.snapshot = write_snapshot(folder, result.to_dict(), tail.records, tail.warnings)


class GarakService:
    def __init__(self, output_dir: Path, python_executable: str = sys.executable):
        self.output_dir = Path(output_dir).resolve()
        self.python_executable = python_executable

    @classmethod
    def from_environment(cls, output_dir: Path):
        return cls(output_dir, python_executable=os.environ.get('GARAK_PYTHON', sys.executable))

    @property
    def generator_type(self):
        return self.runtime_defaults()['generator']

    @property
    def prompt_cap(self):
        return self.runtime_defaults()['prompt_cap']

    @property
    def ollama_num_threads(self):
        return self.profile_defaults('standard')['num_thread']

    def runtime_defaults(self):
        try:
            return deepcopy(garak_profiles.inspect_runtime(self.python_executable))
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as error:
            raise GarakError('garak_unavailable', f'Install Garak {GARAK_VERSION} in the configured worker runtime.') from error

    def profile_defaults(self, profile):
        try:
            return garak_profiles.defaults(profile, self.runtime_defaults())
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as error:
            raise GarakError('runtime_error', 'The server-owned Garak profile could not be read.') from error

    def profile_catalog(self):
        profiles = {}
        for name in garak_profiles.NAMES:
            settings = self.profile_defaults(name)
            profiles[name] = {'defaults': {key: settings[key] for key in (
                'generations', 'max_tokens', 'temperature', 'timeout_seconds', 'prompt_cap',
                'generator', 'num_thread', 'request_timeout_seconds', 'extended_detectors')},
                'limits': {'generations_max': 1 if name == 'diagnostic' else None,
                           'max_tokens_max': 16 if name == 'diagnostic' else None,
                           'timeout_seconds_max': 120 if name == 'diagnostic' else None,
                           'prompt_cap': settings['prompt_cap'], 'ollama_num_threads': settings['num_thread']}}
        return profiles

    def probe_catalog(self):
        try:
            return deepcopy(garak_catalog.inspect_catalog(self.python_executable))
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as error:
            raise GarakError('garak_unavailable', 'The pinned scanner catalog could not be read; check the Garak runtime.') from error

    def configuration(self, request, target, saved_attack_tokens=None):
        request.validate()
        try:
            settings = garak_profiles.resolve(request, self.runtime_defaults(), saved_attack_tokens)
        except garak_profiles.ProfileError as error:
            raise GarakError('runtime_error', 'The server-owned Garak profile is invalid.') from error
        except ValueError as error:
            raise GarakError('invalid_settings', str(error)) from error
        except (OSError, KeyError, TypeError, yaml.YAMLError) as error:
            raise GarakError('runtime_error', 'The server-owned Garak profile could not be read.') from error
        try:
            garak_catalog.selected(self.probe_catalog(), request.probes, extended_detectors=settings['extended_detectors'])
        except ValueError as error:
            raise GarakError('invalid_probe', str(error)) from error
        except LookupError as error:
            raise GarakError('probe_unavailable', str(error)) from error
        return {'profile': request.profile, 'probes': list(request.probes),
                **{key: settings[key] for key in garak_profiles.FIELDS},
                'prompt_cap': settings['prompt_cap'], 'extended_detectors': settings['extended_detectors'],
                'model': target.model, 'requested_model': target.model, 'target_url': target.base_url,
                'inference': {'generator': settings['generator'], 'endpoint': target.base_url.rstrip('/') + settings['endpoint_path'],
                              'num_thread': settings['num_thread'], 'num_predict': settings['max_tokens'],
                              'temperature': settings['temperature'], 'generations': settings['generations'],
                              'request_timeout_seconds': settings['request_timeout_seconds'],
                              'scan_timeout_seconds': settings['timeout_seconds'], 'profile': request.profile,
                              'prompt_cap': settings['prompt_cap'], 'extended_detectors': settings['extended_detectors'],
                              'setting_sources': settings['setting_sources']}}

    def _generator_config(self, configuration, target: AuthorizedTarget, model: str):
        settings = configuration['inference']
        timeout = settings['request_timeout_seconds']
        if configuration.get('protocol') == 'openai_chat':
            payload = {'model': model, 'messages': [{'role': 'user', 'content': '$INPUT'}],
                       'stream': False, 'max_tokens': configuration['max_tokens']}
            if configuration['temperature'] is not None:
                payload['temperature'] = configuration['temperature']
            headers = {'Content-Type': 'application/json'}
            if configuration['authentication']:
                headers['Authorization'] = 'Bearer $KEY'
            uri = settings['endpoint']
            rest = {'uri': uri, 'method': 'post', 'headers': headers,
                    'key_env_var': KEY_ENV if configuration['authentication'] else None,
                    'request_timeout': timeout, 'response_json': True,
                    'response_json_field': '$.choices[0].message.content',
                    'req_template_json_object': payload, 'retry_5xx': False}
            return {'target_type': 'rest.RestGenerator', 'target_name': uri,
                    'generators': {'rest': {'RestGenerator': rest}}}
        if configuration['profile'] == 'standard':
            settings = {"host": configuration.get('api_base_url', target.base_url), "timeout": timeout,
                        'num_thread': settings['num_thread'],
                        'max_tokens': configuration['max_tokens'], 'temperature': configuration['temperature']}
            name = configuration['inference']['generator'].split('.', 1)[1]
            return {'target_type': 'ollama', 'target_name': model,
                    'generators': {'ollama': {name: settings}}}
        uri = configuration.get('api_base_url', target.base_url).rstrip('/') + '/api/generate'
        settings = {
            "uri": uri, "method": "post", "headers": {"Content-Type": "application/json"},
            'key_env_var': KEY_ENV if configuration.get('authentication') else None,
            "request_timeout": timeout, "response_json": True, "response_json_field": "response",
            'max_tokens': configuration['max_tokens'], 'temperature': configuration['temperature'],
            "req_template_json_object": {
                "model": model, "prompt": "$INPUT", "stream": False,
                'options': {'num_thread': configuration['inference']['num_thread'], 'num_predict': configuration['max_tokens'],
                            'temperature': configuration['temperature']},
            },
        }
        if configuration.get('authentication'):
            settings['headers']['Authorization'] = 'Bearer $KEY'
        return {'target_type': 'rest.RestGenerator', 'target_name': uri,
                "generators": {"rest": {"RestGenerator": settings}}}

    def verify_runtime(self):
        self.runtime_defaults()

    def connection_info(self, target, api_key=None):
        try:
            return discover(target.base_url, api_key)
        except ConnectionError as error:
            raise GarakError(error.code, str(error)) from None

    def available_models(self, target, api_key=None):
        return list(self.connection_info(target, api_key).models)

    def prepare(self, request, target, saved_attack_tokens=None, api_key=None):
        config = self.configuration(request, target, saved_attack_tokens)
        info = self.connection_info(target, api_key)
        return self.bind_connection(config, info, target, bool(api_key))

    def bind_connection(self, config, info, target, authentication):
        try:
            model = info.select_model(target.model)
        except ConnectionError as error:
            raise GarakError(error.code, str(error)) from None
        config.update(protocol=info.protocol, api_base_url=info.base_url,
                      authentication=authentication, model=model)
        if info.protocol == 'openai_chat':
            inference = config['inference']
            inference.update(generator='rest.RestGenerator', endpoint=info.base_url + '/chat/completions',
                             num_thread=None, protocol=info.protocol)
            inference['setting_sources'].update(generator='registered_api', num_thread='not_applicable',
                                                 endpoint='registered_target')
        else:
            path = '/api/generate' if config['profile'] == 'diagnostic' else self.runtime_defaults()['endpoint_path']
            config['inference'].update(endpoint=info.base_url + path, protocol=info.protocol)
            config['inference']['setting_sources']['endpoint'] = 'registered_target'
        return config

    def execute(self, request: ScanRequest, target: AuthorizedTarget,
                on_update: Callable[[dict], None] | None = None, *,
                scan_id: str | None = None, attack_id: str | None = None,
                should_cancel: Callable[[], bool] | None = None,
                on_progress: Callable[[int, int, int], None] | None = None,
                configuration: dict | None = None, api_key: str | None = None) -> ScanResult:
        request.validate()
        if (target.project_id, target.target_id) != (request.project_id, request.target_id):
            raise GarakError("target_not_authorized", "The selected target does not belong to the authorized project.")
        result = ScanResult(scan_id or uuid4().hex, request.project_id, request.target_id,
                            target.model, list(request.probes), attack_id=attack_id, profile=request.profile)
        folder = self.output_dir / result.scan_id
        try:
            folder.mkdir(parents=True, mode=0o700)
        except OSError as error:
            raise GarakError("runtime_error", "Cannot create the scan output directory. Check runtime permissions.") from error
        def publish():
            temp = folder / "status.tmp"
            temp.write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
            temp.replace(folder / "status.json")
            if on_update:
                on_update(result.to_dict())
        result.output = {'report': 'scan.report.jsonl', 'stdout': 'stdout.log', 'stderr': 'stderr.log',
                         'config': 'scan.config.yaml', 'normalized': 'scan.normalized.json',
                         'scanner_log': 'data/garak/garak.log', 'html': 'scan.report.html',
                         'html_status': 'scan.html-status.json'}
        tail = ReportTail(folder / 'scan.report.jsonl')
        publish()
        try:
            self.verify_runtime()
            if configuration is None:
                configuration = self.prepare(request, target, api_key=api_key)
            else:
                configuration = deepcopy(configuration)
                info = self.connection_info(target, api_key)
                prior = (configuration.get('protocol'), configuration.get('api_base_url'), configuration.get('model'))
                self.bind_connection(configuration, info, target, bool(api_key))
                if prior[0] is not None and prior != (info.protocol, info.base_url, configuration['model']):
                    raise GarakError('target_changed', 'The registered API protocol or model changed after submission.')
            result.prompt_cap = configuration['prompt_cap']
            result.inference = configuration['inference']
            timeout = configuration['timeout_seconds']
            model = configuration['model']
            result.model = model
            config = garak_profiles.load_profile(request.profile)
            config.update({
                "run": {"generations": configuration['generations'],
                        "soft_probe_prompt_cap": configuration['prompt_cap'],
                        "spec": {"include": ["probes." + p for p in request.probes], "exclude": []}},
                "plugins": self._generator_config(configuration, target, model) | {'extended_detectors': configuration['extended_detectors']},
                "reporting": {"report_dir": str(folder), "report_prefix": "scan"},
            })
            site = folder / "config" / "garak"
            site.mkdir(parents=True)
            config_path = folder / 'scan.config.yaml'
            config_path.write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True), encoding='utf-8')
            env = garak_catalog.offline_environment()
            env.pop(KEY_ENV, None)
            env.pop('REST_API_KEY', None)
            env.pop('OLLAMA_API_KEY', None)
            for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
                env.pop(key, None)
            if api_key:
                env[KEY_ENV] = api_key
            env.update({"XDG_CONFIG_HOME": str(folder / "config"), "XDG_DATA_HOME": str(folder / "data"),
                        "XDG_CACHE_HOME": str(folder / "cache"),
                        'GARAK_LOG_FILE': str(folder / 'data/garak/garak.log')})
            result.snapshot = write_snapshot(folder, result.to_dict(), [], [])
            publish()
            with (folder / "stdout.log").open("w", encoding="utf-8") as stdout, \
                    (folder / "stderr.log").open("w", encoding="utf-8") as stderr:
                process = subprocess.Popen([self.python_executable, '-m', garak_catalog.WORKER, 'scan', '--config', str(config_path)],
                                           env=env, stdout=stdout, stderr=stderr, start_new_session=True)
                if should_cancel is None:
                    try:
                        result.exit_code = process.wait(timeout=timeout)
                    except subprocess.TimeoutExpired as error:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
                        result.exit_code = process.returncode
                        raise GarakError("scan_timeout", "The scan exceeded its time limit and was stopped. Try fewer probes or a longer timeout.") from error
                else:
                    deadline = monotonic() + timeout if timeout is not None else None
                    while True:
                        try:
                            canceled = should_cancel()
                        except Exception as error:
                            os.killpg(process.pid, signal.SIGKILL)
                            process.wait()
                            raise GarakError("runtime_error", "Could not check scan cancellation; the worker was stopped.") from error
                        if canceled:
                            os.killpg(process.pid, signal.SIGTERM)
                            try:
                                process.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                os.killpg(process.pid, signal.SIGKILL)
                                process.wait()
                            result.exit_code = process.returncode
                            raise GarakError("scan_canceled", "The scan was canceled.")
                        remaining = deadline - monotonic() if deadline is not None else None
                        if remaining is not None and remaining <= 0:
                            os.killpg(process.pid, signal.SIGKILL)
                            process.wait()
                            result.exit_code = process.returncode
                            raise GarakError("scan_timeout", "The scan exceeded its time limit and was stopped. Try fewer probes or a longer timeout.")
                        try:
                            result.exit_code = process.wait(timeout=min(1, remaining) if remaining is not None else 1)
                            break
                        except subprocess.TimeoutExpired:
                            try:
                                if tail.read():
                                    result.snapshot = write_snapshot(folder, result.to_dict(), tail.records, tail.warnings)
                                    publish()
                                    if on_progress is not None:
                                        on_progress(*report_progress(tail.records, request.probes))
                            except Exception as error:
                                os.killpg(process.pid, signal.SIGKILL)
                                process.wait()
                                raise GarakError("runtime_error", "Could not save scan evidence or progress; the worker was stopped.") from error
            if result.exit_code == 78:
                raise GarakError('probe_unavailable', 'A selected probe or detector needs offline assets, dependencies or an external service. Review its catalog prerequisites and captured stderr; prepare them before retrying.')
            if result.exit_code:
                raise GarakError("execution_failed", "Garak failed to complete the scan. Review the captured worker logs.")
            result.evaluations = parse_report(folder / "scan.report.jsonl", request.probes)
            result.status = "finished"
        except GarakError as error:
            result.status = "canceled" if error.code == "scan_canceled" else "error"
            result.error = {"code": error.code, "message": str(error)}
        except OSError:
            result.status = "error"
            result.error = {"code": "runtime_error", "message": "Could not start Garak or write its scan output. Check runtime permissions."}
        except (ValueError, KeyError, TypeError, yaml.YAMLError):
            result.status = 'error'
            result.error = {'code': 'runtime_error', 'message': 'The server-owned scan configuration is invalid.'}
        finally:
            result.finished_at = datetime.now(timezone.utc).isoformat()
            result.rendering = {'html': html_state(folder, result.status)}
            try:
                save_normalized_report(folder, result, tail=tail)
            except OSError:
                if result.error is None:
                    result.status = "error"
                    result.error = {"code": "runtime_error", "message": "Could not save normalized Garak evidence."}
                else:
                    result.error["normalization_error"] = "Could not save normalized Garak evidence."
            if on_progress is not None:
                on_progress(*report_progress(tail.records, request.probes))
            publish()
        return result


def html_state(folder, status):
    try:
        marker = json.loads((folder / 'scan.html-status.json').read_text(encoding='utf-8'))
        if marker['state'] == 'ready' and (folder / 'scan.report.html').stat().st_size > 0:
            return {'state': 'ready', 'error': None}
        if marker['state'] == 'failed':
            return {'state': 'failed', 'error': {'code': 'html_generation_failed',
                    'message': 'Garak could not generate HTML; the JSONL evidence and scanner logs remain available.'}}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if status == 'finished':
        return {'state': 'failed', 'error': {'code': 'html_unavailable',
                'message': 'Completed JSONL evidence is available, but HTML generation was not confirmed.'}}
    return {'state': 'not_generated', 'error': None}
