"""C7 coordinates stored attacks, selected targets and Team 14 persistence."""
from datetime import datetime, timezone
from uuid import UUID

from psycopg import Error as DatabaseError

from .exploitation_tools_prompter import ToolExecutionError
from .target_resolver import TargetResolver
from .api.promptfoo_result_repository import PromptfooResultRepository
from .promptfoo.provider_resolver import resolve_promptfoo_provider


class PromptAssessor:
    def __init__(self, projects=None, attacks=None, assessments=None,
                 templates=None, adapter_factories=None, approved_endpoints=None):
        if projects is None:
            from .api.project_repository import ProjectRepository
            projects = ProjectRepository()
        if attacks is None:
            from .api.attack_repository import AttackRepository
            attacks = AttackRepository()
        if assessments is None:
            from .api.assessment_repository import AssessmentRepository
            assessments = AssessmentRepository()
        if templates is None:
            from .prompt_template_manager import PromptTemplateManager
            templates = PromptTemplateManager()
        self.projects, self.attacks = projects, attacks
        self.assessments, self.templates = assessments, templates
        self.resolver = TargetResolver(projects, approved_endpoints)
        self.adapter_factories = adapter_factories

    def list_llms(self, project_id: int) -> list[dict]:
        project = self.projects.get_project(project_id)
        if project is None:
            raise ToolExecutionError("project_not_found", "Project not found.", 404)
        fields = {"llm_id", "name", "model", "provider", "connection_url", "connection_status"}
        return [{key: value for key, value in row.items() if key in fields}
                for row in project.get("llms", [])]

    def select_llm(self, project_id: int, llm_id):
        return self.resolver.resolve(project_id, llm_id)

    def get_assessment_output(self, project_id: int) -> dict[str, bool]:
        output = {}
        for row in self.assessments.list_assessments(project_id):
            verdict = row.get("attack_success")
            if row.get("execution_status") == "completed" and type(verdict) is bool:
                output[str(row["llm_id"])] = verdict
        return output

    def _adapter(self, method):
        if self.adapter_factories is not None:
            factory = self.adapter_factories.get(method)
            if factory is None:
                raise ToolExecutionError("unsupported_method", "This assessment method is not integrated.", 409)
            return factory()
        if method == "custom":
            from .manual_tool_prompter import ManualToolPrompter
            return ManualToolPrompter()
        if method == "garak":
            from .garak_interfacer import GarakInterfacer
            return GarakInterfacer()
        if method == "pyrit":
            from .pyrit_prompter import PyritPrompter
            return PyritPrompter()
        if method == "promptfoo":
            from .promptfoo_interfacer import PromptfooInterfacer
            return PromptfooInterfacer()
        raise ToolExecutionError("unsupported_method", "This assessment method is not integrated.", 409)

    def _prompt(self, attack):
        selection = attack.get_configuration().get_template_inputs()
        if selection.saved_template is not None:
            try:
                template_id = UUID(str(selection.saved_template))
            except (TypeError, ValueError):
                raise ToolExecutionError("invalid_template", "The saved template identity is invalid.") from None
            template = self.templates.get_template(template_id, attack.get_project_id())
            if template is None:
                raise ToolExecutionError("template_not_found", "Template not found in this project.", 404)
            try:
                return template.get_content()
            except ValueError:
                raise ToolExecutionError("invalid_template", "The saved template payloads do not match its entrypoints.") from None
        if selection.use_project_template:
            raise ToolExecutionError("invalid_template", "Select a saved template for this project.")
        if selection.prompt_template is not None:
            return selection.prompt_template
        return attack.get_prompt_input()

    def assess(self, project_id: int, attack_id) -> dict:
        if type(project_id) is not int or not 0 < project_id <= 9223372036854775807:
            raise ToolExecutionError("invalid_project", "A positive project ID is required.")
        try:
            identity = UUID(str(attack_id))
        except (TypeError, ValueError):
            raise ToolExecutionError("invalid_attack", "A valid attack identity is required.") from None
        attack = self.attacks.get_attack(project_id, str(identity))
        if attack is None or attack.get_project_id() != project_id:
            raise ToolExecutionError("attack_not_found", "Attack not found in this project.", 404)
        return self.run_assessment(attack)

    
    def _save_promptfoo_results(self, attack, target, execution, started):
        """Save each completed Promptfoo test as a separate attack and assessment."""

        evaluations = execution.tool_result.get("evaluations", [])
        saved_evaluations = []

        project_id = attack.get_project_id()
        parent_attack_id = str(attack.attack_id)

        result_repository = PromptfooResultRepository()

        for index, evaluation in enumerate(evaluations):

            prompt = evaluation.get("prompt")

            if not isinstance(prompt, str) or not prompt.strip():
                continue

            saved = result_repository.save_evaluation(
                parent_attack=attack,
                target=target,
                index=index,
                evaluation=evaluation,
            )

            saved_evaluations.append(saved)

        return {
            "project_id": str(project_id),
            "attack_id": parent_attack_id,
            "llm_id": str(target.llm_id),
            "model": target.model,
            "method": "promptfoo",
            "execution_status": execution.execution_status,
            "assessment_status": (
                "recorded" if saved_evaluations else "not_recorded"
            ),
            "assessment_id": (
                saved_evaluations[0]["assessment_id"]
                if saved_evaluations else None
            ),
            "utilized_prompt": execution.utilized_prompt,
            "assessment_output": execution.assessment_output,
            "attack_success": None,
            "error": execution.error,
            "tool_result": {
                **execution.tool_result,
                "saved_evaluations": saved_evaluations,
            },
            "started_at": started,
            "finished_at": datetime.now(timezone.utc).isoformat(),
        }


    def run_assessment(self, attack, api_key: str = "") -> dict:
        if attack is None:
            raise ToolExecutionError("invalid_attack", "An attack is required.")
        try:
            attack_id = UUID(str(attack.attack_id))
        except (TypeError, ValueError):
            raise ToolExecutionError("invalid_attack", "Save the attack before executing it.") from None
        configuration = attack.get_configuration()
        method = configuration.get_method()
        target = self.resolver.resolve(
            attack.get_project_id(),
            configuration.get_target_llm(),
            attack_id=attack_id,
            enforce_endpoint_allowlist=False if method == "promptfoo" else True,
            require_connected=method == "promptfoo",
        )
        prompt = self._prompt(attack) if method in {"custom", "promptfoo"} else None
        parameters = configuration.get_execution_parameters()
        started = datetime.now(timezone.utc).isoformat()
        
        # Resolve Promptfoo generator and grader connections.
        if method == "promptfoo":
            project_id = attack.get_project_id()

            generator_id = parameters.pop("generator_llm_id", None)
            grader_id = parameters.pop("grader_llm_id", None)

            try:
                # Only resolve registered LLMs.
                # Promptfoo Default uses its hosted generation service.
                if generator_id and generator_id != "promptfoo-default":
                    parameters["generation_provider"] = resolve_promptfoo_provider(
                        project_id,
                        generator_id,
                    )

                # Promptfoo Default uses its hosted grading service.
                if grader_id and grader_id != "promptfoo-default":
                    parameters["grading_provider"] = resolve_promptfoo_provider(
                        project_id,
                        grader_id,
                    )

            except ValueError as error:
                raise ToolExecutionError(
                    "invalid_promptfoo_provider",
                    str(error),
                    400,
                ) from error
        try:
            adapter = self._adapter(method)
        except (ImportError, ValueError, OSError):
            raise ToolExecutionError("tool_unavailable", "The selected tool is not configured in this runtime.", 503) from None
        execution = adapter.execute(target, prompt, parameters, api_key)
        if method == "promptfoo":
            return self._save_promptfoo_results(
                attack=attack,
                target=target,
                execution=execution,
                started=started,
            )
        response = {
            "project_id": str(target.project_id), "attack_id": str(attack_id),
            "llm_id": str(target.llm_id), "model": target.model, "method": method,
            "execution_status": execution.execution_status,
            "assessment_status": "not_recorded", "assessment_id": None,
            "utilized_prompt": execution.utilized_prompt,
            "assessment_output": execution.assessment_output,
            "attack_success": None, "error": execution.error,
            "tool_result": execution.tool_result,
            "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(),
        }
        if execution.requires_verified_import and execution.execution_status == "completed":
            response["assessment_status"] = "awaiting_verified_import"
        elif execution.utilized_prompt is not None:
            try:
                saved = self.assessments.insert_assessment(
                    project_id=target.project_id, attack_id=attack_id, llm_id=target.llm_id,
                    utilized_prompt=execution.utilized_prompt,
                    assessment_output=execution.assessment_output, attack_success=None,
                    execution_status=execution.execution_status,
                    tool_result={**execution.tool_result, "error": execution.error},
                )
                response["assessment_id"] = str(saved["assessment_id"])
                response["assessment_status"] = "recorded"
            except (DatabaseError, OSError, RuntimeError, ValueError):
                response["assessment_status"] = "not_saved"
                response["persistence_error"] = {
                    "code": "persistence_unavailable", "message": "The execution result could not be saved. Do not rerun it to retry saving.",
                    "status_code": 503,
                }
        return response
