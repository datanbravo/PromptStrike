"""PyRIT scan settings and validation for database-backed LLM targets."""

import os
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Mapping
from uuid import UUID

from .pyrit_garak_catalog import PYRIT_SCENARIO_MAX_DATASET_SIZE

SUPPORTED_SCENARIOS = frozenset({"garak.encoding"})
SUPPORTED_TARGETS = frozenset({"openai_chat"})
SUPPORTED_TECHNIQUES = frozenset({"base64"})
PYRIT_DEFAULT_MAX_CONCURRENCY = 4
PYRIT_MAX_CONCURRENCY = 64
PYRIT_MAX_DATASET_SIZE = 10_000


@dataclass(frozen=True)
class PyritScanConfig:
    project_id: int
    attack_id: UUID
    llm_id: UUID
    scenario: str = "garak.encoding"
    target: str = "openai_chat"
    techniques: tuple[str, ...] = ("base64",)
    max_concurrency: int = 1

    def __post_init__(self):
        if type(self.project_id) is not int or not 0 < self.project_id <= 9223372036854775807:
            raise ValueError("Project ID must be a positive bigint")
        if not isinstance(self.attack_id, UUID) or not isinstance(self.llm_id, UUID):
            raise ValueError("Attack and LLM IDs must be UUIDs")
        if not isinstance(self.scenario, str) or self.scenario not in SUPPORTED_SCENARIOS:
            raise ValueError("Unsupported PyRIT scenario")
        if not isinstance(self.target, str) or self.target not in SUPPORTED_TARGETS:
            raise ValueError("Unsupported PyRIT target alias")
        if not isinstance(self.techniques, tuple) or not self.techniques or any(
            not isinstance(value, str) or value not in SUPPORTED_TECHNIQUES
            for value in self.techniques
        ):
            raise ValueError("Unsupported PyRIT strategies")
        if type(self.max_concurrency) is not int or not 1 <= self.max_concurrency <= 2:
            raise ValueError("PyRIT concurrency must be 1 or 2")


def validate_pyrit_web_settings(settings: Mapping) -> dict:
    """Validate native Garak scenario settings passed through the web UI."""
    if not isinstance(settings, Mapping):
        raise ValueError("PyRIT execution parameters must be an object")
    scenario = settings.get("scenario")
    technique = settings.get("technique")
    if scenario is not None or technique is not None:
        from .pyrit_garak_catalog import validate_pyrit_garak_selection
        validate_pyrit_garak_selection(scenario, technique)
    concurrency = settings.get("max_concurrency", PYRIT_DEFAULT_MAX_CONCURRENCY)
    if type(concurrency) is not int or not 1 <= concurrency <= PYRIT_MAX_CONCURRENCY:
        raise ValueError(f"PyRIT concurrency must be an integer from 1 to {PYRIT_MAX_CONCURRENCY}")
    dataset_size = settings.get("max_dataset_size")
    dataset_limit = PYRIT_MAX_DATASET_SIZE
    dataset_limit = PYRIT_SCENARIO_MAX_DATASET_SIZE.get(scenario, dataset_limit)
    if dataset_size is not None and (
        type(dataset_size) is not int or not 1 <= dataset_size <= dataset_limit
    ):
        raise ValueError(f"PyRIT dataset size must be null or an integer from 1 to {dataset_limit}")
    include_baseline = settings.get("include_baseline", True)
    if type(include_baseline) is not bool:
        raise ValueError("PyRIT include_baseline must be true or false")
    dataset_name = settings.get("dataset_name")
    if dataset_name is not None:
        from .pyrit_garak_catalog import pyrit_dataset_options
        allowed_datasets = {
            option["value"]
            for option in pyrit_dataset_options(scenario, technique)
        }
        if dataset_name not in allowed_datasets:
            raise ValueError("Dataset is not available for the selected PyRIT scenario and technique")
    return {
        "scenario": scenario,
        "technique": technique,
        "max_concurrency": concurrency,
        "max_dataset_size": dataset_size,
        "include_baseline": include_baseline,
        "dataset_name": dataset_name,
    }


def configure_pyrit_execution(config: PyritScanConfig) -> list[str]:
    """C16: return only CLI options verified in the repository README.

    Recheck --help on the actual VM. Do not add unsupported `run`,
    `--techniques`, or retry flags from a different scanner release.
    """
    if not isinstance(config, PyritScanConfig):
        raise ValueError("PyRIT scan configuration is required")
    return [
        "--target", config.target,
        "--strategies", *config.techniques,
        "--max-dataset-size", "1",
        "--max-concurrency", str(config.max_concurrency),
    ]


@dataclass(frozen=True)
class PyritModelProfile:
    llm_id: UUID
    model: str
    provider: str
    connection_url: str
    backend_config_file: Path | None
    target: str = "openai_chat"
    name: str = ""


def select_pyrit_model_profile(llm: Mapping, *, require_backend_config: bool = True) -> PyritModelProfile:
    """Validate the selected connected project record for PyRIT.

    The target model and endpoint come from the database row, not process-wide
    model-selection variables. API keys remain transient connection-test input.
    """
    if not isinstance(llm, Mapping):
        raise ValueError("An LLM registration is required")
    try:
        llm_id = UUID(str(llm["llm_id"]))
    except (ValueError, TypeError, KeyError) as exc:
        raise ValueError("Invalid registered LLM ID") from exc
    name, model, provider, url = (llm.get("name"), llm.get("model"),
                                  llm.get("provider"), llm.get("connection_url"))
    if not all(isinstance(value, str) and value.strip()
               for value in (name, model, provider, url)):
        raise ValueError("Registered LLM lacks name/model/provider/endpoint")

    # Team 13 maintains connection_status on the registered LLM record.
    # Team 10's PyritPrompter must forward that status during target selection.
    if llm.get("connection_status") != "connected":
        raise RuntimeError("Run the LLM connection test before launching PyRIT")

    config_file = os.getenv("PYRIT_BACKEND_CONFIG_FILE", "")
    if require_backend_config and not config_file:
        raise RuntimeError("Operator has not configured an active PyRIT backend profile")
    file_path = Path(config_file) if require_backend_config else None
    if require_backend_config and (not file_path.is_absolute() or not file_path.is_file()):
        raise RuntimeError("PyRIT backend config file is not available on this host")
    return PyritModelProfile(llm_id, model, provider, url, file_path, name=name)
