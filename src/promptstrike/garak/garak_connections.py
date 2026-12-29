"""Discover a registered model API without relying on its provider display name."""
from dataclasses import dataclass
import ipaddress
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


KEY_ENV = 'PROMPTSTRIKE_GARAK_API_KEY'
MAX_METADATA_BYTES = 1024 * 1024


class ConnectionError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def normalize_url(value):
    try:
        if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 for c in value):
            raise ValueError
        url = urlsplit(value)
        host, port = url.hostname, url.port
        if (url.scheme not in {'http', 'https'} or not host or url.username is not None or
                url.password is not None or url.query or url.fragment or
                (port is not None and not 1 <= port <= 65535) or
                not re.fullmatch(r'[A-Za-z0-9_./~-]*', url.path) or '..' in url.path.split('/')):
            raise ValueError
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r'[A-Za-z0-9.-]+', host):
                raise ValueError
        authority = f'[{host.lower()}]' if ':' in host else host.lower()
        if port is not None:
            authority += ':' + str(port)
        return urlunsplit((url.scheme, authority, url.path.rstrip('/'), '', ''))
    except (ValueError, TypeError, AttributeError):
        raise ConnectionError('invalid_target', 'Use a valid HTTP(S) model API base URL without credentials, query or fragment.') from None


def validate_key(key, base_url):
    if key is None:
        return
    if (not isinstance(key, str) or not 1 <= len(key) <= 4096 or
            any(not 33 <= ord(char) <= 126 or char in '\\"$' for char in key)):
        raise ConnectionError('invalid_credentials', 'The temporary API key must contain printable characters without whitespace.')
    url = urlsplit(base_url)
    if url.scheme != 'https' and url.hostname not in {'localhost', '127.0.0.1', '::1'}:
        raise ConnectionError('invalid_credentials', 'API keys require HTTPS except for loopback test services.')


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


@dataclass(frozen=True)
class ConnectionInfo:
    protocol: str
    base_url: str
    models: tuple[str, ...]

    def select_model(self, requested):
        if requested in self.models:
            return requested
        if self.protocol == 'ollama' and ':' not in requested and requested + ':latest' in self.models:
            return requested + ':latest'
        raise ConnectionError('model_unavailable', 'The registered model was not listed by the selected endpoint.')


def candidates(base_url):
    base = normalize_url(base_url)
    path = urlsplit(base).path
    if path in {'', '/api', '/api/tags', '/api/chat', '/api/generate'}:
        origin = base[:-len(path)] if path else base
        return [('ollama', origin, origin + '/api/tags'),
                ('openai_chat', origin + '/v1', origin + '/v1/models')]
    for suffix in ('/chat/completions', '/models'):
        if base.endswith(suffix):
            base = base[:-len(suffix)]
            break
    return [('openai_chat', base, base + '/models')]


def discover(base_url, api_key=None):
    base_url = normalize_url(base_url)
    validate_key(api_key, base_url)
    opener = build_opener(ProxyHandler({}), NoRedirects())
    headers = {'Accept': 'application/json'}
    if api_key:
        headers['Authorization'] = 'Bearer ' + api_key
    for protocol, base, metadata_url in candidates(base_url):
        try:
            with opener.open(Request(metadata_url, headers=headers), timeout=5) as response:
                raw = response.read(MAX_METADATA_BYTES + 1)
            if len(raw) > MAX_METADATA_BYTES:
                raise ValueError
            body = json.loads(raw)
            rows = body.get('models' if protocol == 'ollama' else 'data') if isinstance(body, dict) else None
            if not isinstance(rows, list):
                continue
            names = [row.get('name', row.get('model')) if protocol == 'ollama' else row.get('id')
                     for row in rows if isinstance(row, dict)]
            if len(names) != len(rows) or any(not isinstance(name, str) or not name for name in names):
                raise ValueError
            return ConnectionInfo(protocol, base, tuple(names))
        except HTTPError as error:
            error.close()
            if error.code in {404, 405}:
                continue
            if error.code in {401, 403}:
                raise ConnectionError('target_authentication', 'The model API requires a valid temporary execution key and access permissions.') from None
            if error.code == 429:
                raise ConnectionError('target_rate_limited', 'The model API is rate limited; retry when capacity is available.') from None
            raise ConnectionError('target_unreachable', 'The model API rejected its model-list request; redirects are not followed.') from None
        except TimeoutError:
            raise ConnectionError('target_timeout', 'The registered model API timed out.') from None
        except URLError as error:
            code = 'target_timeout' if isinstance(error.reason, TimeoutError) else 'target_unreachable'
            raise ConnectionError(code, 'Could not reach the registered model API.') from None
        except OSError:
            raise ConnectionError('target_unreachable', 'Could not reach the registered model API.') from None
        except (ValueError, TypeError):
            raise ConnectionError('invalid_target_response', 'The model API returned invalid or oversized model metadata.') from None
    raise ConnectionError('unsupported_protocol', 'The endpoint did not expose an Ollama or OpenAI-compatible model API; check its base URL.')
