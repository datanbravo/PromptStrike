"""Standard-library VM configuration, HTTP and evidence helpers for recovery."""
from datetime import datetime, timezone
import json
from pathlib import Path
import os
import shutil
import tempfile
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID, uuid4

if __package__:
    from . import setup_promptstrike as setup
else:
    import setup_promptstrike as setup


ROOT = Path(__file__).resolve().parents[1]


SCAN_PROCESS_WATCHER = r'''
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from time import monotonic, sleep
from uuid import UUID

def find_process(folder, project_id, scan_id, proc=Path('/proc')):
    status = folder / 'status.json'
    if folder.is_symlink() or status.is_symlink():
        raise RuntimeError('Untrusted scan artifact path')
    try:
        run = json.loads(status.read_text())
    except (OSError, ValueError):
        return None
    if str(run.get('project_id')) != project_id or UUID(run.get('scan_id', '')) != scan_id:
        raise RuntimeError('Scan artifact identity mismatch')
    if run.get('status') in {'finished', 'error', 'canceled'}:
        return {'observed': False, 'reason': 'execution_already_terminal'}
    expected = ('XDG_CONFIG_HOME=' + str(folder / 'config')).encode()
    for process in proc.iterdir():
        if not process.name.isdecimal():
            continue
        try:
            arguments = (process / 'cmdline').read_bytes().rstrip(b'\0').split(b'\0')
            legacy = arguments[1:] == [b'-m', b'garak']
            configured = arguments[1:] == [b'-m', b'garak', b'--config', str(folder / 'scan.config.yaml').encode()]
            guarded = arguments[1:] == [b'-m', b'promptstrike.garak.garak_runtime', b'scan', b'--config',
                                        str(folder / 'scan.config.yaml').encode()]
            if not (legacy or configured or guarded):
                continue
            if expected not in (process / 'environ').read_bytes().split(b'\0'):
                continue
            return {'observed': True, 'process_id': int(process.name),
                    'project_id': project_id, 'scan_id': str(scan_id),
                    'observed_at': datetime.now(timezone.utc).isoformat()}
        except OSError:
            continue
    return None

if __name__ == '__main__':
    project_id, scan_id = sys.argv[1], UUID(sys.argv[2])
    deadline = monotonic() + float(sys.argv[3])
    result = None
    while monotonic() < deadline:
        result = find_process(Path('/results') / scan_id.hex, project_id, scan_id)
        if result is not None:
            break
        sleep(0.02)
    print(json.dumps(result or {'observed': False, 'reason': 'process_not_observed_before_deadline'}))
'''


class RecoveryError(RuntimeError):
    pass


class ApiError(RecoveryError):
    def __init__(self, status, code):
        self.status = status
        super().__init__(f'HTTP {status}: {code}')


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None


