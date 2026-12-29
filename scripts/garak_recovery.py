"""Unattended paired backup and isolated Garak restoration test.

Run without arguments on an idle isolated VM with prepared local images.
The successful restored API stays at http://127.0.0.1:18059/svelte.
The next invocation removes only this installation's owned disposable deployment.
"""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from time import monotonic, sleep
from urllib.parse import quote
from uuid import UUID, uuid4

if __package__:
    from .garak_recovery_common import ROOT, ApiError, Evidence, RecoveryError, VmRuntime, setup
    from .garak_save_recovery import finish_cleanup, interrupted, publication, require_idle
else:
    from garak_recovery_common import ROOT, ApiError, Evidence, RecoveryError, VmRuntime, setup
    from garak_save_recovery import finish_cleanup, interrupted, publication, require_idle


OWNER = 'org.promptstrike.garak-recovery.installation'
RUN = 'org.promptstrike.garak-recovery.run'
ROLE = 'org.promptstrike.garak-recovery.role'
PORT = 18059
MUTABLE = {'scan.publication.json', 'scan.publication-manifest.json'}
FIELDS = ('assessment_id', 'project_id', 'attack_id', 'llm_id', 'utilized_prompt',
          'assessment_output', 'attack_success', 'severity', 'execution_status', 'tool_result')
ERRORS = (RecoveryError, setup.SetupError, OSError, ValueError, KeyError, TypeError)

# Runs in the existing application image; the host needs no database packages.
SNAPSHOT = r'''
from hashlib import sha256
import json, os, pathlib, stat
from uuid import UUID
import psycopg
root = pathlib.Path('/results')
artifacts, scans = {}, []
for path in [root, *sorted(root.rglob('*'))]:
    meta = path.lstat()
    if not (stat.S_ISDIR(meta.st_mode) or stat.S_ISREG(meta.st_mode)):
        raise RuntimeError('Artifact links and special files are not supported')
    digest = None
    if path.is_file():
        digest = sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        digest = digest.hexdigest()
    artifacts[path.relative_to(root).as_posix()] = {
        'uid': meta.st_uid, 'gid': meta.st_gid, 'mode': stat.S_IMODE(meta.st_mode), 'sha256': digest}
for folder in sorted(root.iterdir()):
    if not folder.is_dir():
        continue
    try:
        sid = UUID(folder.name)
        assert folder.name == sid.hex
        run = json.loads((folder / 'status.json').read_text())
        assert UUID(run['scan_id']) == sid
        pid = int(run['project_id'])
        assert 0 < pid <= 9223372036854775807
        UUID(run['attack_id']); UUID(run['target_id'])
        scans.append({'scan_id': str(sid), 'project_id': str(pid),
                      'terminal': run.get('status') in {'finished', 'error', 'canceled'} and bool(run.get('finished_at'))})
    except (OSError, ValueError, KeyError, TypeError, AssertionError):
        scans.append({'scan_id': folder.name, 'unusable': True})
with psycopg.connect(os.environ['DATABASE_URL']) as connection:
    connection.execute('SET TRANSACTION READ ONLY')
    version = connection.execute('SHOW server_version_num').fetchone()[0]
    projects = [str(row[0]) for row in connection.execute('SELECT project_id FROM projects ORDER BY project_id')]
    rows = [row[0] for row in connection.execute(
        'SELECT to_jsonb(a) FROM assessment_results a ORDER BY assessment_id')]
print(json.dumps({'database_version': version, 'projects': projects,
                  'rows': rows, 'artifacts': artifacts, 'scans': scans}))
'''


