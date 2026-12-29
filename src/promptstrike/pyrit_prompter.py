"""C4 adapter for the bounded, operator-provisioned PyRIT scenario runner."""

import shutil
import subprocess
from uuid import UUID

from .exploitation_tools_prompter import (
    ExploitationToolsPrompter, ToolExecutionError, ToolExecutionResult,
)
from .pyrit_config import (
    PyritScanConfig, SUPPORTED_SCENARIOS, SUPPORTED_TARGETS, SUPPORTED_TECHNIQUES,
    select_pyrit_model_profile,
)
from .pyrit_runner import PyritRunner, PyritBusyError


class PyritPrompter(ExploitationToolsPrompter):
    tool_name = "pyrit"
    supported_flags = frozenset({
        "scenario", "target", "techniques", "max_concurrency", "timeout_seconds",
    })

    def configure_flags(self, parameters=None):
        if isinstance(parameters, dict) and parameters.get("max_tokens") is not None:
            raise ToolExecutionError(
                "invalid_settings", "Clear Max Tokens for PyRIT; this scenario runner cannot apply that setting.",
            )
        return super().configure_flags(parameters)

    def _validate_flags(self, flags):
        for key, supported, default in (
            ("scenario", SUPPORTED_SCENARIOS, "garak.encoding"),
            ("target", SUPPORTED_TARGETS, "openai_chat"),
        ):
            value = flags.get(key, default)
            if not isinstance(value, str) or value not in supported:
                raise ToolExecutionError("invalid_settings", "Unsupported PyRIT scenario or target.")
        techniques = flags.get("techniques", ["base64"])
        if not isinstance(techniques, list) or not 1 <= len(techniques) <= 3 or any(
            not isinstance(value, str) or value not in SUPPORTED_TECHNIQUES
            for value in techniques
        ):
            raise ToolExecutionError("invalid_settings", "Unsupported PyRIT techniques.")
        if "techniques" in flags:
            flags["techniques"] = list(dict.fromkeys(techniques))
        for key, default, maximum in (("max_concurrency", 1, 2), ("timeout_seconds", 180, 3600)):
            value = flags.get(key, default)
            if type(value) is not int or not 1 <= value <= maximum:
                raise ToolExecutionError("invalid_settings", "Invalid PyRIT execution limit.")

    def _connect(self, target, flags):
        if not isinstance(target.attack_id, UUID):
            raise ToolExecutionError("invalid_target", "A stored attack is required for PyRIT.")
        # Fail closed until Team 13's project-scoped connection test succeeds.
        # Status comes from TargetResolver's server-side registered-LLM lookup.
        if target.connection_status != "connected":
            raise ToolExecutionError(
                "target_not_verified", "Verify this registered LLM connection before using PyRIT.", 409,
            )
        try:
            self._profile = select_pyrit_model_profile({
                "llm_id": target.llm_id, "model": target.model,
                "provider": target.provider, "connection_url": target.connection_url,
                "name": target.model,
                "connection_status": target.connection_status,
            })
        except (RuntimeError, ValueError):
            raise ToolExecutionError(
                "pyrit_unavailable", "The selected LLM has no approved PyRIT backend profile.", 503,
            ) from None
        if shutil.which("pyrit_scan") is None:
            raise ToolExecutionError("pyrit_unavailable", "PyRIT is not installed in this runtime.", 503)

    def _execute(self, target, prompt, flags):
        config = PyritScanConfig(
            project_id=target.project_id, attack_id=target.attack_id, llm_id=target.llm_id,
            scenario=flags.get("scenario", "garak.encoding"),
            target=flags.get("target", "openai_chat"),
            techniques=tuple(flags.get("techniques", ["base64"])),
            max_concurrency=flags.get("max_concurrency", 1),
        )
        try:
            scan = PyritRunner(timeout_seconds=flags.get("timeout_seconds", 180)).run(
                config, self._profile
            )
        except PyritBusyError:
            raise ToolExecutionError("pyrit_busy", "A PyRIT scan is already running.", 409) from None
        except RuntimeError as exc:
            timed_out = isinstance(exc.__cause__, subprocess.TimeoutExpired)
            raise ToolExecutionError(
                "pyrit_timeout" if timed_out else "pyrit_execution_failed",
                "PyRIT timed out." if timed_out else "PyRIT could not complete the scan.",
                504 if timed_out else 503,
            ) from None
        return ToolExecutionResult(
            execution_status="completed", requires_verified_import=True,
            tool_result={
                "tool": self.tool_name, "input_mode": "scenario_dataset",
                "scenario_result_id": str(scan.scenario_result_id) if scan.scenario_result_id else None,
                "assessment_status": "awaiting_verified_import",
            },
        )
