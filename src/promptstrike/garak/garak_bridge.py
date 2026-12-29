"""Resolve a project-linked target through the shared project provider."""
from uuid import UUID

from promptstrike.api.attack_repository import AttackRepository

from .garak_service import AuthorizedTarget, GarakError, GarakService, ScanRequest
from .garak_connections import ConnectionError, normalize_url


class GarakBridge:
    """Caller must enforce user access before calling; membership is checked here.

    Registration by trusted operators authorizes the project-linked destination.
    Launch payloads cannot supply replacement endpoints.
    """
    def __init__(self, projects, scans: GarakService, approved_endpoints=None, attacks=None):
        # The legacy argument remains accepted; project registration now grants access.
        self.projects, self.scans = projects, scans
        self.attacks = attacks if attacks is not None else AttackRepository()

    def resolve_target(self, project_id: int, target_id: UUID) -> AuthorizedTarget:
        project = self.projects.get_project(project_id)
        if project is None:
            raise GarakError('project_not_found', 'Project not found.')
        # Shared projects use integer IDs and return linked targets under llm_id.
        row = next((row for row in project['llms'] if str(row['llm_id']) == str(target_id)), None)
        if row is None:
            raise GarakError('target_not_found', 'Target not found in this project.')
        if row.get('connection_status') != 'connected':
            raise GarakError('connection_not_tested', 'Test the registered LLM connection before launching Garak.')
        try:
            url = normalize_url(row.get('connection_url', ''))
        except ConnectionError as error:
            raise GarakError(error.code, str(error)) from None
        if not isinstance(row.get('model'), str) or not row['model'].strip():
            raise GarakError('model_unavailable', 'The target does not have a configured model.')
        return AuthorizedTarget(str(project_id), str(target_id), row['model'], url)

    def resolve_attack(self, project_id: int, attack_id: UUID):
        attack = self.attacks.get_attack(project_id, str(attack_id))
        if attack is None:
            raise GarakError('attack_not_found', 'Saved Garak Attack not found in this project.')
        settings = attack.get_configuration()
        if settings.get_method() != 'garak':
            raise GarakError('invalid_attack', 'The saved Attack is not configured for Garak.')
        target = self.resolve_target(project_id, UUID(settings.get_target_llm()))
        return attack, target

    def execute(self, project_id: int, target_id: UUID, *, probes=('encoding.InjectBase64',),
                generations=None, max_tokens=None, temperature=None, timeout_seconds=None, on_update=None):
        request = ScanRequest(str(project_id), str(target_id), tuple(probes), generations,
                              max_tokens, temperature, timeout_seconds)
        request.validate()
        target = self.resolve_target(project_id, target_id)
        return self.scans.execute(request, target, on_update)