def private_json(path, value):
    if path.is_symlink():
        raise RecoveryError('Private recovery metadata must not be a symbolic link.')
    descriptor, temporary = tempfile.mkstemp(prefix='.recovery-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            os.chmod(temporary, 0o600)
            json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def digest(path):
    value = sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def check_backup(path):
    manifest = path / 'backup.json'
    if path.is_symlink() or manifest.is_symlink():
        raise RecoveryError('Backup metadata is not a regular private file.')
    value = json.loads(manifest.read_text(encoding='utf-8'))
    expected = {'database.dump', 'artifacts.tar', 'baseline.json'}
    if value.get('complete') is not True or set(value.get('checksums', {})) != expected:
        raise RecoveryError('Backup is incomplete.')
    for name, checksum in value['checksums'].items():
        target = path / name
        if target.is_symlink() or not target.is_file() or target.stat().st_size == 0 or digest(target) != checksum:
            raise RecoveryError('Backup file is missing or its checksum does not match.')
    return value


def compare_existing(before, after):
    original = {row['assessment_id']: row for row in before}
    current = {row['assessment_id']: row for row in after}
    if len(current) != len(after) or len(original) != len(before) or any(current.get(key) != row for key, row in original.items()):
        raise RecoveryError('Assessment identities, evidence or verdicts changed.')


def compare_artifacts(before, after, *, publication_writes=False):
    def retained(items):
        return {name: value for name, value in items.items()
                if not publication_writes or Path(name).name not in MUTABLE}
    if retained(before) != retained(after):
        raise RecoveryError('Artifact bytes, permissions or numeric ownership changed.')


@contextmanager
def available_port(port=PORT):
    with socket.socket() as reservation:
        try:
            reservation.bind(('127.0.0.1', port))
        except OSError:
            raise RecoveryError(f'Loopback port {port} is occupied by another service; no source data was changed.') from None
        yield


@contextmanager
def recovery_lock(path):
    try:
        with setup.installation_lock(path):
            yield
    except ImportError:
        raise RecoveryError('Run this test on the prepared Linux VM; its file-lock support is required.') from None


class RecoveryRun:
    def __init__(self, source, evidence):
        self.source, self.evidence = source, evidence
        self.identity = source.values['VM_INSTALLATION_ID']
        self.run_id = uuid4().hex
        self.prefix = f'ps-garak-recovery-{self.identity}-{self.run_id}'
        self.path = evidence.path
        self.resources = []
        self.serial = 0
        self.client = None
        self.services = None
        self.private_values = []

    def redact(self, value):
        text = json.dumps(self.source.redact(value), ensure_ascii=False)
        for secret in sorted(filter(None, self.private_values), key=len, reverse=True):
            text = text.replace(json.dumps(secret, ensure_ascii=False)[1:-1], '[redacted]')
        return json.loads(text)

    def docker(self, arguments, *, check=True, timeout=90):
        return self.source.commands.run(self.source.commands.docker + list(arguments),
                                        'Recovery Docker operation', capture=True, check=check, timeout=timeout)

    def inspect(self, kind, name):
        value = self.docker([kind, 'inspect', name], check=False)
        return json.loads(value.stdout)[0] if value.returncode == 0 else None

    def labels(self, role):
        return ['--label', f'{OWNER}={self.identity}', '--label', f'{RUN}={self.run_id}',
                '--label', f'{ROLE}={role}', '--label', f'com.docker.compose.project={self.prefix}',
                '--label', f'com.docker.compose.service={role}']

    def owned(self, kind, value):
        labels = value['Config'].get('Labels', {}) if kind == 'container' else value.get('Labels', {})
        run = labels.get(RUN, '')
        role = labels.get(ROLE, '')
        name = value.get('Name', '').lstrip('/')
        project = labels.get('com.docker.compose.project')
        namespace = f'ps-garak-recovery-{self.identity}-{run}'
        if (labels.get(OWNER) != self.identity or not re.fullmatch('[0-9a-f]{32}', run) or
                not re.fullmatch(r'(database|api|data|results|network|helper[0-9]+)', role) or
                name != f'{namespace}-{role}' or
                project not in {None, self.source.values['COMPOSE_PROJECT_NAME'], namespace}):
            raise RecoveryError('Refusing to remove a foreign or ambiguously owned recovery resource.')
        return name

    def reclaim(self, *, current_only=False):
        found = []
        for kind, listing in (('container', ['ps', '-aq']), ('network', ['network', 'ls', '-q']),
                              ('volume', ['volume', 'ls', '-q'])):
            arguments = listing + ['--filter', f'label={OWNER}={self.identity}']
            if current_only:
                arguments += ['--filter', f'label={RUN}={self.run_id}']
            for identifier in self.docker(arguments).stdout.split():
                value = self.inspect(kind, identifier)
                if value is None:
                    raise RecoveryError('Recovery ownership changed during resource discovery.')
                found.append((kind, self.owned(kind, value)))
        # Validate every resource before deleting any; Docker refuses in-use foreign attachments.
        for kind, name in found:
            self.docker([kind, 'rm'] + (['--force'] if kind == 'container' else []) + [name])
        return len(found)

    def remember(self, kind, role):
        name = self.prefix + '-' + role
        self.resources.append({'kind': kind, 'name': name})
        private_json(self.path / 'deployment.json', {'installation': self.identity, 'run': self.run_id,
                                                    'resources': self.resources, 'port': PORT})
        return name

    def create(self, kind, role, *arguments):
        name = self.remember(kind, role)
        self.docker([kind, 'create', *self.labels(role), *arguments, name])
        return name

    def environment(self, name, values):
        if any('\n' in str(value) or '\r' in str(value) for value in values.values()):
            raise RecoveryError('Runtime configuration contains unsupported multiline values.')
        path = self.path / name
        self.private_values.extend(str(value) for key, value in values.items()
                                   if value and any(word in key for word in ('PASSWORD', 'TOKEN', 'SECRET', 'KEY', 'URL')))
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(''.join(f'{key}={value}\n' for key, value in values.items()))
        return path

    def helper(self, volume, network, env_file, command, *, readonly=False, user=None):
        self.serial += 1
        role = 'helper' + str(self.serial)
        name = self.remember('container', role)
        arguments = ['run', '--rm', '--pull=never', '--name', name, *self.labels(role),
                     '--network', network, '--mount', f'type=volume,source={volume},target=/results' + (',readonly' if readonly else '')]
        if env_file is not None:
            arguments += ['--env-file', str(env_file)]
        if user:
            arguments += ['--user', user]
        return arguments + [self.app_image, *command]

    def stream(self, arguments, path, *, restore=False):
        # Archives never pass through capture_output or a host-memory byte string.
        mode = 'rb' if restore else 'xb'
        with path.open(mode) as stream, tempfile.TemporaryFile() as errors:
            if not restore:
                path.chmod(0o600)
            try:
                result = subprocess.run(self.source.commands.docker + arguments, cwd=self.source.root,
                                        stdin=stream if restore else subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL if restore else stream,
                                        stderr=errors, timeout=600, check=False)
            except (OSError, subprocess.TimeoutExpired):
                raise RecoveryError('Streaming backup/restore could not finish; the backup is not complete.') from None
            if result.returncode:
                raise RecoveryError('Streaming backup/restore failed; review the retained recovery report.')

    def source_storage(self, service, destination):
        mounts = [item for item in self.services[service].get('Mounts', []) if item['Destination'] == destination]
        if len(mounts) != 1 or mounts[0]['Type'] != 'volume':
            raise RecoveryError('Expected persistent named source storage was not found.')
        volume = self.inspect('volume', mounts[0]['Name'])
        labels = (volume or {}).get('Labels') or {}
        if (labels.get(setup.INSTALL_LABEL) != self.identity or
                labels.get('com.docker.compose.project') != self.source.values['COMPOSE_PROJECT_NAME']):
            raise RecoveryError('Source storage ownership does not match this VM installation.')
        return mounts[0]['Name']

    def capture(self, volume, network, env_file):
        value = self.docker(self.helper(volume, network, env_file, ['python', '-c', SNAPSHOT], readonly=True))
        return json.loads(value.stdout)

    def prepare(self):
        self.source.preflight(allow_stopped_api=True)
        self.services = self.source.owned_services()
        self.app_image = self.services['api']['Image']
        self.db_image = self.services['db']['Image']
        for image in (self.app_image, self.db_image):
            if self.source.commands.image(image) is None:
                raise RecoveryError('Matching source image is unavailable locally; no download was attempted.')
        self.source_results = self.source_storage('api', '/results')
        self.source_storage('db', '/var/lib/postgresql')
        if self.services['api']['State'].get('Running'):
            require_idle(self.source)
        removed = self.reclaim()
        self.evidence.event('previous_disposable_deployment_reclaimed', resource_count=removed)
        with available_port():
            pass

    def backup(self):
        running = bool(self.services['api']['State'].get('Running'))
        if running:
            require_idle(self.source)
        self.evidence.event('backup_starting', source_api_was_running=running)
        try:
            if running:
                self.source.owned_services(healthy=True)
                self.docker(['stop', self.services['api']['Id']])
            baseline = self.capture(self.source_results, 'host', self.source.root / 'VM/.env.vm')
            if baseline['database_version'] != '180006':
                raise RecoveryError('This restoration test requires the existing PostgreSQL 18.6 image.')
            if any(row['execution_status'] in {'pending', 'running'} for row in baseline['rows']):
                raise RecoveryError('Known assessment work is active; stop external writers before backup.')
            private_json(self.path / 'baseline.json', baseline)
            self.stream(['exec', self.services['db']['Id'], 'sh', '-c',
                         'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner --no-acl'],
                        self.path / 'database.dump')
            self.stream(self.helper(self.source_results, 'none', None,
                                    ['tar', '--numeric-owner', '-cpf', '-', '-C', '/results', '.'],
                                    readonly=True, user='root'), self.path / 'artifacts.tar')
            after = self.capture(self.source_results, 'host', self.source.root / 'VM/.env.vm')
            if after != baseline:
                raise RecoveryError('Source evidence changed while API writers were paused; backup rejected.')
            def git(*arguments):
                if shutil.which('git') is None:
                    return None
                try:
                    value = subprocess.run(['git', *arguments], cwd=self.source.root, capture_output=True, text=True, timeout=15)
                except (OSError, subprocess.TimeoutExpired):
                    return None
                return value.stdout.strip() if value.returncode == 0 else None
            worktree = git('status', '--porcelain')
            manifest = {'complete': True, 'installation': self.identity, 'run': self.run_id,
                        'app_image': self.app_image, 'database_image': self.db_image,
                        'database_version': baseline['database_version'],
                        'source_head': git('rev-parse', 'HEAD'),
                        'dirty': None if worktree is None else bool(worktree),
                        'image_references': {name: self.services[name]['Config']['Image'] for name in ('api', 'db')},
                        'build_reference': self.source.values.get('APP_BUILD_ID'),
                        'configuration': {key: self.source.values[key] for key in
                                          ('COMPOSE_PROJECT_NAME', 'VM_INSTALLATION_ID', 'APP_PORT', 'POSTGRES_PORT')},
                        'checksums': {name: digest(self.path / name) for name in
                                      ('database.dump', 'artifacts.tar', 'baseline.json')}}
            private_json(self.path / 'backup.json', manifest)
            self.evidence.event('backup_complete', assessment_count=len(baseline['rows']))
            return baseline
        finally:
            with finish_cleanup():
                if running:
                    try:
                        self.source.owned_services()
                        self.docker(['start', self.services['api']['Id']])
                        self.source.wait_healthy('Source API did not recover after backup.')
                    except (RecoveryError, setup.SetupError, OSError) as error:
                        raise RecoveryError('Source API restoration failed; inspect the original VM installation before continuing.') from error
                self.evidence.event('source_api_state_restored', running=running)

    def wait_database(self, name):
        deadline = monotonic() + 45
        while monotonic() < deadline:
            result = self.docker(['exec', name, 'sh', '-c',
                                  'pg_isready -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'], check=False)
            if result.returncode == 0:
                return
            sleep(0.5)
        raise RecoveryError('Isolated PostgreSQL did not become ready.')

    def restore(self):
        manifest = check_backup(self.path)
        if manifest['app_image'] != self.app_image or manifest['database_image'] != self.db_image:
            raise RecoveryError('Backup images do not match the selected local images.')
        network = self.create('network', 'network')
        self.restored_results = self.create('volume', 'results')
        data = self.create('volume', 'data')
        password, token = secrets.token_hex(32), secrets.token_hex(32)
        values = self.source.values
        db_env = self.environment('database.env', {'POSTGRES_USER': values['POSTGRES_USER'],
                                                   'POSTGRES_PASSWORD': password, 'POSTGRES_DB': values['POSTGRES_DB']})
        environment = dict(item.split('=', 1) for item in self.services['api']['Config']['Env'] if '=' in item)
        environment.update(DATABASE_URL=f"postgresql://{values['POSTGRES_USER']}:{quote(password, safe='')}@database:5432/{values['POSTGRES_DB']}",
                           GARAK_OUTPUT_DIR='/results', PROMPTSTRIKE_OPERATOR_TOKEN=token,
                           PYTHONDONTWRITEBYTECODE='1')
        self.api_env = self.environment('api.env', environment)
        self.network = network
        database = self.remember('container', 'database')
        self.docker(['run', '-d', '--pull=never', '--name', database, *self.labels('database'),
                     '--network', network, '--network-alias', 'database', '--env-file', str(db_env),
                     '--mount', f'type=volume,source={data},target=/var/lib/postgresql', self.db_image])
        self.wait_database(database)
        self.stream(['exec', '-i', database, 'sh', '-c',
                     'exec pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-acl --exit-on-error'],
                    self.path / 'database.dump', restore=True)
        arguments = self.helper(self.restored_results, 'none', None,
                                ['tar', '--numeric-owner', '-xpf', '-', '-C', '/results'], user='root')
        arguments.insert(1, '-i')
        self.stream(arguments, self.path / 'artifacts.tar', restore=True)
        prepare = self.helper(self.restored_results, 'none', None,
                              ['python', '/bootstrap/prepare_volumes.py'], user='root')
        prepare[1:1] = ['--mount', f'type=bind,source={self.source.root / "VM/prepare_volumes.py"},target=/bootstrap/prepare_volumes.py,readonly']
        self.docker(prepare)
        self.docker(self.helper(self.restored_results, network, self.api_env,
                               ['python', '-m', 'promptstrike.migrate']))
        self.api_name = self.remember('container', 'api')
        with available_port():
            pass
        self.docker(['run', '-d', '--pull=never', '--name', self.api_name, *self.labels('api'),
                     '--network', network, '--publish', f'127.0.0.1:{PORT}:8000', '--env-file', str(self.api_env),
                     '--mount', f'type=volume,source={self.restored_results},target=/results', self.app_image,
                     'python', '-m', 'uvicorn', 'promptstrike.garak.garak_app:app',
                     '--host', '0.0.0.0', '--port', '8000', '--workers', '1'])
        self.client = object.__new__(VmRuntime)
        self.client.base = f'http://127.0.0.1:{PORT}'
        self.client.opener = self.source.opener
        self.client.values = {'PROMPTSTRIKE_OPERATOR_TOKEN': token}
        deadline = monotonic() + 45
        while monotonic() < deadline:
            try:
                if self.client.request('GET', '/api/health').get('database') == 'connected':
                    self.evidence.event('isolated_api_healthy')
                    return
            except RecoveryError:
                pass
            sleep(0.5)
        raise RecoveryError('Isolated API did not become healthy.')

    def verify(self, baseline):
        restored = self.capture(self.restored_results, self.network, self.api_env)
        if restored != baseline:
            raise RecoveryError('Restored database/evidence does not match the original backup baseline.')
        cases, exercised = [], 0
        for scan in baseline['scans']:
            case = dict(scan, status='SKIP')
            cases.append(case)
            if scan.get('unusable'):
                case['reason'] = 'Artifacts lack trustworthy scan ownership fields.'
                continue
            pid, sid = scan['project_id'], scan['scan_id']
            path = f'/api/projects/{pid}/garak/scans/{sid}/publication'
            if not scan['terminal']:
                for method, suffix in (('GET', ''), ('POST', '/retry')):
                    try:
                        self.client.request(method, path + suffix, {} if method == 'POST' else None,
                                            authenticated=method == 'POST')
                    except ApiError as error:
                        if error.status == 409 and 'scan_not_terminal' in str(error):
                            continue
                        raise
                    raise RecoveryError('Interrupted scan was accepted for publication recovery.')
                case.update(status='PASS', interrupted_rejected=True)
                continue
            state = publication(self.client.request('GET', path)['publication'])
            if state['state'] != 'saved' and not state['retryable']:
                case['reason'] = 'Terminal publication is not eligible for retry.'
                continue
            first = self.client.request('POST', path + '/retry', {}, authenticated=True)
            saved = publication(first['publication'])
            if saved['state'] != 'saved' or saved['saved_count'] == 0:
                raise RecoveryError('Publication retry did not save eligible evidence.')
            after_first = self.capture(self.restored_results, self.network, self.api_env)
            second = self.client.request('POST', path + '/retry', {}, authenticated=True)
            after_second = self.capture(self.restored_results, self.network, self.api_env)
            if first != second or after_first != after_second:
                raise RecoveryError('Repeated publication changed IDs, evidence, verdicts or artifacts.')
            compare_existing(baseline['rows'], after_second['rows'])
            compare_artifacts(baseline['artifacts'], after_second['artifacts'], publication_writes=True)
            rows = [row for row in after_second['rows'] if (row.get('tool_result') or {}).get('tool') == 'garak'
                    and (row.get('tool_result') or {}).get('scan_id') == sid]
            if {row['assessment_id'] for row in rows} != set(saved['assessment_ids']) or len(rows) != saved['saved_count']:
                raise RecoveryError('Publication IDs/counts do not match shared assessments.')
            case.update(status='PASS', assessment_ids=saved['assessment_ids'], saved_count=saved['saved_count'])
            exercised += 1
        final = self.capture(self.restored_results, self.network, self.api_env)
        compare_existing(baseline['rows'], final['rows'])
        compare_artifacts(baseline['artifacts'], final['artifacts'], publication_writes=True)
        if final['scans'] != baseline['scans']:
            raise RecoveryError('Restoration started new inference or changed scan identities.')
        for pid in baseline['projects']:
            rows = self.client.request('GET', f'/api/projects/{pid}/assessments')
            expected = [row for row in final['rows'] if str(row['project_id']) == pid]
            def selected(items):
                return sorted([{key: str(row[key]) if key in {'project_id', 'assessment_id', 'attack_id', 'llm_id'}
                                else row.get(key) for key in FIELDS} for row in items], key=lambda row: row['assessment_id'])
            if selected(rows) != selected(expected):
                raise RecoveryError('Saved evidence is not available through the shared Assessments API.')
            results = self.client.request('GET', f'/api/projects/{pid}/results')
            if selected(results['assessments']) != selected(expected):
                raise RecoveryError('Saved evidence is not available through the shared Results API.')
            if self.client.request('GET', f'/api/projects/{pid}/garak/scans?limit=100&offset=0')['items']:
                raise RecoveryError('Unexpected inference appeared in the restored API history.')
        status = 'PASS' if exercised and baseline['rows'] else 'SKIP'
        self.evidence.data['verification'] = {'status': status, 'cases': cases, 'retried_scans': exercised,
                                               'preserved_assessments': len(baseline['rows']), 'new_inference': False}
        self.evidence.event('verification_complete')
        return status

    def execute(self):
        self.prepare()
        success = False
        self.evidence.data['phases'] = []
        try:
            baseline = None
            for name in ('backup', 'restore', 'verify'):
                phase = {'name': name, 'status': 'FAIL'}
                self.evidence.data['phases'].append(phase)
                self.evidence.event('phase_started', phase=name)
                if name == 'backup':
                    baseline = self.backup()
                elif name == 'restore':
                    self.restore()
                else:
                    status = self.verify(baseline)
                phase['status'] = status if name == 'verify' else 'PASS'
                self.evidence.event('phase_completed', phase=name, status=phase['status'])
                print(f'{phase["status"]}: {name}.', flush=True)
            success = status == 'PASS'
            return status
        finally:
            if not success:
                pending_exception = sys.exc_info()[0] is not None
                with finish_cleanup():
                    try:
                        diagnostics = []
                        for item in self.resources:
                            if item['kind'] != 'container':
                                continue
                            value = self.inspect('container', item['name'])
                            if value is not None:
                                self.owned('container', value)
                                logs = self.docker(['logs', '--tail', '80', item['name']], check=False)
                                diagnostics.append({'name': item['name'], 'state': value.get('State'),
                                                    'log_tail': logs.stdout + logs.stderr})
                        private_json(self.path / 'diagnostics.json', self.redact(diagnostics))
                    except ERRORS:
                        self.evidence.event('diagnostics_unavailable')
                    try:
                        self.reclaim(current_only=True)
                    except ERRORS:
                        self.evidence.event('cleanup_failed', message='Owned disposable resources could not all be removed; source storage was not selected for cleanup.')
                        if not pending_exception:
                            raise


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments:
        print(__doc__)
        return 0 if arguments in (['--help'], ['-h']) else 2
    source = evidence = None
    previous = {signum: signal.signal(signum, interrupted) for signum in (signal.SIGINT, signal.SIGTERM)}
    try:
        evidence = Evidence(None, 'paired_restoration_recoverability', root=ROOT)
        print(f'Recovery report: {evidence.path / "summary.json"}', flush=True)
        source = VmRuntime()
        evidence.runtime = source
        with recovery_lock(evidence.path.parent / '.restoration-test.lock'):
            runner = RecoveryRun(source, evidence)
            status = runner.execute()
        evidence.data['status'] = status
        evidence.data['url'] = f'http://127.0.0.1:{PORT}/svelte' if status == 'PASS' else None
        if status == 'SKIP':
            evidence.data['reason'] = 'Not exercised: no eligible saved Garak evidence was verified through retry.'
        evidence.event('completed')
        print(status + ': paired backup, isolated restoration and evidence verification.')
        if status == 'PASS':
            print(f'Restored API: http://127.0.0.1:{PORT}/svelte (Results review; model connectivity is not tested).')
            print('The next invocation reclaims this owned disposable deployment; backups and reports remain.')
        return 0 if status == 'PASS' else 2
    except (RecoveryError, setup.SetupError, OSError, ValueError, KeyError, TypeError, KeyboardInterrupt) as error:
        message = 'Interrupted; inspect the source service state and recovery report.' if isinstance(error, KeyboardInterrupt) else str(error)
        message = source.redact(message) if source else 'Could not read private VM configuration; review setup.'
        if evidence:
            evidence.data['status'] = 'FAIL'
            try:
                evidence.event('failed', message=message)
            except OSError:
                print('Could not update recovery report; inspect the last recorded event.')
        print('FAIL: ' + message)
        return 130 if isinstance(error, KeyboardInterrupt) else 1
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


if __name__ == '__main__':
    raise SystemExit(main())
