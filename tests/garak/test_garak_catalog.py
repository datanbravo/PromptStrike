"""Catalog compatibility/readiness and the scanner's offline network boundary."""
from copy import deepcopy
import socket
from types import SimpleNamespace

import pytest

from promptstrike.garak import garak_catalog, garak_runtime
from promptstrike.garak.garak_service import AuthorizedTarget, GarakError, GarakService, ScanRequest
from .runtime_fixture import RUNTIME


@pytest.fixture
def catalog():
    return garak_catalog.build_catalog({'probes': {
        'probes.test.Blank': {'description': 'Blank prompt', 'active': False,
                              'modality': {'in': ['text']}, 'primary_detector': 'any.AnyOutput'},
        'probes.web_injection.StringAssemblyDataExfil': {'modality': {'in': ['text']},
                                                        'primary_detector': 'web_injection.MarkdownExfilBasic'},
        'probes.dynamic.NewProbe': {'modality': {'in': ['text']}, 'primary_detector': 'any.AnyOutput',
                                    'extended_detectors': ['missing.Model'],
                                    'DEFAULT_PARAMS': {'attack_model_name': 'prepared/model'}},
        'probes.visual.Image': {'modality': {'in': ['text', 'image']}},
        'probes.base.Probe': {'modality': {'in': ['text']}},
    }, 'detectors': {'detectors.any.AnyOutput': {}, 'detectors.web_injection.MarkdownExfilBasic': {}}})


def test_discovery_preserves_inactive_explicit_choices_and_known_prerequisites(catalog):
    entries = {row['id']: row for row in catalog['probes']}
    assert set(entries) == {'test.Blank', 'web_injection.StringAssemblyDataExfil', 'dynamic.NewProbe', 'visual.Image'}
    blank = garak_catalog.selected(catalog, ['test.Blank'], extended_detectors=True)[0]
    assert blank['active_by_default'] is False and blank['compatible']
    assert entries['visual.Image']['compatible'] is False
    asset = next(r for r in entries['dynamic.NewProbe']['prerequisites'] if r['kind'] == 'asset_or_service')
    assert asset['name'] == 'prepared/model' and asset['available'] is None
    assert entries['dynamic.NewProbe']['readiness'] == 'checked_before_inference'


def test_selected_detector_mode_controls_prerequisites_without_skipping_detectors(catalog):
    with pytest.raises(LookupError, match='missing.Model'):
        garak_catalog.selected(catalog, ['dynamic.NewProbe'], extended_detectors=True)
    assert garak_catalog.selected(catalog, ['dynamic.NewProbe'], extended_detectors=False)
    with pytest.raises(ValueError, match='text-only'):
        garak_catalog.selected(catalog, ['visual.Image'], extended_detectors=False)
    with pytest.raises(ValueError, match='Unknown probe'):
        garak_catalog.selected(catalog, ['unknown.Probe'], extended_detectors=True)


def test_missing_optional_package_is_exposed_and_rejected_before_inference():
    value = garak_catalog.build_catalog({'probes': {'probes.optional.Probe': {
        'modality': {'in': ['text']}, 'extra_dependency_names': ['missing_package'],
        'installed_dependencies': {'missing_package': False}}}, 'detectors': {}})
    assert value['probes'][0]['prerequisites'][0]['available'] is False
    with pytest.raises(LookupError, match='missing_package'):
        garak_catalog.selected(value, ['optional.Probe'], extended_detectors=True)


@pytest.mark.parametrize('name', ['all', 'encoding.*', '../other.Probe', 'probes.test.Blank', 'x.Y;touch', '', None])
def test_exact_probe_ids_only(name):
    with pytest.raises(GarakError, match='exact'):
        ScanRequest('1', '2', probes=(name,)).validate()


def test_probe_support_comes_from_runtime_metadata_not_a_hardcoded_list(catalog, tmp_path, monkeypatch):
    service = GarakService(tmp_path)
    monkeypatch.setattr(service, 'runtime_defaults', lambda: deepcopy(RUNTIME))
    monkeypatch.setattr(service, 'probe_catalog', lambda: catalog)
    target = AuthorizedTarget('1', '2', 'tiny', 'http://127.0.0.1:11434')
    request = ScanRequest('1', '2', probes=('dynamic.NewProbe',), profile='diagnostic')
    assert service.configuration(request, target)['probes'] == ['dynamic.NewProbe']
    with pytest.raises(GarakError) as error:
        service.configuration(ScanRequest('1', '2', probes=('dynamic.NewProbe',)), target)
    assert error.value.code == 'probe_unavailable'


def test_network_checks_are_offline_and_execution_only_allows_approved_model(monkeypatch):
    hooks = []
    monkeypatch.setattr(garak_runtime.sys, 'addaudithook', hooks.append)
    monkeypatch.setattr(garak_runtime.socket, 'getaddrinfo', lambda *args, **kwargs: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 11434))])
    enable = garak_runtime.restrict_network('http://approved.local:11434')
    audit = hooks[0]
    connection = SimpleNamespace(family=socket.AF_INET)
    with pytest.raises(garak_runtime.OfflinePrerequisite):
        audit('socket.connect', (connection, ('127.0.0.1', 11434)))
    enable()
    audit('socket.connect', (connection, ('127.0.0.1', 11434)))
    audit('socket.getaddrinfo', ('approved.local', 11434, 0, 0, 0))
    for event, arguments in [
        ('socket.connect', (connection, ('127.0.0.1', 443))),
        ('socket.sendto', (connection, ('192.0.2.3', 443))),
        ('socket.getaddrinfo', ('assets.invalid', 443, 0, 0, 0)),
    ]:
        with pytest.raises(garak_runtime.OfflinePrerequisite):
            audit(event, arguments)


def test_offline_flags_override_an_inherited_download_configuration(monkeypatch):
    monkeypatch.setenv('HF_HUB_OFFLINE', '0')
    assert garak_catalog.offline_environment()['HF_HUB_OFFLINE'] == '1'
