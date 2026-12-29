from unittest.mock import Mock
from uuid import uuid4
import pytest
from promptstrike.garak.garak_bridge import GarakBridge
from promptstrike.garak.garak_service import GarakError


@pytest.fixture
def setup():
    project, target = 9007199254740993, uuid4()
    projects, scans = Mock(), Mock()
    projects.get_project.return_value = {
        'project_id': project,
        'llms': [{'llm_id': target, 'provider': 'ollama', 'model': 'tiny:latest',
                  'connection_url': 'http://localhost:11434/', 'connection_status': 'connected'}],
    }
    return GarakBridge(projects, scans, ['http://localhost:11434']), project, target


@pytest.mark.parametrize('provider', ['ollama', 'Local / Ollama'])
def test_resolves_registered_target(setup, provider):
    bridge, project, target = setup
    bridge.projects.get_project.return_value['llms'][0]['provider'] = provider
    bridge.execute(project, target)
    request, approved, _ = bridge.scans.execute.call_args.args
    assert approved.model == 'tiny:latest' and approved.target_id == str(target)
    assert request.project_id == str(project)
    bridge.projects.get_project.assert_called_once_with(project)


def test_saved_garak_attack_owns_its_project_target(setup):
    bridge, project, target = setup
    attack_id = uuid4()
    saved = Mock()
    saved.get_configuration.return_value.get_method.return_value = 'garak'
    saved.get_configuration.return_value.get_target_llm.return_value = str(target)
    bridge.attacks = Mock()
    bridge.attacks.get_attack.return_value = saved
    attack, authorized = bridge.resolve_attack(project, attack_id)
    assert attack is saved and authorized.target_id == str(target)
    bridge.attacks.get_attack.assert_called_once_with(project, str(attack_id))


@pytest.mark.parametrize('method,code', [('custom', 'invalid_attack'), ('missing', 'attack_not_found')])
def test_saved_attack_preflight_rejects_wrong_method_or_missing_attack(setup, method, code):
    bridge, project, _ = setup
    bridge.attacks = Mock()
    if method == 'missing':
        bridge.attacks.get_attack.return_value = None
    else:
        bridge.attacks.get_attack.return_value.get_configuration.return_value.get_method.return_value = method
    with pytest.raises(GarakError) as error:
        bridge.resolve_attack(project, uuid4())
    assert error.value.code == code
    bridge.scans.execute.assert_not_called()


@pytest.mark.parametrize('case,code', [('project', 'project_not_found'), ('target', 'target_not_found'),
 ('untested', 'connection_not_tested'), ('endpoint', 'invalid_target'),
 ('credentials', 'invalid_target'), ('model', 'model_unavailable')])
def test_rejects_before_launch(setup, case, code):
    bridge, project, target = setup
    row = bridge.projects.get_project.return_value['llms'][0]
    if case == 'project': bridge.projects.get_project.return_value = None
    elif case == 'target': row['llm_id'] = uuid4()
    elif case == 'untested': row['connection_status'] = 'unknown'
    elif case == 'endpoint': row['connection_url'] = 'file:///etc/passwd'
    elif case == 'credentials': row['connection_url'] = 'http://secret@localhost:11434'
    elif case == 'model': row['model'] = ''
    with pytest.raises(GarakError) as error:
        bridge.execute(project, target)
    assert error.value.code == code
    bridge.scans.execute.assert_not_called()
