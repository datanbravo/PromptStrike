from dataclasses import dataclass
from copy import deepcopy
import json


METHODS = ("custom", "garak", "promptfoo", "pyrit")


@dataclass(frozen=True)
class TemplateSelection:
    saved_template: str | None
    prompt_template: str | None
    use_project_template: bool


class AttackConfiguration:
    """Attack Configuration C3: execution settings for one attack (Contract 44)."""

    def __init__(
        self,
        method: str,
        target_llm: str,
        max_tokens: int | None = None,
        prompt_template: str | None = None,
        saved_template: str | None = None,
        use_project_template: bool = False,
        execution_parameters: dict | None = None,
    ):
        if method not in METHODS:
            raise ValueError(
                "Attack method must be one of: " + ", ".join(METHODS)
            )

        if not isinstance(target_llm, str) or not target_llm.strip():
            raise ValueError("A target LLM is required")

        if max_tokens is not None and (
            isinstance(max_tokens, bool)
            or not isinstance(max_tokens, int)
            or max_tokens <= 0
        ):
            raise ValueError("Max tokens must be a positive integer")

        if not isinstance(use_project_template, bool):
            raise ValueError("Use project template must be true or false")

        parameters = {} if execution_parameters is None else execution_parameters
        allowed = {
            "custom": set(),
            "garak": {"probes", "generations", "temperature", "timeout_seconds"},
            "pyrit": {"scenario", "technique", "target", "techniques", "max_concurrency", "max_dataset_size", "dataset_name", "include_baseline", "timeout_seconds"},
            "promptfoo": {"plugin","policy","plugins","strategies","num_tests","max_concurrency","application_details","generator_llm_id","grader_llm_id",},
        }
        if not isinstance(parameters, dict) or not set(parameters) <= allowed[method]:
            raise ValueError("Unsupported execution parameter for the selected method")
        if method == "pyrit" and (
            max_tokens is not None or prompt_template is not None
            or saved_template is not None or use_project_template
        ):
            raise ValueError("PyRIT attacks use only a scenario and technique")
        try:
            encoded = json.dumps(parameters, allow_nan=False)
        except (TypeError, ValueError):
            raise ValueError("Execution parameters must contain finite JSON values") from None
        if len(encoded) > 16384:
            raise ValueError("Execution parameters are too large")

        self._method = method
        self._target_llm = target_llm.strip()
        self._max_tokens = max_tokens
        self._prompt_template = prompt_template
        self._saved_template = saved_template
        self._use_project_template = use_project_template
        self._execution_parameters = deepcopy(parameters)

    # Contract 44 - Provide Attack Configuration

    def get_execution_parameters(self) -> dict:
        return {**deepcopy(self._execution_parameters), "max_tokens": self._max_tokens}

    def get_method(self) -> str:
        return self._method

    def get_template_inputs(self) -> TemplateSelection:
        return TemplateSelection(
            saved_template=self._saved_template,
            prompt_template=self._prompt_template,
            use_project_template=self._use_project_template,
        )

    def get_target_llm(self) -> str:
        return self._target_llm
