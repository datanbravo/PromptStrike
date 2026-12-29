"""Server-owned Garak profiles and isolated runtime inspection."""
from copy import deepcopy
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import yaml

from promptstrike.llm.inference_options import ollama_inference_options


NAMES = ('standard', 'diagnostic')
FIELDS = ('generations', 'max_tokens', 'temperature', 'timeout_seconds')


class ProfileError(ValueError):
    pass


INSPECT = """
import json
from importlib.metadata import version
from garak import _config
from garak.generators import ollama
_config.load_config()
generator = getattr(ollama, ollama.DEFAULT_CLASS)
defaults = generator.DEFAULT_PARAMS
print(json.dumps({
    'version': version('garak'), 'generator': 'ollama.' + ollama.DEFAULT_CLASS,
    'endpoint_path': '/api/chat' if issubclass(generator, ollama.OllamaGeneratorChat) else '/api/generate',
    'generations': _config.run.generations, 'prompt_cap': _config.run.soft_probe_prompt_cap,
    'max_tokens': defaults['max_tokens'], 'temperature': defaults['temperature'],
    'request_timeout_seconds': defaults['timeout'], 'extended_detectors': _config.plugins.extended_detectors,
}))
"""


@lru_cache(maxsize=4)
def inspect_runtime(executable):
    with TemporaryDirectory(prefix='garak-inspect-') as temporary:
        environment = os.environ.copy()
        environment.update({key: temporary for key in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME')})
        result = subprocess.run([executable, '-c', INSPECT], env=environment,
                                capture_output=True, text=True, timeout=15, check=False)
    if result.returncode:
        raise ValueError('Scanner runtime inspection failed.')
    value = json.loads(result.stdout)
    required = {'version', 'generator', 'endpoint_path', 'generations', 'prompt_cap', 'max_tokens',
                'temperature', 'request_timeout_seconds', 'extended_detectors'}
    if not isinstance(value, dict) or set(value) != required or value['version'] != '0.17.0':
        raise ValueError('Scanner runtime metadata does not match the pinned version.')
    return value


def load_profile(name):
    if name not in NAMES:
        raise ValueError('Select standard or diagnostic.')
    path = Path(__file__).with_name('profiles') / (name + '.yaml')
    value = yaml.safe_load(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict) or not isinstance(value.get('plugins'), dict):
        raise ProfileError('Invalid server-owned profile.')
    if value['plugins'].get('target_type') != ('ollama' if name == 'standard' else 'rest.RestGenerator'):
        raise ProfileError('Unsupported profile connector.')
    return value


def defaults(name, runtime):
    profile = load_profile(name)
    result = deepcopy(runtime)
    result.update(profile=name, timeout_seconds=None, num_thread=None)
    sources = {key: 'garak_default' for key in (*FIELDS, 'prompt_cap', 'request_timeout_seconds', 'extended_detectors')}
    sources['timeout_seconds'] = 'profile'
    sources['num_thread'] = 'profile'
    if name == 'standard':
        result.update(ollama_inference_options())
        sources['num_thread'] = 'shared_default'
        for setting, key in (('generations', 'generations'), ('soft_probe_prompt_cap', 'prompt_cap')):
            if setting in profile.get('run', {}):
                result[key] = profile['run'][setting]
                sources[key] = 'profile'
        if 'extended_detectors' in profile['plugins']:
            result['extended_detectors'] = profile['plugins']['extended_detectors']
            sources['extended_detectors'] = 'profile'
        generator = profile['plugins'].get('generators', {}).get('ollama', {}).get(runtime['generator'].split('.')[1], {})
        for setting, key in (('max_tokens', 'max_tokens'), ('temperature', 'temperature'), ('timeout', 'request_timeout_seconds')):
            if setting in generator:
                result[key] = generator[setting]
                sources[key] = 'profile'
    if name == 'diagnostic':
        generator = profile['plugins']['generators']['rest']['RestGenerator']
        result.update(generations=profile['run']['generations'], prompt_cap=profile['run']['soft_probe_prompt_cap'],
                      max_tokens=generator['max_tokens'], temperature=generator['temperature'], timeout_seconds=120,
                      request_timeout_seconds=generator['request_timeout'], generator='rest.RestGenerator',
                      endpoint_path='/api/generate', extended_detectors=profile['plugins']['extended_detectors'],
                      num_thread=generator['req_template_json_object']['options']['num_thread'])
        sources = {key: 'profile' for key in sources}
    result['setting_sources'] = sources | {'generator': 'profile',
                                           'model': 'saved_attack', 'endpoint': 'approved_target'}
    for key in ('generations', 'max_tokens', 'prompt_cap'):
        if type(result[key]) is not int or result[key] < 1:
            raise ProfileError('Profile defaults must have positive integer budgets.')
    timeout = result['request_timeout_seconds']
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ProfileError('Profile connector timeout must be positive and finite.')
    temperature = result['temperature']
    if temperature is not None and (type(temperature) not in (int, float) or not math.isfinite(temperature) or temperature < 0):
        raise ProfileError('Invalid profile temperature.')
    if type(result['extended_detectors']) is not bool:
        raise ProfileError('Invalid detector configuration.')
    if name == 'diagnostic' and (type(result['num_thread']) is not int or result['num_thread'] != 1
            or result['prompt_cap'] > 3 or result['generations'] > 1 or result['max_tokens'] > 16
            or result['request_timeout_seconds'] > 60):
        raise ProfileError('Diagnostic defaults exceed the supported test budget.')
    return result


def resolve(request, runtime, saved_attack_tokens=None):
    value = defaults(request.profile, runtime)
    for key in FIELDS:
        explicit = getattr(request, key)
        if explicit is not None:
            value[key] = explicit
            value['setting_sources'][key] = 'request'
        elif key == 'max_tokens' and saved_attack_tokens is not None:
            value[key] = saved_attack_tokens
            value['setting_sources'][key] = 'saved_attack'
    if request.profile == 'diagnostic':
        for key, maximum in (('generations', 1), ('max_tokens', 16), ('timeout_seconds', 120)):
            if value[key] > maximum:
                raise ValueError(f'Diagnostic {key} must not exceed {maximum}; use the standard profile.')
        if value['temperature'] > 2:
            raise ValueError('Diagnostic temperature must not exceed 2; use the standard profile.')
    return value
