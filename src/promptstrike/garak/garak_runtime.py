"""Run the pinned CLI with selected-plugin checks and no prerequisite downloads."""
import argparse
from contextlib import redirect_stdout
from importlib.metadata import version
from importlib.util import find_spec
import json
import logging
import os
from pathlib import Path
import runpy
import socket
import sys
import tempfile
from urllib.parse import urlsplit


UNAVAILABLE = 78


def configure_http():
    """Keep credentials out of diagnostics and refuse implicit model redirects."""
    import requests
    import httpx
    from .garak_connections import KEY_ENV
    secret = os.environ.get(KEY_ENV)
    def redact(text):
        if not secret:
            return text
        return text.replace(secret, '[redacted]').replace(json.dumps(secret)[1:-1], '[redacted]')
    request = requests.sessions.Session.request
    def guarded(session, *args, **kwargs):
        kwargs['allow_redirects'] = False
        response = request(session, *args, **kwargs)
        if secret:
            response._content = response.content.replace(secret.encode(), b'[redacted]')
        return response
    requests.sessions.Session.request = guarded
    send = httpx.Client.send
    def guarded_send(client, *args, **kwargs):
        kwargs['follow_redirects'] = False
        response = send(client, *args, **kwargs)
        if secret:
            response.read()
            response._content = response.content.replace(secret.encode(), b'[redacted]')
        return response
    httpx.Client.send = guarded_send
    if secret:
        original_format = logging.Formatter.format
        logging.Formatter.format = lambda formatter, record: redact(original_format(formatter, record))
        class RedactedStream:
            def __init__(self, stream):
                self.stream = stream
            def write(self, text):
                return self.stream.write(redact(text))
            def __getattr__(self, key):
                return getattr(self.stream, key)
        sys.stdout, sys.stderr = RedactedStream(sys.stdout), RedactedStream(sys.stderr)


def enable_ollama_thread_option():
    """Bridge the thread option missing from Garak 0.17.0's native connector."""
    if version('garak') != '0.17.0':
        raise ValueError('Revalidate the Ollama thread adapter before changing Garak versions.')
    from garak.generators.ollama import OllamaGenerator
    from .garak_connections import KEY_ENV
    if os.environ.get(KEY_ENV):
        OllamaGenerator.key_env_var = KEY_ENV
    # Both native chat and generate use this map when assembling request options.
    OllamaGenerator._PARAM_MAP = OllamaGenerator._PARAM_MAP | {'num_thread': ('num_thread', int)}


class OfflinePrerequisite(BaseException):
    # Fail closed even when a plugin catches Exception to skip or retry a download.
    pass


def restrict_network(endpoint=None):
    """The scanner may reach its approved model; prerequisite checks reach nothing."""
    allowed = set()
    enabled = False
    expected_host = expected_port = None
    if endpoint:
        uri = urlsplit(endpoint)
        expected_host = uri.hostname
        expected_port = uri.port or (443 if uri.scheme == 'https' else 80)
        allowed = {(row[4][0], expected_port) for row in socket.getaddrinfo(expected_host, expected_port, type=socket.SOCK_STREAM)}

    def audit(event, arguments):
        if event in ('socket.connect', 'socket.sendto'):
            connection, address = arguments
            if connection.family in (socket.AF_INET, socket.AF_INET6) and (not enabled or (address[0], address[1]) not in allowed):
                raise OfflinePrerequisite()
        elif event == 'socket.getaddrinfo':
            host, port = arguments[:2]
            if not enabled or host != expected_host or str(port) != str(expected_port):
                raise OfflinePrerequisite()
    sys.addaudithook(audit)

    def enable_model():
        nonlocal enabled
        enabled = True
    return enable_model


def metadata():
    import garak
    from .garak_catalog import build_catalog
    if version('garak') != '0.17.0':
        raise ValueError('Unexpected scanner version.')
    # The installed wheel ships metadata. PluginCache may rebuild/import every
    # plugin, so enumeration deliberately reads that fixed metadata directly.
    value = json.loads((Path(garak.__file__).parent / 'resources/plugin_cache.json').read_text())
    for category in ('probes', 'detectors'):
        for info in value[category].values():
            info['installed_dependencies'] = {name: find_spec(name) is not None
                                               for name in info.get('extra_dependency_names', [])}
    return build_catalog(value)


def check_plugins(config):
    from garak import _config, _plugins
    _config.load_config(run_config_filename=str(config))
    stage = 'selected probe'
    try:
        for name in _config.run.spec['include']:
            stage = name
            probe = _plugins.load_plugin(name)
            detectors = [probe.primary_detector]
            if _config.plugins.extended_detectors:
                detectors.extend(probe.extended_detectors)
            for detector in dict.fromkeys(d for d in detectors if d):
                stage = 'detectors.' + detector.removeprefix('detectors.')
                instance = _plugins.load_plugin(stage)
                if getattr(instance, 'skip', False):
                    raise ValueError('Detector initialization skipped.')
    except (Exception, OfflinePrerequisite) as error:
        reason = f'missing package {error.name}' if isinstance(error, ModuleNotFoundError) else type(error).__name__
        print(f'Prerequisite unavailable for {stage} ({reason}). Prepare the selected plugin assets/dependencies offline.',
              file=sys.stderr)
        return False
    return True


def endpoint(config):
    plugins = config['plugins']
    if plugins['target_type'] == 'ollama':
        values = plugins['generators']['ollama']
        if len(values) != 1:
            raise ValueError('One authorized native connector is required.')
        return next(iter(values.values()))['host']
    if plugins['target_type'] == 'rest.RestGenerator':
        return plugins['generators']['rest']['RestGenerator']['uri']
    raise ValueError('Unsupported scanner connector.')


def observe_html(directory):
    from garak import command
    original = command.write_report_digest

    def observed(*args, **kwargs):
        state = 'failed'
        try:
            result = original(*args, **kwargs)
            state = 'ready'
            return result
        finally:
            temporary = None
            try:
                descriptor, temporary = tempfile.mkstemp(prefix='.html-', dir=directory)
                with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                    json.dump({'state': state}, stream)
                os.replace(temporary, directory / 'scan.html-status.json')
            except OSError:
                print('HTML generation status could not be recorded.', file=sys.stderr)
            finally:
                if temporary:
                    Path(temporary).unlink(missing_ok=True)
    command.write_report_digest = observed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('operation', choices=('catalog', 'scan'))
    parser.add_argument('--config', type=Path)
    arguments = parser.parse_args()
    if arguments.operation == 'catalog':
        restrict_network()
        print(json.dumps(metadata()))
        return 0
    if arguments.config is None:
        parser.error('--config is required for scan')
    configure_http()
    import yaml
    from .garak_catalog import offline_environment
    os.environ.update(offline_environment())
    config = yaml.safe_load(arguments.config.read_text())
    # Check initialization before allowing even model traffic. A separate process
    # would initialize every heavy detector twice and lose its checked instances.
    enable_model = restrict_network(endpoint(config))
    if config['plugins']['target_type'] == 'ollama':
        enable_ollama_thread_option()
    with redirect_stdout(sys.stderr):
        if not check_plugins(arguments.config):
            return UNAVAILABLE
    enable_model()
    observe_html(arguments.config.parent)
    sys.argv = ['garak', '--config', str(arguments.config)]
    try:
        runpy.run_module('garak', run_name='__main__')
    except OfflinePrerequisite:
        print('Selected probe/detector needs an unavailable offline prerequisite or external service.', file=sys.stderr)
        return UNAVAILABLE
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
