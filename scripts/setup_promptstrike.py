"""Install VM dependencies and prepare images; start the app separately with Compose."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
from urllib.parse import quote, unquote, urlsplit
from urllib.request import ProxyHandler, build_opener, urlopen
from uuid import UUID


MODEL = 'smollm2:135m'
DB_IMAGE = 'postgres:18.6-alpine'
PYTHON_VERSION = '3.14.7'
DOCKER_VERSION = '29.7.2'
DOCKER_PACKAGE_VERSION = '5:' + DOCKER_VERSION + '-1~debian.13~trixie'
INSTALL_LABEL = 'org.promptstrike.vm.installation'
BUILD_LABEL = 'org.promptstrike.vm.build'
CONFIG_KEYS = {
    'COMPOSE_PROJECT_NAME', 'VM_INSTALLATION_ID', 'POSTGRES_USER', 'POSTGRES_PASSWORD',
    'POSTGRES_DB', 'POSTGRES_PORT', 'APP_PORT', 'APP_IMAGE', 'APP_BUILD_ID', 'DATABASE_URL',
    'PROMPTSTRIKE_OPERATOR_TOKEN', 'PYRIT_ACTIVE_LLM_ID',
}
OPTIONAL_CONFIG_KEYS = {'VM_INSTALLATION_ID', 'APP_BUILD_ID',
                        'PROMPTSTRIKE_OPERATOR_TOKEN', 'PYRIT_ACTIVE_LLM_ID'}
GENERATED_DIRS = {'.git', '__pycache__', 'node_modules', '.svelte-kit', 'build'}


class SetupError(RuntimeError):
    pass


def warn_version(component, actual, expected, requirement, log):
    if actual != expected:
        log(f'WARNING: {component} version {actual or "unknown"} differs from '
            f'SRS {requirement} ({expected}); continuing with the installed runtime.')


def build_inputs(root):
    paths = [root / name for name in ('Dockerfile', '.dockerignore', 'requirements.txt', 'schema.sql',
                                     'VM/compose.yml', 'VM/prepare_volumes.py', 'scripts/setup_promptstrike.py')]
    for name in ('src', 'backend', 'frontend-sveltekit'):
        for path in (root / name).rglob('*'):
            relative = path.relative_to(root)
            if any(part in GENERATED_DIRS for part in relative.parts):
                continue
            if path.name.startswith('.env') and path.name != '.env.example':
                continue
            if path.is_file():
                paths.append(path)
    return sorted(paths)


def source_fingerprint(root):
    digest = hashlib.sha256()
    for path in build_inputs(root):
        if path.is_symlink():
            raise SetupError('Build inputs must be regular files, not symbolic links.')
        digest.update(path.relative_to(root).as_posix().encode() + b'\0')
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def installation_id(root):
    return hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:16]


def read_config(path, root):
    if path.is_symlink():
        raise SetupError('The private VM environment must not be a symbolic link.')
    values = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, separator, value = line.partition('=')
        if not separator or key not in CONFIG_KEYS or key in values or value != value.strip():
            raise SetupError('Private VM configuration has unknown, duplicate or malformed fields.')
        values[key] = value
    required = CONFIG_KEYS - OPTIONAL_CONFIG_KEYS
    if not required <= values.keys():
        raise SetupError('Private VM configuration is incomplete; recover it rather than regenerating it.')
    for key, pattern in [('COMPOSE_PROJECT_NAME', r'[a-z0-9][a-z0-9_-]*'),
                         ('POSTGRES_USER', r'[a-z_][a-z0-9_]{0,62}'),
                         ('POSTGRES_DB', r'[a-z_][a-z0-9_]{0,62}')]:
        if not re.fullmatch(pattern, values[key]):
            raise SetupError(f'Invalid {key} in private VM configuration.')
    password = values['POSTGRES_PASSWORD']
    if not re.fullmatch(r'[A-Za-z0-9._~-]{24,128}', password) or password.startswith(('replace-', 'change-')):
        raise SetupError('Use a private 24-128 character environment-safe database password; generated values are hex.')
    if any(not re.fullmatch('[0-9]{4,5}', values[key]) for key in ('POSTGRES_PORT', 'APP_PORT')):
        raise SetupError('VM ports must be decimal port numbers.')
    try:
        ports = [int(values[key]) for key in ('POSTGRES_PORT', 'APP_PORT')]
        parsed = urlsplit(values['DATABASE_URL'])
        matches = (parsed.scheme == 'postgresql' and parsed.hostname == '127.0.0.1'
                   and parsed.port == ports[0] and unquote(parsed.username or '') == values['POSTGRES_USER']
                   and unquote(parsed.password or '') == password
                   and unquote(parsed.path) == '/' + values['POSTGRES_DB']
                   and not parsed.query and not parsed.fragment)
    except ValueError:
        raise SetupError('Invalid database URL or ports in VM configuration.') from None
    if not all(1024 <= port <= 65535 for port in ports) or len(set(ports + [11434])) != 3 or not matches:
        raise SetupError('VM ports or database URL do not match the private configuration.')
    if values.get('VM_INSTALLATION_ID', installation_id(root)) != installation_id(root):
        raise SetupError('This environment belongs to another installation path; review it before moving data.')
    token = values.get('PROMPTSTRIKE_OPERATOR_TOKEN', '')
    if token and not re.fullmatch(r'[A-Za-z0-9._~-]{16,128}', token):
        raise SetupError('Use a private 16-128 character environment-safe operator token.')
    if values.get('PYRIT_ACTIVE_LLM_ID'):
        try:
            UUID(values['PYRIT_ACTIVE_LLM_ID'])
        except ValueError:
            raise SetupError('The approved PyRIT LLM ID must be a UUID.') from None
    return values


def new_config(root):
    password = secrets.token_hex(32)
    return {
        'COMPOSE_PROJECT_NAME': 'promptstrike-vm-' + secrets.token_hex(4),
        'VM_INSTALLATION_ID': installation_id(root), 'POSTGRES_USER': 'promptstrike_vm',
        'POSTGRES_PASSWORD': password, 'POSTGRES_DB': 'promptstrike_vm',
        'POSTGRES_PORT': '15439', 'APP_PORT': '18049',
        'PROMPTSTRIKE_OPERATOR_TOKEN': secrets.token_hex(32), 'PYRIT_ACTIVE_LLM_ID': '',
        'DATABASE_URL': f'postgresql://promptstrike_vm:{quote(password, safe="")}@127.0.0.1:15439/promptstrike_vm',
    }


def save_config(path, values):
    content = ''.join(f'{key}={value}\n' for key, value in values.items())
    if path.is_symlink():
        raise SetupError('The private VM environment must not be a symbolic link.')
    if path.exists() and path.read_text(encoding='utf-8') == content:
        path.chmod(0o600)
        return
    descriptor, temporary = tempfile.mkstemp(prefix='.env.vm-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as stream:
            os.chmod(temporary, 0o600)
            stream.write(content)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


@contextmanager
def installation_lock(path):
    import fcntl

    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SetupError('Another setup is running for this installation.') from None
        yield
    finally:
        os.close(descriptor)


class Commands:
    def __init__(self, root, log):
        self.root, self.log = root, log
        self.values = {}
        self.docker = ['sudo', 'docker', '--host', 'unix:///var/run/docker.sock']

    def run(self, arguments, label, *, capture=False, check=True, timeout=1800):
        self.log(label)
        environment = {key: value for key, value in os.environ.items()
                       if key not in CONFIG_KEYS and not key.startswith(('COMPOSE_', 'DOCKER_'))}
        environment.update(self.values)
        try:
            result = subprocess.run(arguments, cwd=self.root, env=environment, text=True,
                                    capture_output=capture, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise SetupError(f'{label} could not finish; review the setup log and local service state.') from None
        if check and result.returncode:
            raise SetupError(f'{label} failed (exit {result.returncode}); no data was reset.')
        return result

    def dc(self, arguments, label, **options):
        return self.run(self.docker + ['compose', '--project-directory', str(self.root / 'VM'),
                        '--env-file', str(self.root / 'VM/.env.vm'),
                        '--file', str(self.root / 'VM/compose.yml')] + arguments, label, **options)

    def metadata(self, arguments, label):
        result = self.run(self.docker + arguments, label, capture=True, timeout=30)
        try:
            return json.loads(result.stdout)
        except ValueError:
            raise SetupError(f'{label} returned invalid Docker metadata.') from None

    def image(self, name):
        result = self.run(self.docker + ['image', 'inspect', name], 'Inspect local image',
                          capture=True, check=False, timeout=30)
        if result.returncode:
            return None
        try:
            return json.loads(result.stdout)[0]
        except (ValueError, IndexError):
            raise SetupError('Image inspection returned invalid metadata.') from None


def install_docker(commands):
    conflicting = ['docker.io', 'docker-compose', 'docker-compose-v2', 'docker-doc',
                   'docker-buildx', 'podman-docker', 'containerd', 'runc']
    for package in conflicting:
        result = commands.run(['dpkg-query', '-W', '-f=${db:Status-Status}', package],
                              'Inspect existing Docker packages', capture=True, check=False, timeout=15)
        if result.stdout.strip() == 'installed':
            raise SetupError('An existing Docker package needs manual review; no package was removed.')
    repository = Path('/etc/apt/sources.list.d/promptstrike-docker.sources')
    key = Path('/etc/apt/keyrings/promptstrike-docker.asc')
    source = ('Types: deb\nURIs: https://download.docker.com/linux/debian\nSuites: trixie\n'
              'Components: stable\nArchitectures: amd64\nSigned-By: ' + str(key) + '\n')
    if repository.is_symlink() or key.is_symlink():
        raise SetupError('Existing Docker repository paths need manual review.')
    if repository.exists() and repository.read_text().strip() != source.strip():
        raise SetupError('An unexpected Docker repository file was preserved; review its configuration.')
    commands.run(['sudo', 'apt-get', 'update'], 'Update package metadata')
    commands.run(['sudo', 'apt-get', 'install', '--no-upgrade', '-y', 'ca-certificates'],
                 'Ensure repository certificates')
    commands.run(['sudo', 'install', '-m', '0755', '-d', '/etc/apt/keyrings'], 'Prepare Docker key directory')
    with tempfile.TemporaryDirectory(prefix='docker-repo-', dir=commands.root / 'VM/evidence') as temporary:
        folder = Path(temporary)
        if not key.exists():
            with urlopen('https://download.docker.com/linux/debian/gpg', timeout=30) as response:
                data = response.read()
            if b'BEGIN PGP PUBLIC KEY BLOCK' not in data:
                raise SetupError('Docker repository key download was invalid.')
            (folder / 'docker.asc').write_bytes(data)
            commands.run(['sudo', 'install', '-m', '0644', str(folder / 'docker.asc'), str(key)],
                         'Install official Docker repository key')
        if not repository.exists():
            (folder / 'docker.sources').write_text(source, encoding='utf-8')
            commands.run(['sudo', 'install', '-m', '0644', str(folder / 'docker.sources'), str(repository)],
                         'Configure official Docker Debian trixie repository')
    commands.run(['sudo', 'apt-get', 'update'], 'Read Docker package metadata')
    commands.run(['sudo', 'apt-get', 'install', '--no-upgrade', '-y',
                  'docker-ce=' + DOCKER_PACKAGE_VERSION, 'docker-ce-cli=' + DOCKER_PACKAGE_VERSION,
                  'containerd.io', 'docker-buildx-plugin', 'docker-compose-plugin'],
                 'Install Docker ' + DOCKER_VERSION + ' and missing supporting tools')
    commands.run(['sudo', 'systemctl', 'enable', '--now', 'docker'], 'Enable local Docker service')


def check_docker_client(commands):
    version = commands.run(commands.docker + ['--version'], 'Check Docker CLI version', capture=True, timeout=20)
    match = re.match(r'Docker version ([^,\s]+),', version.stdout.strip())
    warn_version('Docker CLI', match.group(1) if match else None, DOCKER_VERSION, '3.2.5.3', commands.log)


def check_docker_engine(commands):
    info = commands.run(commands.docker + ['info', '--format', '{{.OSType}}'],
                        'Check local Docker engine', capture=True, check=False, timeout=20)
    if info.returncode:
        commands.run(['sudo', 'systemctl', 'start', 'docker'], 'Start local Docker service', timeout=120)
        info = commands.run(commands.docker + ['info', '--format', '{{.OSType}}'],
                            'Check started Docker engine', capture=True, timeout=20)
    if info.stdout.strip() != 'linux':
        raise SetupError('A local Linux Docker engine is required.')
    engine = commands.run(commands.docker + ['version', '--format', '{{.Server.Version}}'],
                          'Check Docker engine version', capture=True, timeout=20)
    warn_version('Docker Engine', engine.stdout.strip(), DOCKER_VERSION, '3.2.5.3', commands.log)


def ensure_docker(commands):
    if shutil.which('sudo') is None:
        raise SetupError('The customer Kali user needs sudo access.')
    commands.run(['sudo', '-v'], 'Authorize local Docker operations')
    present = shutil.which('docker') is not None
    if present:
        check_docker_client(commands)
        check_docker_engine(commands)
    version = commands.run(commands.docker + ['compose', 'version', '--short'],
                           'Check Compose', capture=True, check=False, timeout=20) if present else None
    if version is None or version.returncode:
        install_docker(commands)
        check_docker_client(commands)
        check_docker_engine(commands)
        version = commands.run(commands.docker + ['compose', 'version', '--short'],
                               'Check installed Compose', capture=True, timeout=20)
    match = re.match(r'v?(\d+)\.(\d+)', version.stdout.strip())
    if not match or tuple(map(int, match.groups())) < (2, 20):
        raise SetupError('Docker Compose 2.20 or newer is required; the installed version was not upgraded.')


def local_json(url):
    with build_opener(ProxyHandler({})).open(url, timeout=10) as response:
        return json.load(response)


def ensure_model(commands):
    if shutil.which('ollama') is None:
        raise SetupError('Ollama is missing from this OVA; review the customer baseline before replacing it.')
    try:
        payload = local_json('http://127.0.0.1:11434/api/tags')
    except (OSError, ValueError):
        commands.run(['sudo', 'systemctl', 'start', 'ollama'], 'Start existing Ollama service', timeout=120)
        payload = local_json('http://127.0.0.1:11434/api/tags')
    def available(payload):
        if not isinstance(payload, dict) or not isinstance(payload.get('models'), list):
            raise SetupError('The local Ollama model list is invalid.')
        return MODEL in {item.get('name') for item in payload['models'] if isinstance(item, dict)}

    if not available(payload):
        commands.run(['ollama', 'pull', MODEL], 'Prepare missing local model')
        payload = local_json('http://127.0.0.1:11434/api/tags')
        if not available(payload):
            raise SetupError('The required local model is still unavailable.')


def orphaned_data(commands, identity):
    for label in (f'{INSTALL_LABEL}={identity}', 'com.docker.compose.project=promptstrike-vm'):
        result = commands.run(commands.docker + ['volume', 'ls', '-q', '--filter', 'label=' + label],
                              'Check existing installation volumes', capture=True, timeout=30)
        if result.stdout.strip():
            raise SetupError('VM volumes exist without their private environment; recover the original configuration.')


def _owned_recovery_container(container, installation):
    labels = container.get('Config', {}).get('Labels') or {}
    run = labels.get('org.promptstrike.garak-recovery.run', '')
    role = labels.get('org.promptstrike.garak-recovery.role', '')
    name = container.get('Name', '')
    return (
        labels.get('org.promptstrike.garak-recovery.installation') == installation
        and labels.get(INSTALL_LABEL, installation) == installation
        and isinstance(run, str) and re.fullmatch('[0-9a-f]{32}', run) is not None
        and isinstance(role, str) and re.fullmatch(r'(database|api|helper[1-9][0-9]*)', role) is not None
        and isinstance(name, str)
        and name.lstrip('/') == f'ps-garak-recovery-{installation}-{run}-{role}'
    )


def owned_containers(commands):
    project = commands.values['COMPOSE_PROJECT_NAME']
    result = commands.run(commands.docker + ['ps', '-aq', '--filter',
                          'label=com.docker.compose.project=' + project],
                          'Inspect existing installation', capture=True, timeout=30)
    ids = result.stdout.split()
    containers = commands.metadata(['inspect'] + ids, 'Read installation ownership') if ids else []
    owned = []
    for container in containers:
        # Older recovery containers inherited the source image's Compose labels.
        if _owned_recovery_container(container, commands.values['VM_INSTALLATION_ID']):
            continue
        labels = container.get('Config', {}).get('Labels') or {}
        if (labels.get('com.docker.compose.service') not in {'api', 'db', 'prepare'}
                or labels.get(INSTALL_LABEL, 'manual') not in {'manual', commands.values['VM_INSTALLATION_ID']}
                or labels.get('com.docker.compose.project.working_dir') != str(commands.root / 'VM')):
            raise SetupError('This Compose project belongs to another setup; no containers were changed.')
        owned.append(container)
    return owned


def check_ports(values, containers):
    for service, key in [('db', 'POSTGRES_PORT'), ('api', 'APP_PORT')]:
        port = int(values[key])
        with socket.socket() as listener:
            # A recently stopped API can leave TIME_WAIT sockets on this port.
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                listener.bind(('127.0.0.1', port))
                continue
            except OSError:
                pass
        owned = False
        for container in containers:
            labels = container.get('Config', {}).get('Labels') or {}
            state = container.get('State', {})
            if (labels.get('com.docker.compose.service') != service or not state.get('Running')
                    or state.get('Health', {}).get('Status') != 'healthy'):
                continue
            if service == 'db':
                bindings = container.get('NetworkSettings', {}).get('Ports', {}).get('5432/tcp') or []
                owned = any(item.get('HostIp') == '127.0.0.1' and item.get('HostPort') == str(port)
                            for item in bindings)
            else:
                command = ' '.join(container.get('Config', {}).get('Cmd') or [])
                # An owned running container may predate the Garak package move.
                entrypoints = ('promptstrike.garak.garak_app:app', 'backend.garak.garak_app:app',
                               'backend.garak_app:app')
                owned = (container.get('HostConfig', {}).get('NetworkMode') == 'host'
                         and any(entrypoint in command.split() for entrypoint in entrypoints)
                         and f'--host 127.0.0.1 --port {port} ' in command)
            if owned:
                break
        if not owned:
            raise SetupError(f'Port {port} is occupied without a matching healthy VM service; inspect it before retrying.')


def valid_image(metadata, fingerprint=None):
    if metadata.get('Os') != 'linux' or metadata.get('Architecture') != 'amd64':
        raise SetupError('An existing image has the wrong platform; no image was replaced.')
    if fingerprint and (metadata.get('Config', {}).get('Labels') or {}).get(BUILD_LABEL) != fingerprint:
        raise SetupError('An existing app image has mismatched build identity; review it before rebuilding.')


def ensure_images(commands, fingerprint):
    app = commands.values['APP_IMAGE']
    images = {name: commands.image(name) for name in (DB_IMAGE, app)}
    for name, metadata in images.items():
        if metadata:
            valid_image(metadata, fingerprint if name == app else None)
    missing = [name for name, metadata in images.items() if metadata is None]
    if images[DB_IMAGE] is None:
        commands.dc(['pull', 'db'], 'Prepare PostgreSQL image')
    if images[app] is None:
        commands.dc(['build', 'api'], 'Build the application image')
    for name in missing:
        images[name] = commands.image(name)
        if images[name] is None:
            raise SetupError('Image preparation did not produce the required local image.')
        valid_image(images[name], fingerprint if name == app else None)
    return {name: metadata['Id'] for name, metadata in images.items()}


def setup(commands):
    root = commands.root
    commands.log('Using the local repository checkout.')
    ensure_docker(commands)
    ensure_model(commands)
    fingerprint = source_fingerprint(root)
    environment = root / 'VM/.env.vm'
    if environment.exists() or environment.is_symlink():
        values = read_config(environment, root)
    else:
        orphaned_data(commands, installation_id(root))
        values = new_config(root)
    if not values.get('PROMPTSTRIKE_OPERATOR_TOKEN'):
        values['PROMPTSTRIKE_OPERATOR_TOKEN'] = secrets.token_hex(32)
    values.setdefault('PYRIT_ACTIVE_LLM_ID', '')
    values.update(VM_INSTALLATION_ID=installation_id(root), APP_BUILD_ID=fingerprint,
                  APP_IMAGE='promptstrike-vm:' + fingerprint[:20])
    commands.values = values
    check_ports(values, owned_containers(commands))
    save_config(environment, values)
    commands.dc(['config', '--quiet'], 'Validate private VM configuration', capture=True)
    images = ensure_images(commands, fingerprint)
    probe = ("import json, platform; "
             "from promptstrike.garak.garak_app import app; "
             "from promptstrike.promptfoo_interfacer import PromptfooInterfacer; "
             "from promptstrike.promptfoo.promptfoo_service import PromptfooService; "
             "from promptstrike.garak.garak_service import GarakService; "
             "service = GarakService.from_environment('/results'); "
             "service.verify_runtime(); "
             "print(json.dumps({'python_version': platform.python_version(), 'garak_python': service.python_executable, "
             "'generator': service.generator_type, "
             "'num_thread': service.ollama_num_threads}))")
    checked = commands.dc(['run', '--rm', '--no-deps', '-T', '--entrypoint', 'python', 'api', '-c', probe],
                          'Verify application and selected Garak interpreter', capture=True, timeout=180)
    try:
        runtime = json.loads(checked.stdout.splitlines()[-1])
        garak_python = runtime['garak_python']
        if garak_python != '/opt/garak/bin/python':
            raise ValueError()
    except (ValueError, IndexError, KeyError, TypeError):
        raise SetupError('The image dependency check returned invalid output.') from None
    warn_version('Application Python', runtime.get('python_version'), PYTHON_VERSION, '3.2.5.4', commands.log)
    scanner_probe = ("import json, platform, sys; from importlib import import_module; "
                     "from importlib.metadata import version; "
                     "from promptstrike.garak.garak_service import GarakService; "
                     "assert sys.prefix == '/opt/garak' and sys.prefix != sys.base_prefix; "
                     "service = GarakService.from_environment('/results'); "
                     "module, name = service.generator_type.rsplit('.', 1); "
                     "getattr(import_module('garak.generators.' + module), name); "
                     "print(json.dumps({'python_version': platform.python_version(), 'garak_version': version('garak'), "
                     "'prefix': sys.prefix, 'generator': service.generator_type, 'num_thread': service.ollama_num_threads}))")
    checked_scanner = commands.dc(
        ['run', '--rm', '--no-deps', '-T', '--entrypoint', garak_python, 'api', '-c', scanner_probe],
        'Verify isolated Garak dependencies', capture=True, timeout=180)
    try:
        scanner_runtime = json.loads(checked_scanner.stdout.splitlines()[-1])
        garak_version = scanner_runtime['garak_version']
        generator, threads = scanner_runtime['generator'], scanner_runtime['num_thread']
        if garak_version != '0.17.0' or scanner_runtime['prefix'] != '/opt/garak':
            raise ValueError()
    except (ValueError, IndexError, KeyError, TypeError):
        raise SetupError('The isolated Garak dependency check returned invalid output.') from None
    warn_version('Garak Python', scanner_runtime.get('python_version'), PYTHON_VERSION, '3.2.5.4', commands.log)
    sdk_probe = ("import json, platform; from importlib.metadata import version; "
                 "from pyrit.executor.attack import PromptSendingAttack; "
                 "from pyrit.prompt_target import OpenAIChatTarget; "
                 "assert version('pyrit') == '1.1.0'; "
                 "print(json.dumps({'python_version': platform.python_version(), 'pyrit_version': version('pyrit')}))")
    checked_sdk = commands.dc(
        ['run', '--rm', '--no-deps', '-T', '--entrypoint', '/opt/pyrit/bin/python', 'api', '-c', sdk_probe],
        'Verify isolated PyRIT SDK dependencies', capture=True, timeout=180)
    try:
        sdk_runtime = json.loads(checked_sdk.stdout.splitlines()[-1])
        pyrit_version = sdk_runtime['pyrit_version']
        if pyrit_version != '1.1.0':
            raise ValueError()
    except (ValueError, IndexError, KeyError, TypeError):
        raise SetupError('The PyRIT dependency check returned invalid output.') from None
    warn_version('PyRIT Python', sdk_runtime.get('python_version'), PYTHON_VERSION, '3.2.5.4', commands.log)
    summary = {'installation_prepared': True, 'services_started': False,
               'python_version': runtime.get('python_version'),
               'garak_python_version': scanner_runtime.get('python_version'),
               'pyrit_python_version': sdk_runtime.get('python_version'),
               'url': 'http://127.0.0.1:' + values['APP_PORT'],
               'build_fingerprint': fingerprint, 'images': images,
               'project': values['COMPOSE_PROJECT_NAME'],
               'garak_version': garak_version, 'garak_generator': generator,
               'ollama_num_threads': threads, 'garak_installation': scanner_runtime['prefix'],
               'garak_python': garak_python,
               'pyrit_version': pyrit_version, 'pyrit_installation': '/opt/pyrit',
               'pyrit_target_configured': bool(values['PYRIT_ACTIVE_LLM_ID'])}
    commands.log('Installation prepared. Start the app from this directory:')
    commands.log('cd ' + shlex.quote(str(root)))
    commands.log('sudo docker compose --env-file VM/.env.vm -f VM/compose.yml up -d')
    commands.log('Before PyRIT execution, register and test the local model in the UI, then set its UUID as PYRIT_ACTIVE_LLM_ID in VM/.env.vm and recreate the api service.')
    return summary


def validate_host(root=None, *, log=print):
    if sys.version_info < (3, 11) or platform.system() != 'Linux' or platform.machine() not in {'x86_64', 'amd64'}:
        raise SetupError('Run Python 3.11+ inside the customer Kali amd64 guest.')
    if os.geteuid() == 0:
        raise SetupError('Run as the normal Kali user; the installer invokes sudo where needed.')
    release = dict(line.split('=', 1) for line in Path('/etc/os-release').read_text().splitlines() if '=' in line)
    if release.get('ID', '').strip('"') != 'kali':
        raise SetupError('This installer targets the customer Kali appliance.')
    warn_version('Kali Linux', release.get('VERSION_ID', '').strip('\'"'), '2026.2', '3.2.5.7', log)
    if root is None:
        return
    for name in ('Dockerfile', '.dockerignore', 'requirements.txt', 'schema.sql', 'VM/compose.yml',
                 'VM/prepare_volumes.py', 'scripts/setup_promptstrike.py', 'src/promptstrike/garak/garak_app.py',
                 'src/promptstrike/app.py', 'frontend-sveltekit/src/app.html', 'frontend-sveltekit/package.json',
                 'frontend-sveltekit/package-lock.json', 'frontend-sveltekit/.npmrc'):
        if not (root / name).is_file():
            raise SetupError('The repository checkout is incomplete: missing ' + name)
    if shutil.which('findmnt'):
        result = subprocess.run(['findmnt', '-n', '-o', 'FSTYPE', '--target', str(root)],
                                capture_output=True, text=True, timeout=10, check=False)
        if result.stdout.strip() == 'vboxsf':
            raise SetupError('Clone the repository onto the Kali local filesystem before running setup.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        script = Path(__file__).resolve()
        root = script.parents[1]
        host_warnings = []
        validate_host(root, log=host_warnings.append)
        evidence = root / 'VM/evidence'
        evidence.mkdir(mode=0o700, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + secrets.token_hex(3)
        log_path = evidence / (stamp + '.log')
        with installation_lock(root / 'VM/.setup.lock'), \
                os.fdopen(os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as stream:
            def log(message):
                print(message, flush=True)
                stream.write(message + '\n')
                stream.flush()

            for warning in host_warnings:
                log(warning)
            try:
                summary = setup(Commands(root, log))
            except (SetupError, OSError, ValueError) as error:
                log('STOP: ' + (str(error) if isinstance(error, SetupError) else 'A local prerequisite could not be checked.'))
                raise SetupError('Setup stopped; inspect the local log at ' + str(log_path)) from None
            summary_path = evidence / (stamp + '.json')
            with os.fdopen(os.open(summary_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as output:
                json.dump(summary, output, indent=2)
            log('Setup record: ' + str(summary_path))
        return 0
    except (SetupError, OSError) as error:
        print('STOP: ' + (str(error) if isinstance(error, SetupError) else 'Cannot access local setup state.'), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