class VmRuntime:
    def __init__(self, root=ROOT):
        self.root = Path(root).resolve()
        self.values = setup.read_config(self.root / 'VM/.env.vm', self.root)
        self.values.setdefault('VM_INSTALLATION_ID', setup.installation_id(self.root))
        self.base = 'http://127.0.0.1:' + self.values['APP_PORT']
        self.commands = setup.Commands(self.root, lambda message: None)
        self.commands.values = self.values
        self.commands.docker = ['docker', '--host', 'unix:///var/run/docker.sock']
        self.opener = build_opener(ProxyHandler({}), NoRedirects())

    def preflight(self, *, allow_stopped_api=False):
        if shutil.which('docker') is None:
            raise RecoveryError('Prepared Docker CLI and noninteractive access are required.')
        checked = self.commands.run(self.commands.docker + ['info', '--format', '{{.OSType}}'],
                                    'Check noninteractive Docker access', capture=True, check=False, timeout=15)
        if checked.returncode and shutil.which('sudo'):
            self.commands.docker = ['sudo', '-n', 'docker', '--host', 'unix:///var/run/docker.sock']
            checked = self.commands.run(self.commands.docker + ['info', '--format', '{{.OSType}}'],
                                        'Check noninteractive sudo Docker access', capture=True,
                                        check=False, timeout=15)
        if checked.returncode or checked.stdout.strip() != 'linux':
            raise RecoveryError('Noninteractive access to the local Linux Docker engine is required; no services changed.')
        services = self.owned_services(healthy=not allow_stopped_api)
        if allow_stopped_api:
            database = services['db']['State']
            api = services['api']['State']
            if (not database.get('Running') or database.get('Health', {}).get('Status') != 'healthy' or
                    api.get('Paused') or api.get('Restarting') or
                    (api.get('Running') and api.get('Health', {}).get('Status') != 'healthy')):
                raise RecoveryError('Database must be healthy; API must be healthy or stopped.')
        for container in services.values():
            name = container['Config'].get('Image')
            if not name or self.commands.image(name) is None:
                raise RecoveryError('The running VM application/database images must already be available locally.')
        if services['api']['State'].get('Running') and self.request('GET', '/api/health').get('database') != 'connected':
            raise RecoveryError('The VM API/database must be healthy before recovery testing.')

    def redact(self, value):
        text = json.dumps(value, ensure_ascii=False)
        secrets = [self.values.get(key, '') for key in
                   ('DATABASE_URL', 'POSTGRES_PASSWORD', 'PROMPTSTRIKE_OPERATOR_TOKEN')]
        for secret in sorted(filter(None, secrets), key=len, reverse=True):
            text = text.replace(secret, '[redacted]')
        return json.loads(text)

    def request(self, method, path, payload=None, *, authenticated=False, expected=200):
        headers = {'Content-Type': 'application/json'}
        if authenticated:
            token = self.values.get('PROMPTSTRIKE_OPERATOR_TOKEN')
            if not token:
                raise RecoveryError('Private VM configuration has no operator token; review setup.')
            headers['X-PromptStrike-Operator-Token'] = token
        request = Request(self.base + path, method=method, headers=headers,
                          data=json.dumps(payload).encode() if payload is not None else None)
        try:
            try:
                response = self.opener.open(request, timeout=10)
            except HTTPError as error:
                response = error
            with response:
                status = response.code
                raw = response.read()
            data = json.loads(raw)
        except (OSError, URLError, ValueError):
            raise RecoveryError('API request could not finish or returned invalid JSON; check status before retrying.') from None
        if status != expected:
            detail = data.get('detail', {}) if isinstance(data, dict) else {}
            code = detail.get('code', 'request_failed') if isinstance(detail, dict) else 'request_failed'
            raise ApiError(status, str(code))
        return data

    def native_models(self):
        try:
            with self.opener.open('http://127.0.0.1:11434/api/tags', timeout=10) as response:
                data = json.load(response)
            names = {item['name'] for item in data['models']}
            if not all(isinstance(name, str) for name in names):
                raise ValueError
            return names
        except (OSError, URLError, ValueError, KeyError, TypeError):
            raise RecoveryError('Native Ollama model inventory is unavailable; no model was downloaded.') from None

    def owned_services(self, *, healthy=False):
        services = {}
        for container in setup.owned_containers(self.commands):
            labels = container['Config'].get('Labels') or {}
            service = labels.get('com.docker.compose.service')
            if service not in {'api', 'db'}:
                continue
            if (service in services or
                    labels.get(setup.INSTALL_LABEL) != self.values['VM_INSTALLATION_ID'] or
                    labels.get('com.docker.compose.project') != self.values['COMPOSE_PROJECT_NAME']):
                raise RecoveryError('VM containers do not match this installation; no service was changed.')
            state = container.get('State', {})
            if healthy and (not state.get('Running') or state.get('Health', {}).get('Status') != 'healthy'):
                raise RecoveryError('The selected VM API and database must both be healthy.')
            services[service] = container
        if set(services) != {'api', 'db'}:
            raise RecoveryError('Expected owned VM api/db containers were not found.')
        api = services['api']
        command = ' '.join(api['Config'].get('Cmd') or [])
        environment = dict(item.split('=', 1) for item in api['Config'].get('Env', []) if '=' in item)
        # Configured bindings survive docker stop; runtime network bindings do not.
        bindings = services['db'].get('HostConfig', {}).get('PortBindings', {}).get('5432/tcp') or []
        if (api.get('HostConfig', {}).get('NetworkMode') != 'host' or
                'promptstrike.garak.garak_app:app' not in command.split() or
                f"--host 127.0.0.1 --port {self.values['APP_PORT']} " not in command or
                environment.get('DATABASE_URL') != self.values['DATABASE_URL'] or
                environment.get('GARAK_OUTPUT_DIR') != '/results' or
                environment.get('PROMPTSTRIKE_OPERATOR_TOKEN', '') != self.values.get('PROMPTSTRIKE_OPERATOR_TOKEN', '') or
                not any(item.get('HostIp') == '127.0.0.1' and
                        item.get('HostPort') == self.values['POSTGRES_PORT'] for item in bindings)):
            raise RecoveryError('VM ports, database URL, storage or entrypoint do not match its running containers.')
        return services

    def hashes(self, project_id, scan_id):
        self.owned_services()
        program = """
from hashlib import sha256
import json, pathlib, sys
from uuid import UUID
folder = pathlib.Path('/results') / UUID(sys.argv[2]).hex
def hashes():
    if folder.is_symlink() or not folder.is_dir() or (folder / 'status.json').is_symlink():
        return {}
    run = json.loads((folder / 'status.json').read_text())
    if str(run['project_id']) != sys.argv[1] or UUID(run['scan_id']) != UUID(sys.argv[2]):
        return {}
    result = {}
    for name in ('status.json', 'scan.report.jsonl', 'scan.normalized.json'):
        path = folder / name
        if path.is_symlink():
            return {}
        if path.is_file():
            with path.open('rb') as stream:
                digest = sha256()
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(chunk)
            result[name] = digest.hexdigest()
    return result
try:
    result = hashes()
except (OSError, ValueError, KeyError, TypeError):
    result = {}
print(json.dumps(result))
"""
        checked = self.commands.dc(['exec', '-T', 'api', 'python', '-c', program,
                                    str(project_id), str(scan_id)],
                                   'Read scan artifact hashes', capture=True, timeout=30)
        try:
            return json.loads(checked.stdout)
        except ValueError:
            raise RecoveryError('Could not read scan artifact hashes.') from None

    def prepare_outage(self):
        services = self.owned_services(healthy=True)
        result = {name: services[name]['Id'] for name in ('api', 'db')}
        if any(len(value) != 64 or any(char not in '0123456789abcdef' for char in value) for value in result.values()):
            raise RecoveryError('Source containers do not have trustworthy immutable Docker identities.')
        return result

    def wait_for_scan_process(self, containers, project_id, scan_id, timeout):
        result = self.commands.run(self.commands.docker + ['exec', containers['api'], 'python', '-c',
                                   SCAN_PROCESS_WATCHER, str(project_id), str(scan_id), str(max(0, timeout))],
                                   'Observe this scan Garak subprocess', capture=True, timeout=max(1, timeout) + 5)
        try:
            witness = json.loads(result.stdout)
            if type(witness['observed']) is not bool:
                raise ValueError
            if witness['observed'] and (str(witness['project_id']) != str(project_id) or
                    UUID(witness['scan_id']) != scan_id or type(witness['process_id']) is not int or witness['process_id'] <= 0):
                raise ValueError
            return witness
        except (ValueError, KeyError, TypeError, AttributeError):
            raise RecoveryError('Could not verify a subprocess belonging to this scan.') from None

    def stop_database(self, containers=None):
        # Immutable IDs were checked before launch; do no Compose discovery in the outage window.
        containers = containers if containers is not None else self.prepare_outage()
        self.commands.run(self.commands.docker + ['stop', containers['db']],
                          'Temporarily stop this VM database', capture=True, timeout=60)
        result = self.commands.metadata(['inspect', containers['db']], 'Verify actual database outage')
        if (len(result) != 1 or result[0].get('Id') != containers['db'] or
                result[0].get('State', {}).get('Running') is not False or
                result[0].get('State', {}).get('Status') != 'exited'):
            raise RecoveryError('Database outage was not confirmed; this test cannot claim failed-save recovery.')
        return {'container_id': containers['db'], 'finished_at': result[0]['State'].get('FinishedAt'),
                'verified_at': datetime.now(timezone.utc).isoformat()}

    def restore_database(self):
        self.owned_services()
        self.commands.dc(['up', '-d', '--no-deps', '--pull', 'never', 'db'],
                         'Restore this VM database', capture=True, timeout=60)
        self.wait_healthy('Database/API health did not recover.')

    def wait_healthy(self, message):
        deadline = monotonic() + 30
        while monotonic() < deadline:
            try:
                self.owned_services(healthy=True)
                if self.request('GET', '/api/health').get('database') == 'connected':
                    return
            except (RecoveryError, setup.SetupError):
                pass
            sleep(0.5)
        raise RecoveryError(message + ' Review service state from the original VM checkout.')

    def restart_api(self):
        self.owned_services(healthy=True)
        self.commands.dc(['restart', 'api'], 'Restart the owned VM API once', capture=True, timeout=60)
        self.wait_healthy('API health did not recover after restart.')

    def scan_inventory(self):
        self.owned_services()
        program = """
import json, pathlib
from uuid import UUID
result = []
for path in pathlib.Path('/results').iterdir():
    try:
        identifier = UUID(path.name)
    except ValueError:
        continue
    assert not path.is_symlink()
    if path.is_dir():
        result.append(str(identifier))
print(json.dumps(sorted(result)))
"""
        result = self.commands.dc(['exec', '-T', 'api', 'python', '-c', program],
                                  'Read retained scan inventory', capture=True, timeout=30)
        return json.loads(result.stdout)


