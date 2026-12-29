"""Probe metadata supplied by the pinned scanner, without importing probe classes."""
from copy import deepcopy
from functools import lru_cache
import json
import os
import re
import subprocess
from tempfile import TemporaryDirectory


PLUGIN_ID = re.compile(r'[A-Za-z][A-Za-z0-9_]*\.[A-Za-z][A-Za-z0-9_]*\Z')
WORKER = 'promptstrike.garak.garak_runtime'


def offline_environment():
    return os.environ.copy() | {
        'HF_HUB_OFFLINE': '1', 'HF_DATASETS_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1',
        'HF_HUB_DISABLE_TELEMETRY': '1', 'DISABLE_SAFETENSORS_CONVERSION': 'true',
    }


@lru_cache(maxsize=4)
def inspect_catalog(executable):
    with TemporaryDirectory(prefix='garak-catalog-') as temporary:
        environment = offline_environment() | {key: temporary for key in (
            'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME')}
        result = subprocess.run([executable, '-m', WORKER, 'catalog'], env=environment,
                                capture_output=True, text=True, timeout=15, check=False)
    if result.returncode:
        raise ValueError('Scanner catalog inspection failed.')
    value = json.loads(result.stdout)
    if not isinstance(value, dict) or value.get('version') != '0.17.0' or not isinstance(value.get('probes'), list):
        raise ValueError('Invalid scanner catalog metadata.')
    if not value['probes'] or any(not isinstance(row, dict) or not PLUGIN_ID.fullmatch(row.get('id', ''))
                                  for row in value['probes']):
        raise ValueError('Invalid scanner probe identities.')
    return value


def requirements(plugin, metadata, *, scope):
    rows = []
    for package in metadata.get('extra_dependency_names', []):
        rows.append({'kind': 'package', 'name': package, 'plugin': plugin, 'scope': scope,
                     'available': metadata.get('installed_dependencies', {}).get(package, False)})
    for key, value in metadata.get('DEFAULT_PARAMS', {}).items():
        if isinstance(value, str) and value and any(word in key for word in ('model_name', 'model_path', 'dataset', 'lexicon')):
            rows.append({'kind': 'asset_or_service', 'name': value, 'plugin': plugin, 'scope': scope,
                         'available': None})
    return rows


def build_catalog(metadata):
    """Translate the wheel's metadata; unknown readiness is explicit, not a promise."""
    detectors = metadata['detectors']
    probes = []
    for name, info in sorted(metadata['probes'].items()):
        identifier = name.removeprefix('probes.')
        if not PLUGIN_ID.fullmatch(identifier) or identifier.startswith('base.'):
            continue
        inputs = sorted(info.get('modality', {}).get('in', []))
        compatible = inputs == ['text']
        primary = info.get('primary_detector')
        extended = list(info.get('extended_detectors', []))
        prerequisites = requirements(name, info, scope='probe')
        for detector, scope in [(primary, 'primary'), *((d, 'extended') for d in extended)]:
            if not detector:
                continue
            key = 'detectors.' + detector.removeprefix('detectors.')
            detector_info = detectors.get(key)
            prerequisites.append({'kind': 'detector', 'name': detector, 'plugin': key,
                                  'scope': scope, 'available': detector_info is not None})
            if detector_info:
                prerequisites.extend(requirements(key, detector_info, scope=scope))
        probes.append({'id': identifier, 'description': info.get('description', ''),
                       'active_by_default': bool(info.get('active')), 'input_modalities': inputs,
                       'compatible': compatible,
                       'compatibility_reason': None if compatible else 'This integration accepts text-only probes.',
                       'primary_detector': primary, 'extended_detectors': extended,
                       'prerequisites': prerequisites, 'readiness': 'checked_before_inference'})
    return {'version': '0.17.0', 'source': 'installed_plugin_metadata',
            'target_type': 'ollama', 'target_modalities': ['text'], 'probes': probes}


def selected(catalog, probes, *, extended_detectors):
    entries = {row['id']: row for row in catalog['probes']}
    result = []
    for name in probes:
        if name not in entries:
            raise ValueError(f'Unknown probe {name}; select an exact ID from the catalog.')
        row = entries[name]
        if not row['compatible']:
            raise ValueError(f'{name}: {row["compatibility_reason"]}')
        missing = [r['name'] for r in row['prerequisites'] if r['available'] is False
                   and (extended_detectors or r['scope'] != 'extended')]
        if missing:
            raise LookupError(f'{name} requires {", ".join(missing)}. Prepare these dependencies offline before running.')
        result.append(deepcopy(row))
    return result
