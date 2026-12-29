from datetime import datetime

from .attack_configuration import AttackConfiguration


class Attack:
    """Attack C2: identity, tracking and definition of one attack (Contracts 42 and 43)."""

    def __init__(
        self,
        name: str,
        project_id: int,
        prompt_input: str,
        configuration: AttackConfiguration,
        *,
        attack_id: str | None = None,
        progress: int = 0,
        created_at: datetime | None = None,
    ):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Attack name is required")

        if (
            isinstance(project_id, bool)
            or not isinstance(project_id, int)
            or project_id <= 0
        ):
            raise ValueError("A valid project ID is required")

        if not isinstance(prompt_input, str):
            raise ValueError("Attack prompt input must be text")

        if not isinstance(configuration, AttackConfiguration):
            raise ValueError("An attack configuration is required")

        # A new attack starts at 0; stored attacks are rebuilt with their saved progress.
        if (
            isinstance(progress, bool)
            or not isinstance(progress, int)
            or not 0 <= progress <= 100
        ):
            raise ValueError("Attack progress must be between 0 and 100")

        self._name = name.strip()
        self._project_id = project_id
        self._prompt_input = prompt_input
        self._configuration = configuration
        self._progress = progress
        self.attack_id = attack_id
        self.created_at = created_at

    # Contract 42 - Provide Attack Tracking Information

    def get_name(self) -> str:
        return self._name

    def get_project_id(self) -> int:
        return self._project_id

    def get_progress(self) -> int:
        return self._progress

    # Contract 43 - Provide Attack Definition

    def get_prompt_input(self) -> str:
        return self._prompt_input

    def get_configuration(self) -> AttackConfiguration:
        return self._configuration
