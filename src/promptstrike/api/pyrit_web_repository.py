"""PyRIT Garak-scenario persistence using the shared project repositories.

PyRIT owns scenario prompt generation and scoring for this path. It therefore
does not resolve or require PromptStrike prompt templates.
"""
import json
from uuid import UUID

from psycopg.rows import dict_row

from .assessment_repository import AssessmentRepository
from .attack_repository import AttackRepository
from .db import get_connection
from ..prompt_assessor import PromptAssessor
from ..pyrit_garak_catalog import pyrit_garak_options, validate_pyrit_garak_selection
from ..pyrit_config import validate_pyrit_web_settings


class PyritWebRepository:
    def __init__(self, assessments=None, attacks=None, assessor=None, connection_factory=None):
        self.assessments = assessments or AssessmentRepository()
        self.attacks = attacks or AttackRepository()
        self.assessor = assessor or PromptAssessor()
        self.connection_factory = connection_factory or get_connection

    def options(self, project_id: int):
        """Return registered targets and the supported PyRIT Garak catalog."""
        return {"llms": self.assessor.list_llms(project_id), "scenarios": pyrit_garak_options()}

    def configured_attack(self, project_id: int, attack_id: UUID):
        attack = self.attacks.get_attack(project_id, str(attack_id))
        if attack is None:
            return None
        configuration = attack.get_configuration()
        if configuration.get_method() != "pyrit":
            raise ValueError("Attack is not configured for PyRIT")
        settings = configuration.get_execution_parameters()
        if settings.get("max_tokens") is not None:
            raise ValueError("Max Tokens is not used by PyRIT Garak scenarios")
        scenario, technique = validate_pyrit_garak_selection(
            settings.get("scenario"), settings.get("technique")
        )
        runtime = validate_pyrit_web_settings({
            **settings,
            "scenario": scenario or settings.get("scenario"),
            "technique": technique or settings.get("technique"),
        })
        # C7 validates the project's target membership and endpoint allowlist.
        target = self.assessor.resolver.resolve(
            project_id,
            configuration.get_target_llm(),
            attack_id=attack_id,
            enforce_endpoint_allowlist=False,
            require_connected=True,
        )
        return {"target": target, "scenario": scenario, "technique": technique, "runtime": runtime}

    def create_pending(self, target, prompt: str) -> UUID:
        saved = self.assessments.insert_assessment(
            project_id=target.project_id,
            attack_id=target.attack_id,
            llm_id=target.llm_id,
            utilized_prompt=prompt,
            execution_status="pending",
            attack_success=None,
            tool_result={
                "tool": "pyrit", "input_mode": "scenario_dataset",
                "assessment_status": "pending",
            },
        )
        return saved["assessment_id"]

    def insert_attack_result(self, target, run_id: UUID, scenario: str,
                             technique: str, attack: dict) -> dict:
        """Persist one completed PyRIT attack using PyRIT's native outcome."""
        if not isinstance(attack, dict):
            raise ValueError("PyRIT attack result must be an object")
        outcome = attack.get("outcome")
        native_verdict = True if outcome == "success" else False if outcome == "failure" else None
        response = attack.get("response") or None
        # AssessmentRepository requires captured text before accepting a
        # boolean verdict. Keep the native PyRIT outcome in tool_result when
        # a target returned no text, instead of aborting the remaining scan.
        verdict = native_verdict if response else None
        objective = attack.get("objective") or f"{scenario} / {technique}"
        details = {
            "tool": "pyrit",
            "input_mode": "scenario_dataset",
            "assessment_status": "scored",
            "pyrit_run_id": str(run_id),
            "scenario": scenario,
            "technique": technique,
            "attack_result_id": attack.get("attack_result_id", ""),
            "conversation_id": attack.get("conversation_id", ""),
            "outcome": outcome,
            "score": attack.get("score"),
            "sequence": attack.get("sequence"),
            "messages": attack.get("messages", []),
        }
        if attack.get("error"):
            details["error"] = str(attack["error"])
        return self.assessments.insert_assessment(
            project_id=target.project_id,
            attack_id=target.attack_id,
            llm_id=target.llm_id,
            utilized_prompt=str(objective),
            assessment_output=response,
            execution_status="completed",
            attack_success=verdict,
            tool_result=details,
        )

    def insert_run_marker(self, target, run_id: UUID, scenario: str,
                          technique: str, status: str, message: str) -> dict:
        """Leave an explicit result for the attack that ended the run."""
        if status not in {"failed", "cancelled"}:
            raise ValueError("Unsupported PyRIT run marker status")
        return self.assessments.insert_assessment(
            project_id=target.project_id,
            attack_id=target.attack_id,
            llm_id=target.llm_id,
            utilized_prompt=f"{scenario} / {technique}",
            assessment_output=None,
            execution_status=status,
            attack_success=None,
            tool_result={
                "tool": "pyrit",
                "input_mode": "scenario_dataset",
                "assessment_status": "execution_cancelled" if status == "cancelled" else "execution_failed",
                "pyrit_run_id": str(run_id),
                "scenario": scenario,
                "technique": technique,
                "outcome": status,
                "error": message,
            },
        )

    def list_run(self, project_id: int, attack_id: UUID, run_id: UUID):
        with self.connection_factory() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT assessment_id,project_id,attack_id,llm_id,utilized_prompt,
                          assessment_output,attack_success,severity,execution_status,
                          tool_result,assessed_at,updated_at
                   FROM assessment_results
                   WHERE project_id=%s AND attack_id=%s
                     AND tool_result->>'pyrit_run_id'=%s
                   ORDER BY assessed_at, assessment_id""",
                (project_id, attack_id, str(run_id)),
            )
            return cur.fetchall()

    def mark(self, target, assessment_id: UUID, status: str,
             output: str | None = None, attack_success: bool | None = None,
             details: dict | None = None):
        if status not in {"running", "completed", "failed"}:
            raise ValueError("Unsupported SDK assessment transition")
        if output is not None and not isinstance(output, str):
            raise ValueError("SDK assessment output must be text")
        if attack_success is not None and type(attack_success) is not bool:
            raise ValueError("PyRIT scorer outcome must be Boolean or null")
        if not isinstance(details, dict):
            raise ValueError("SDK result metadata must be an object")
        old_states = ("pending",) if status == "running" else ("running", "pending") if status == "failed" else ("running",)
        data = json.dumps(details, allow_nan=False, ensure_ascii=False)
        with self.connection_factory() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """UPDATE assessment_results
                   SET execution_status=%s, assessment_output=%s,
                       attack_success=%s,
                       tool_result=%s::jsonb, updated_at=now()
                   WHERE project_id=%s AND attack_id=%s AND llm_id=%s
                     AND assessment_id=%s AND execution_status=ANY(%s)
                   RETURNING assessment_id""",
                (status, output, attack_success, data, target.project_id, target.attack_id,
                 target.llm_id, assessment_id, list(old_states)),
            )
            if cur.fetchone() is None:
                raise RuntimeError("Assessment is no longer in the expected state")

    def get(self, project_id: int, attack_id: UUID, assessment_id: UUID):
        with self.connection_factory() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT assessment_id,project_id,attack_id,llm_id,utilized_prompt,
                          assessment_output,attack_success,severity,execution_status,
                          tool_result,assessed_at,updated_at
                   FROM assessment_results
                   WHERE project_id=%s AND attack_id=%s AND assessment_id=%s""",
                (project_id, attack_id, assessment_id),
            )
            return cur.fetchone()