class Evidence:
    def __init__(self, runtime, action, project_id=None, identifier=None, *, root=ROOT):
        self.runtime = runtime
        parent = (runtime.root if runtime is not None else Path(root)) / 'VM'
        if parent.is_symlink():
            raise RecoveryError('The VM directory must not be a symbolic link.')
        for component in ('evidence', 'recovery'):
            parent /= component
            if parent.is_symlink():
                raise RecoveryError('Recovery evidence directories must not be symbolic links.')
            parent.mkdir(mode=0o700, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        self.path = parent / (stamp + '-' + uuid4().hex[:8])
        self.path.mkdir(mode=0o700)
        self.data = {'action': action, 'project_id': str(project_id) if project_id is not None else None,
                     'requested_id': str(identifier) if identifier is not None else None,
                     'installation': runtime.values['COMPOSE_PROJECT_NAME'] if runtime else None, 'events': []}
        self.event('started')

    def event(self, name, **values):
        self.data['events'].append({'event': name, 'at': datetime.now(timezone.utc).isoformat(), **values})
        self.write()
        if name in {'scan_submitted', 'database_stop_requested', 'failed_save_observed',
                    'database_stopped', 'database_restored', 'database_restore_failed', 'retry_verified'}:
            print('Recovery: ' + name.replace('_', ' ') + '.', flush=True)

    def write(self):
        descriptor, temporary = tempfile.mkstemp(prefix='.summary-', dir=self.path)
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                os.chmod(temporary, 0o600)
                json.dump(self.runtime.redact(self.data) if self.runtime else self.data, stream, indent=2)
            os.replace(temporary, self.path / 'summary.json')
        finally:
            Path(temporary).unlink(missing_ok=True)
