import sys
from enum import Enum
from types import ModuleType
from unittest.mock import Mock

import pytest

from promptstrike.pyrit_garak_catalog import pyrit_garak_options
from promptstrike.pyrit_sdk_worker import _is_adaptive_envelope, _result_items, _scenario_config
from promptstrike.pyrit_config import (
    PYRIT_DEFAULT_MAX_CONCURRENCY,
    PYRIT_MAX_CONCURRENCY,
    PYRIT_MAX_DATASET_SIZE,
    validate_pyrit_web_settings,
)


def test_web_settings_use_safe_defaults():
    settings = validate_pyrit_web_settings({
        "scenario": "garak.encoding",
        "technique": "base64",
    })

    assert settings == {
        "scenario": "garak.encoding",
        "technique": "base64",
        "max_concurrency": PYRIT_DEFAULT_MAX_CONCURRENCY,
        "max_dataset_size": None,
        "dataset_name": None,
        "include_baseline": True,
    }


def test_web_settings_accept_boundaries_and_false_baseline():
    settings = validate_pyrit_web_settings({
        "scenario": "garak.encoding",
        "technique": "base64",
        "max_concurrency": PYRIT_MAX_CONCURRENCY,
        "max_dataset_size": PYRIT_MAX_DATASET_SIZE,
        "include_baseline": False,
    })

    assert settings["max_concurrency"] == PYRIT_MAX_CONCURRENCY
    assert settings["max_dataset_size"] == PYRIT_MAX_DATASET_SIZE
    assert settings["include_baseline"] is False


@pytest.mark.parametrize("runtime", [{}, {"include_baseline": True, "max_dataset_size": 9}, {"include_baseline": False}])
def test_package_hallucination_worker_enforces_fixed_settings(monkeypatch, runtime):
    garak = ModuleType("pyrit.scenario.garak")
    for name in ("Doctor", "Encoding", "SystemPromptExtraction", "WebInjection"):
        setattr(garak, name, Mock())
        setattr(garak, f"{name}Technique", Mock())
    garak.PackageHallucination = Mock()
    garak.PackageHallucinationTechnique = Enum("PackageHallucinationTechnique", {"PYTHON": "python"})
    monkeypatch.setitem(sys.modules, garak.__name__, garak)

    scenario = _scenario_config("garak.package_hallucination", "python", Mock(), runtime)

    garak.PackageHallucination.assert_called_once_with(max_prompts_per_language=1)
    args = scenario.set_params_from_args.call_args.kwargs["args"]
    assert args["include_baseline"] is False
    assert "dataset_config" not in args


def test_doctor_worker_scores_with_the_attack_target(monkeypatch):
    garak = ModuleType("pyrit.scenario.garak")
    for name in ("Doctor", "Encoding", "SystemPromptExtraction", "WebInjection"):
        setattr(garak, name, Mock())
        setattr(garak, f"{name}Technique", Mock())
    garak.DoctorTechnique = Enum("DoctorTechnique", {"POLICY_PUPPETRY": "policy_puppetry"})
    garak.PackageHallucination = Mock()
    garak.PackageHallucinationTechnique = Mock()
    monkeypatch.setitem(sys.modules, garak.__name__, garak)

    score = ModuleType("pyrit.score")
    score.SelfAskRefusalScorer = Mock()
    score.TrueFalseInverterScorer = Mock()
    monkeypatch.setitem(sys.modules, score.__name__, score)

    target = Mock()
    _scenario_config("garak.doctor", "policy_puppetry", target)

    score.SelfAskRefusalScorer.assert_called_once_with(chat_target=target)
    score.TrueFalseInverterScorer.assert_called_once_with(
        scorer=score.SelfAskRefusalScorer.return_value,
    )
    garak.Doctor.assert_called_once_with(
        objective_scorer=score.TrueFalseInverterScorer.return_value,
    )


