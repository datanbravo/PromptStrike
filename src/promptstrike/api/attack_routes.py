from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path
from psycopg.errors import CheckViolation, ForeignKeyViolation

from .attack import Attack
from .attack_configuration import AttackConfiguration
from .attack_repository import AttackRepository
from .attack_schemas import AttackInput, AttackResponse


router = APIRouter(
    prefix="/api/projects/{project_id}/attacks",
    tags=["Attacks"]
)

repository = AttackRepository()
ProjectID = Annotated[int, Path(gt=0, le=9223372036854775807)]


def to_response(attack: Attack) -> dict:
    configuration = attack.get_configuration()
    templates = configuration.get_template_inputs()
    parameters = configuration.get_execution_parameters()

    return {
        "attack_id": attack.attack_id,
        "project_id": attack.get_project_id(),
        "attack_name": attack.get_name(),
        "prompt_input": attack.get_prompt_input(),
        "progress_percent": attack.get_progress(),
        "created_at": attack.created_at,
        "configuration": {
            "method": configuration.get_method(),
            "target_llm_id": configuration.get_target_llm(),
            "max_tokens": parameters["max_tokens"],
            "prompt_template": templates.prompt_template,
            "saved_template_id": templates.saved_template,
            "use_project_template": templates.use_project_template,
            "execution_parameters": parameters,
        },
    }


@router.post("", status_code=201, response_model=AttackResponse)
def create_attack(project_id: ProjectID, data: AttackInput):
    settings = data.configuration

    try:
        configuration = AttackConfiguration(
            method=settings.method,
            target_llm=str(settings.target_llm_id),
            max_tokens=settings.max_tokens,
            prompt_template=settings.prompt_template,
            saved_template=(
                str(settings.saved_template_id)
                if settings.saved_template_id else None
            ),
            use_project_template=settings.use_project_template,
            execution_parameters=settings.execution_parameters,
        )
        attack = Attack(
            data.attack_name,
            project_id,
            data.prompt_input,
            configuration,
        )
        created = repository.create_attack(attack)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except CheckViolation:
        raise HTTPException(400, "Invalid attack data")
    except ForeignKeyViolation:
        # The target LLM or saved template was removed while the attack was being saved.
        raise HTTPException(409, "The selected LLM or template is no longer available")

    if created is None:
        raise HTTPException(404, "Project not found")

    return to_response(created)


@router.get("", response_model=list[AttackResponse])
def list_attacks(project_id: ProjectID):
    attacks = repository.list_attacks(project_id)

    if attacks is None:
        raise HTTPException(404, "Project not found")

    return [to_response(attack) for attack in attacks]


@router.get("/{attack_id}", response_model=AttackResponse)
def get_attack(project_id: ProjectID, attack_id: UUID):
    attack = repository.get_attack(project_id, str(attack_id))

    if attack is None:
        raise HTTPException(404, "Attack not found")

    return to_response(attack)
