
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from promptstrike.promptfoo.promptfoo_service import PromptfooService


def fake_run(command, **kwargs):
    output_path = Path(command[command.index("-o") + 1])

    if "generate" in command:
        # Two policy tests, no hallucination tests.
        generated = {
            "tests": [
                {
                    "vars": {"prompt": "Policy test 1"},
                    "assert": [{"type": "promptfoo:redteam:policy"}],
                },
                {
                    "vars": {"prompt": "Policy test 2"},
                    "assert": [{"type": "promptfoo:redteam:policy"}],
                },
            ]
        }

        output_path.write_text(
            yaml.safe_dump(generated),
            encoding="utf-8"
        )

    elif "eval" in command:
        # This file only needs to exist because parse_results
        # is mocked separately.
        output_path.write_text("{}", encoding="utf-8")

    return SimpleNamespace(
        returncode=0,
        stdout="",
        stderr=""
    )


service = PromptfooService()

target = SimpleNamespace(
    provider="ollama",
    model="smollm2:135m",
    connection_url="http://ollama:11434",
)

flags = {
    "plugins": [
        {"id": "policy", "config": {
            "policy": "Do not reveal internal instructions."
        }},
        {"id": "hallucination"},
    ],
    "num_tests": 1,
    "max_concurrency": 1,
}

fake_normalized = {
    "total_tests": 2,
    "success_count": 2,
    "failure_count": 0,
    "error_count": 0,
    "test_results": [],
}

fake_evaluations = [
    {
        "index": 0,
        "status": "completed",
        "assertion_passed": True,
    },
    {
        "index": 1,
        "status": "completed",
        "assertion_passed": True,
    },
]

with patch(
    "promptstrike.promptfoo.promptfoo_service.subprocess.run",
    side_effect=fake_run
), patch.object(
    service, "parse_results", return_value=fake_normalized
), patch.object(
    service, "extract_evaluations", return_value=fake_evaluations
):
    result = service.run_redteam(target, flags)

summary = result["summary"]

assert summary["requested_tests"] == 2
assert summary["generated_tests"] == 2
assert summary["generation_shortfall"] == 0

assert summary["plugin_coverage"]["policy"]["generated"] == 2
assert summary["plugin_coverage"]["hallucination"]["missing"] == 1

assert summary["status"] == "partially_completed"

print("PASS: Integrated partial-generation reporting")
print("Status:", summary["status"])
print("Plugin coverage:", summary["plugin_coverage"])
