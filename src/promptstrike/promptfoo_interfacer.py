import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import yaml

from .exploitation_tools_prompter import (
    ExploitationToolsPrompter,
    ToolExecutionError,
    ToolExecutionResult,
)


class PromptfooInterfacer(ExploitationToolsPrompter):
    tool_name = "promptfoo"

    supported_flags = frozenset({
        "plugin",
        "policy",
        "max_tokens",
        "plugins",
        "strategies",
        "num_tests",
        "max_concurrency",
        "application_details",
        "generation_provider",
        "grading_provider",
    })

    def __init__(self, service=None):
        super().__init__()

        if service is None:
            from .promptfoo.promptfoo_service import PromptfooService
            service = PromptfooService()

        self.service = service

    def _validate_flags(self, flags):
        super()._validate_flags(flags)

        # Legacy single-plugin configuration
        if "plugins" not in flags:
            plugin = flags.get("plugin", "policy")

            if plugin != "policy":
                raise ValueError(
                    f"Unsupported legacy Promptfoo plugin: {plugin}"
                )

            policy = flags.get("policy")

            if policy is not None:
                if not isinstance(policy, str) or not policy.strip():
                    raise ValueError("Policy must be a nonempty string")

        else:
            # Multi-plugin configuration
            if "plugin" in flags or "policy" in flags:
                raise ValueError(
                    "Use either plugins or the legacy plugin/policy fields"
                )

            plugins = flags["plugins"]

            if not isinstance(plugins, list) or not plugins:
                raise ValueError(
                    "At least one Promptfoo plugin is required"
                )

            for plugin in plugins:
                if not isinstance(plugin, dict):
                    raise ValueError(
                        "Each plugin must be an object"
                    )

                plugin_id = plugin.get("id")

                if not isinstance(plugin_id, str) or not plugin_id.strip():
                    raise ValueError(
                        "Each plugin requires a valid ID"
                    )

                config = plugin.get("config", {})

                if not isinstance(config, dict):
                    raise ValueError(
                        f"Invalid configuration for plugin {plugin_id}"
                    )

        max_tokens = flags.get("max_tokens")

        if max_tokens is not None:
            if type(max_tokens) is not int or max_tokens <= 0:
                raise ValueError(
                    "max_tokens must be a positive integer"
                )

        num_tests = flags.get("num_tests")

        if num_tests is not None:
            if type(num_tests) is not int or not 1 <= num_tests <= 100:
                raise ValueError(
                    "num_tests must be between 1 and 100"
                )

        max_concurrency = flags.get("max_concurrency")

        if max_concurrency is not None:
            if (
                type(max_concurrency) is not int
                or not 1 <= max_concurrency <= 20
            ):
                raise ValueError(
                    "max_concurrency must be between 1 and 20"
                )

        strategies = flags.get("strategies")

        if strategies is not None:
            if not isinstance(strategies, list):
                raise ValueError(
                    "strategies must be a list"
                )

            for strategy in strategies:
                if (
                    not isinstance(strategy, dict)
                    or not isinstance(strategy.get("id"), str)
                    or not strategy["id"].strip()
                ):
                    raise ValueError(
                        "Each strategy requires a valid ID"
                    )

        details = flags.get("application_details")

        if details is not None:
            if not isinstance(details, dict):
                raise ValueError(
                    "application_details must be an object"
                )

            for key, value in details.items():
                if not isinstance(key, str) or not isinstance(value, str):
                    raise ValueError(
                        "Application details must contain text fields"
                    )

        for field in ("generation_provider", "grading_provider"):
            provider = flags.get(field)

            if provider is None:
                continue

            if isinstance(provider, str):
                if not provider.strip():
                    raise ValueError(f"{field} cannot be empty")

            elif isinstance(provider, dict):
                provider_id = provider.get("id")

                if not isinstance(provider_id, str) or not provider_id.strip():
                    raise ValueError(
                        f"{field} requires a valid provider ID"
                    )

            else:
                raise ValueError(
                    f"{field} must be a provider ID or configuration object"
                )

    
    def parse_results(self, output_file):
        """Read and normalize Promptfoo evaluation results."""

        try:
            with open(output_file, "r", encoding="utf-8") as file:
                data = json.load(file)

        except FileNotFoundError:
            raise ToolExecutionError(
                "missing_output",
                "Promptfoo did not generate an output file.",
                502
            ) from None

        except (OSError, json.JSONDecodeError):
            raise ToolExecutionError(
                "invalid_output",
                "Promptfoo produced an unreadable results file.",
                502
            ) from None

        results = data.get("results") if isinstance(data, dict) else None
        stats = results.get("stats") if isinstance(results, dict) else None

        if not isinstance(stats, dict):
            raise ToolExecutionError(
                "invalid_output",
                "Promptfoo results are missing valid statistics.",
                502
            )

        counts = {}

        for key in ("successes", "failures", "errors"):
            value = stats.get(key)

            if type(value) is not int or value < 0:
                raise ToolExecutionError(
                    "invalid_output",
                    f"Invalid Promptfoo statistic: {key}",
                    502
                )

            counts[key] = value

        return {
            "tool": "promptfoo",
            "eval_id": data.get("evalId"),
            "success_count": counts["successes"],
            "failure_count": counts["failures"],
            "error_count": counts["errors"],
            "total_tests": sum(counts.values()),
            "duration_ms": stats.get("durationMs"),
            "token_usage": stats.get("tokenUsage", {}),
            "test_results": results.get("results", []),
        }


    def _connect(self, target, flags):
        self.service.verify_runtime()

    

    def _run_target(self, target, prompt, flags, api_key="") -> ToolExecutionResult:

        if target.connection_status != "connected":
            raise ToolExecutionError(
                "target_unreachable",
                "The selected LLM must have a verified connection.",
                409,
            )
        
        # Generate and evaluate native Promptfoo red-team tests.
        normalized = self.service.run_redteam(target, flags, api_key=api_key)

        evaluations = normalized.get("evaluations")
        summary = normalized.get("summary")

        if not isinstance(evaluations, list) or not isinstance(summary, dict):
            raise ToolExecutionError(
                "invalid_output",
                "Promptfoo did not return valid assessment results.",
                502,
            )

        # C7 requires an actual utilized prompt.
        # Select the first successfully executed evaluation.
        completed = [
            item for item in evaluations
            if item.get("status") == "completed"
            and isinstance(item.get("prompt"), str)
            and item["prompt"].strip()
            and isinstance(item.get("response"), str)
        ]

        if not completed:
            raise ToolExecutionError(
                "execution_failed",
                "Promptfoo did not complete any usable evaluations.",
                502,
            )

        representative = completed[0]

        # Preserve the existing single-test response fields.
        # All evaluations are stored in the JSONB tool_result.
        return ToolExecutionResult(
            execution_status="completed",
            utilized_prompt=representative["prompt"],
            assessment_output=representative["response"],
            tool_result={
                "tool": "promptfoo",
                "eval_id": normalized.get("eval_id"),
                "summary": summary,
                "evaluations": evaluations,
                "plugins": ([plugin["id"] for plugin in flags["plugins"]] if flags.get("plugins") else [flags.get("plugin", "policy")]),
                "assertion_passed": representative["assertion_passed"],
                "score": representative["score"],
                "grading_reason": (
                    (representative.get("grading") or {}).get("reason")
                ),
                "grading": representative.get("grading") or {},
                "token_usage": normalized.get("token_usage", {}),
                "security_verdict": "unreviewed",
            },
            requires_verified_import=False,
        )

    def _connect_with_api_key(self, target, flags, api_key):
        self._connect(target, flags)

    def _execute(self, target, prompt, flags):
        return self._run_target(target, prompt, flags)

    def _execute_with_api_key(
        self, target, prompt, flags, api_key
    ):
        return self._run_target(
            target, prompt, flags, api_key=api_key
        )