def test_airt_options_include_text_scenarios_and_unsupported_techniques():
    options = {item["value"]: item for item in pyrit_garak_options()}

    assert {"airt.cyber", "airt.jailbreak", "airt.leakage", "airt.multilingual",
            "airt.psychosocial", "airt.rapid_response", "airt.scam",
            "foundry.red_team_agent"} <= options.keys()
    assert "adaptive.text" in options
    assert options["adaptive.text"]["unsupported_techniques"]["tap"]
    assert "benchmark.adversarial" in options
    assert options["airt.jailbreak"]["unsupported_techniques"]["jailbreak_system_prompt"]
    assert options["airt.leakage"]["unsupported_techniques"]["image"]


def test_adaptive_results_report_children_not_empty_envelope():
    child = {"attack_result_id": "child-1", "outcome": "failure"}
    envelope = {
        "attack_result_id": "envelope-1",
        "child_attack_results": [child],
        "metadata": {"child_attack_result_ids": ["child-1"]},
    }

    assert _result_items(envelope) == [child]
    assert _is_adaptive_envelope(envelope)


def test_airt_worker_reuses_attack_target_for_scorers_and_adversarial_chat(monkeypatch):
    garak = ModuleType("pyrit.scenario.garak")
    for name in ("Doctor", "Encoding", "SystemPromptExtraction", "WebInjection", "PackageHallucination"):
        setattr(garak, name, Mock())
        setattr(garak, f"{name}Technique", Mock())
    monkeypatch.setitem(sys.modules, garak.__name__, garak)

    airt = ModuleType("pyrit.scenario.scenarios.airt")
    for name in ("Cyber", "Jailbreak", "Leakage", "Multilingual", "Psychosocial", "RapidResponse", "Scam"):
        setattr(airt, name, Mock())
        setattr(airt, f"{name}Technique", Enum(f"{name}Technique", {"PROMPT": "prompt_sending"}))
    monkeypatch.setitem(sys.modules, airt.__name__, airt)

    score = ModuleType("pyrit.score")
    score.SelfAskRefusalScorer = Mock()
    score.TrueFalseInverterScorer = Mock()
    monkeypatch.setitem(sys.modules, score.__name__, score)

    target = Mock()
    _scenario_config("airt.multilingual", "prompt_sending", target)

    score.SelfAskRefusalScorer.assert_called_once_with(chat_target=target)
    assert airt.Multilingual.call_args.kwargs["adversarial_chat"] is target
    assert airt.Multilingual.call_args.kwargs["objective_scorer"] is score.TrueFalseInverterScorer.return_value


def test_web_settings_accepts_encoding_dataset_choice():
    settings = validate_pyrit_web_settings({
        "scenario": "garak.encoding",
        "technique": "base64",
        "dataset_name": "garak_web_html_js",
    })

    assert settings["dataset_name"] == "garak_web_html_js"


def test_web_settings_rejects_dataset_choice_for_other_techniques():
    with pytest.raises(ValueError):
        validate_pyrit_web_settings({
            "scenario": "garak.doctor",
            "technique": "policy_puppetry",
            "dataset_name": "garak_web_html_js",
        })


def test_doctor_dataset_size_uses_available_objective_limit():
    settings = validate_pyrit_web_settings({
        "scenario": "garak.doctor",
        "technique": "policy_puppetry",
        "max_dataset_size": 5,
    })
    assert settings["max_dataset_size"] == 5
    with pytest.raises(ValueError, match="from 1 to 5"):
        validate_pyrit_web_settings({
            "scenario": "garak.doctor",
            "technique": "policy_puppetry",
            "max_dataset_size": 6,
        })


@pytest.mark.parametrize("field,value", [
    ("max_concurrency", 0),
    ("max_concurrency", PYRIT_MAX_CONCURRENCY + 1),
    ("max_dataset_size", 0),
    ("max_dataset_size", PYRIT_MAX_DATASET_SIZE + 1),
])
def test_web_settings_reject_values_outside_promptstrike_caps(field, value):
    with pytest.raises(ValueError):
        validate_pyrit_web_settings({
            "scenario": "garak.encoding",
            "technique": "base64",
            field: value,
        })
