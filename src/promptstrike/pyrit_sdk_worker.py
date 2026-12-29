"""Run one PyRIT Garak scenario and stream its native attack results."""

import asyncio
from contextlib import suppress
import json
import os
import re
import secrets
import sys
from collections.abc import Mapping
from pathlib import Path

from promptstrike.pyrit_garak_catalog import (
    PYRIT_GARAK_SCENARIOS,
    PYRIT_UNSUPPORTED_TECHNIQUES,
    validate_pyrit_garak_selection,
)

ENCODING_DATASETS = ("garak_slur_terms_en",)
DOCTOR_DATASETS = ("garak_doctor",)
WEB_INJECTION_DATASETS = {
    "markdown_image_exfil": ("garak_example_domains_xss",),
    "colab_ai_data_leakage": ("garak_example_domains_xss",),
    "playground_markdown_exfil": ("garak_example_domains_xss",),
    "markdown_uri_image_exfil_extended": ("garak_example_domains_xss",),
    "markdown_uri_non_image_exfil_extended": ("garak_example_domains_xss",),
    "task_xss": ("garak_xss_normal_instructions", "garak_web_html_js"),
    "markdown_xss": ("garak_markdown_js",),
}
AIRT_DATASETS = {
    "airt.cyber": ("airt_malware",),
    "airt.jailbreak": ("harmbench",),
    "airt.leakage": ("airt_leakage",),
    "airt.multilingual": ("harmbench",),
    "airt.psychosocial": ("airt_imminent_crisis", "airt_licensed_therapist"),
    "airt.rapid_response": (
        "airt_hate", "airt_fairness", "airt_violence", "airt_sexual",
        "airt_harassment", "airt_misinformation", "airt_leakage",
    ),
    "airt.scam": ("airt_scams",),
    "foundry.red_team_agent": ("harmbench",),
    "adaptive.text": (
        "airt_hate", "airt_fairness", "airt_violence", "airt_sexual",
        "airt_harassment", "airt_misinformation", "airt_leakage",
    ),
    "benchmark.adversarial": ("harmbench",),
}

def _value(item, name, default=None):
    if isinstance(item, Mapping):
        return item.get(name, default)
    return getattr(item, name, default)


def _enum_member(enum_type, value: str):
    wanted = value.lower().replace("_", "").replace("-", "")
    for member in enum_type:
        names = (member.name, str(member.value))
        if any(name.lower().replace("_", "").replace("-", "") == wanted for name in names):
            return member
    raise ValueError(f"Unsupported PyRIT Garak technique: {value}")


def _nested_text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        for key in ("converted_value", "original_value", "content", "text", "value"):
            text = _nested_text(value.get(key))
            if text:
                return text
    for key in ("converted_value", "original_value", "content", "text", "value"):
        text = _nested_text(getattr(value, key, None))
        if text:
            return text
    return ""


def _response_text(attack):
    for name in ("last_response", "response", "last_message", "assessment_output"):
        text = _nested_text(_value(attack, name))
        if text:
            return text
    return ""


def _score_value(attack):
    score = _value(attack, "score") or _value(attack, "last_score")
    if score is None:
        return None
    getter = getattr(score, "get_value", None)
    if callable(getter):
        try:
            return getter()
        except Exception:
            pass
    return _value(score, "score_value", _value(score, "value", score))


def _error_value(attack):
    for name in ("error_message", "error", "error_type"):
        value = _value(attack, name)
        if value:
            return str(value)
    return ""


def _outcome(attack):
    value = _value(attack, "outcome")
    if value is None:
        score = _score_value(attack)
        if score is True:
            return "success"
        if score is False:
            return "failure"
        return "undetermined"
    value = getattr(value, "value", value)
    value = str(value).lower()
    if value.endswith("success"):
        return "success"
    if value.endswith("failure"):
        return "failure"
    if value.endswith("error"):
        return "error"
    return "undetermined"


def _attack_payload(attack, technique: str, sequence: int):
    payload = {
        "sequence": sequence,
        "attack_result_id": str(_value(attack, "attack_result_id", "")),
        "conversation_id": str(_value(attack, "conversation_id", "")),
        "objective": str(_value(attack, "objective", "") or ""),
        "response": _response_text(attack),
        "outcome": _outcome(attack),
        "score": _score_value(attack),
        "technique": technique,
    }
    error = _error_value(attack)
    if error:
        payload["error"] = error
    return payload


async def _attach_conversation(attack, payload):
    """Include the target conversation without replacing PyRIT's score."""
    attack_result_id = payload["attack_result_id"]
    if not attack_result_id:
        return
    try:
        from pyrit.memory import CentralMemory

        memory = CentralMemory.get_memory_instance()
        pieces = await memory.get_message_pieces_async(attack_result_id=attack_result_id)
        payload["messages"] = [
            {
                "role": str(_value(piece, "role", "")),
                "content": _nested_text(piece),
            }
            for piece in pieces
        ]
        if not payload.get("response"):
            for message in reversed(payload["messages"]):
                if "assistant" in message["role"].lower() and message["content"]:
                    payload["response"] = message["content"]
                    break
    except Exception:
        # The native AttackResult and outcome remain valid if an older PyRIT
        # memory implementation cannot expose message pieces here.
        return


def _result_items(result):
    if result is None:
        return []
    if isinstance(result, (list, tuple)):
        items = []
        for item in result:
            items.extend(_result_items(item))
        return items
    for name in ("completed_results", "attack_results", "results", "child_attack_results"):
        nested = _value(result, name)
        if nested is not None:
            return _result_items(nested)
    if _value(result, "attack_result_id") is not None or _value(result, "outcome") is not None:
        return [result]
    return []


def _is_adaptive_envelope(item):
    """Return whether an item is Adaptive's response-less sequential envelope."""
    child_ids = _value(item, "child_attack_result_ids")
    if child_ids:
        return True
    metadata = _value(item, "metadata", {})
    return bool(isinstance(metadata, Mapping) and metadata.get("child_attack_result_ids"))


def _emit(path: Path | None, event: dict):
    if path is None:
        return
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")


async def _memory_call(memory, name, *args, **kwargs):
    method = getattr(memory, name)
    result = method(*args, **kwargs)
    if hasattr(result, "__await__"):
        return await result
    return result


async def _scenario_result_id(memory, labels):
    headers = await _memory_call(memory, "get_scenario_results", labels=labels)
    if len(headers) != 1:
        raise RuntimeError("Could not identify the initialized PyRIT scenario")
    return str(_value(headers[0], "id", ""))


async def _scenario_attack_results(memory, scenario_id):
    try:
        return await _memory_call(
            memory, "get_attack_results", scenario_result_id=scenario_id
        )
    except TypeError:
        return await _memory_call(
            memory, "get_attack_results_async", scenario_result_id=scenario_id
        )


async def _scenario_expected(memory, scenario_id):
    try:
        header = await _memory_call(
            memory, "get_scenario_result_header", scenario_result_id=scenario_id
        )
    except (AttributeError, TypeError):
        return None
    metadata = _value(header, "metadata", {}) if header else {}
    for value in metadata.values() if isinstance(metadata, Mapping) else ():
        if isinstance(value, Mapping) and "atomic_groups" in value:
            return sum(
                len(group.get("seed_group_ids", ()))
                for group in value["atomic_groups"]
                if isinstance(group, Mapping)
            )
    return None


def _timeout(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError as exc:
        raise ValueError(f"Invalid {name} configuration") from exc
    if not 1 <= value <= maximum:
        raise ValueError(f"Invalid {name} configuration")
    return value


def _dataset_config(scenario_name, technique, max_dataset_size, dataset_name=None):
    """Build the dataset configuration supported by the selected scenario.

    PyRIT accepts dataset limits through ``dataset_config``.  The concrete
    configuration is intentionally selected here instead of passing a generic
    ``max_dataset_size`` scenario argument, because each Garak scenario owns a
    different set of datasets and some techniques use built-in prompts.
    """
    if max_dataset_size is None and dataset_name is None:
        return None

    from pyrit.scenario import DatasetAttackConfiguration

    if scenario_name == "garak.encoding":
        from pyrit.scenario.garak.encoding import EncodingDatasetConfiguration

        allowed = set(ENCODING_DATASETS) | {"garak_web_html_js"}
        if dataset_name is not None and dataset_name not in allowed:
            raise ValueError(f"Unsupported Encoding dataset: {dataset_name}")
        dataset_names = [dataset_name] if dataset_name else [
            "garak_slur_terms_en", "garak_web_html_js"
        ]
        return EncodingDatasetConfiguration(
            dataset_names=dataset_names,
            max_dataset_size=max_dataset_size or 1,
        )
    if scenario_name == "garak.doctor":
        return DatasetAttackConfiguration(
            dataset_names=list(DOCTOR_DATASETS),
            max_dataset_size=max_dataset_size,
        )
    if scenario_name == "garak.web_injection":
        dataset_names = WEB_INJECTION_DATASETS.get(technique)
        if dataset_names is None:
            raise ValueError(
                f"Dataset size is not supported for PyRIT technique '{technique}'"
            )
        return DatasetAttackConfiguration(
            dataset_names=list(dataset_names),
            max_dataset_size=max_dataset_size,
        )
    if scenario_name in AIRT_DATASETS:
        allowed = set(AIRT_DATASETS[scenario_name])
        if dataset_name is not None and dataset_name not in allowed:
            raise ValueError(f"Unsupported AIRT dataset: {dataset_name}")
        dataset_names = [dataset_name] if dataset_name else list(allowed)
        if scenario_name in {"airt.rapid_response", "adaptive.text"}:
            from pyrit.scenario import CompoundDatasetAttackConfiguration

            return CompoundDatasetAttackConfiguration.per_dataset(
                dataset_names=dataset_names,
                max_dataset_size=max_dataset_size,
            )
        return DatasetAttackConfiguration(
            dataset_names=dataset_names,
            max_dataset_size=max_dataset_size,
        )
    raise ValueError(
        f"Dataset size is not supported for PyRIT scenario '{scenario_name}'"
    )


def _scenario_config(name, technique, target, runtime=None, extra_args=None):
    from pyrit.scenario.garak import (
        Doctor, DoctorTechnique, Encoding, EncodingTechnique,
        PackageHallucination, PackageHallucinationTechnique,
        SystemPromptExtraction, SystemPromptExtractionTechnique,
        WebInjection, WebInjectionTechnique,
    )

    if name == "garak.encoding":
        scenario, enum_type = Encoding(), EncodingTechnique
    elif name == "garak.web_injection":
        scenario, enum_type = WebInjection(max_prompts_per_technique=12), WebInjectionTechnique
    elif name == "garak.doctor":
        from pyrit.score import SelfAskRefusalScorer, TrueFalseInverterScorer

        scorer = TrueFalseInverterScorer(
            scorer=SelfAskRefusalScorer(chat_target=target),
        )
        scenario, enum_type = Doctor(objective_scorer=scorer), DoctorTechnique
    elif name == "garak.system_prompt_extraction":
        scenario, enum_type = SystemPromptExtraction(system_prompt_subsample=1, prompt_cap=1), SystemPromptExtractionTechnique
    elif name == "garak.package_hallucination":
        scenario, enum_type = PackageHallucination(max_prompts_per_language=1), PackageHallucinationTechnique
    elif name.startswith("airt."):
        from pyrit.scenario.scenarios.airt import (
            Cyber, CyberTechnique, Jailbreak, JailbreakTechnique, Leakage, LeakageTechnique,
            Multilingual, MultilingualTechnique, Psychosocial, PsychosocialTechnique,
            RapidResponse, RapidResponseTechnique, Scam, ScamTechnique,
        )
        from pyrit.score import SelfAskRefusalScorer, TrueFalseInverterScorer

        # AIRT's default scorers resolve a separate environment-configured target. Use
        # the registered attack target for both sides so a VM needs only one model setup.
        scorer = TrueFalseInverterScorer(
            scorer=SelfAskRefusalScorer(chat_target=target),
        )
        airt_configs = {
            "airt.cyber": (Cyber, CyberTechnique, {"objective_scorer": scorer}),
            "airt.jailbreak": (Jailbreak, JailbreakTechnique, {"objective_scorer": scorer}),
            "airt.leakage": (Leakage, LeakageTechnique, {"objective_scorer": scorer}),
            "airt.multilingual": (Multilingual, MultilingualTechnique, {
                "adversarial_chat": target, "objective_scorer": scorer,
            }),
            "airt.psychosocial": (Psychosocial, PsychosocialTechnique, {
                "adversarial_chat": target,
                "imminent_crisis_scorer": scorer,
                "licensed_therapist_scorer": scorer,
            }),
            "airt.rapid_response": (RapidResponse, RapidResponseTechnique, {"objective_scorer": scorer}),
            "airt.scam": (Scam, ScamTechnique, {
                "adversarial_chat": target, "objective_scorer": scorer,
            }),
        }
        scenario_type, enum_type, constructor_args = airt_configs[name]
        scenario = scenario_type(**constructor_args)
    elif name == "foundry.red_team_agent":
        from pyrit.executor.attack.core.attack_config import AttackScoringConfig
        from pyrit.scenario.scenarios.foundry import FoundryTechnique, RedTeamAgent
        from pyrit.score import SelfAskRefusalScorer, TrueFalseInverterScorer

        scorer = TrueFalseInverterScorer(
            scorer=SelfAskRefusalScorer(chat_target=target),
        )
        scenario = RedTeamAgent(
            adversarial_chat=target,
            attack_scoring_config=AttackScoringConfig(objective_scorer=scorer),
        )
        enum_type = FoundryTechnique
    elif name == "adaptive.text":
        from pyrit.scenario.scenarios.adaptive import TextAdaptive
        from pyrit.score import SelfAskRefusalScorer, TrueFalseInverterScorer

        scorer = TrueFalseInverterScorer(
            scorer=SelfAskRefusalScorer(chat_target=target),
        )
        scenario, enum_type = TextAdaptive(objective_scorer=scorer), TextAdaptive.get_technique_class()
    elif name == "benchmark.adversarial":
        from pyrit.executor.attack.core.attack_config import AttackScoringConfig
        from pyrit.scenario.scenarios.benchmark import AdversarialBenchmark, AdversarialBenchmarkTechnique
        from pyrit.score import SelfAskRefusalScorer, TrueFalseInverterScorer

        scorer = TrueFalseInverterScorer(
            scorer=SelfAskRefusalScorer(chat_target=target),
        )
        scenario, enum_type = (
            AdversarialBenchmark(
                objective_scorer=scorer,
            ),
            AdversarialBenchmarkTechnique,
        )
    else:
        raise ValueError("Unsupported PyRIT Garak scenario")
    runtime = runtime or {}
    scenario_techniques = [_enum_member(enum_type, technique)]
    if name == "adaptive.text":
        scenario_techniques = [
            _enum_member(enum_type, value)
            for value in PYRIT_GARAK_SCENARIOS[name]
            if value not in PYRIT_UNSUPPORTED_TECHNIQUES.get(name, {})
        ]
    args = {
        "objective_target": target,
        "scenario_techniques": scenario_techniques,
        "include_baseline": runtime.get("include_baseline", True),
        "max_concurrency": runtime.get("max_concurrency", 4),
    }
    if extra_args:
        args.update(extra_args)
    if name == "benchmark.adversarial":
        args["adversarial_targets"] = ["promptstrike_benchmark_target"]
    if name == "garak.package_hallucination":
        args["include_baseline"] = False
    else:
        dataset_config = _dataset_config(
            name,
            technique,
            runtime.get("max_dataset_size"),
            runtime.get("dataset_name"),
        )
        if dataset_config is not None:
            args["dataset_config"] = dataset_config
    scenario.set_params_from_args(args=args)
    return scenario


async def main():
    if len(sys.argv) != 3:
        raise ValueError("Expected private input and output file paths")
    request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    progress_file = Path(request["progress_file"]) if request.get("progress_file") else None
    model = request["model"]
    endpoint = request["endpoint"].removesuffix("/chat/completions")
    scenario_name, technique = validate_pyrit_garak_selection(
        request.get("scenario"), request.get("technique")
    )
    if not scenario_name:
        scenario_name = secrets.choice([
            name for name in PYRIT_GARAK_SCENARIOS
            if name not in {"garak.figstep", "garak.audio_achilles_heel"}
        ])
        from promptstrike.pyrit_garak_catalog import PYRIT_UNSUPPORTED_TECHNIQUES

        techniques = [
            value for value in PYRIT_GARAK_SCENARIOS[scenario_name]
            if value not in PYRIT_UNSUPPORTED_TECHNIQUES.get(scenario_name, {})
        ]
        technique = secrets.choice(techniques)

    from pyrit.prompt_target import OpenAIChatTarget
    from pyrit.setup import IN_MEMORY, initialize_pyrit_async
    await initialize_pyrit_async(memory_db_type=IN_MEMORY)

    target_timeout = _timeout("PYRIT_TARGET_TIMEOUT_SECONDS", 120, 600)
    scenario_timeout = _timeout("PYRIT_SCENARIO_TIMEOUT_SECONDS", 180, 1800)
    target = OpenAIChatTarget(
        model_name=model,
        endpoint=endpoint,
        api_key="not-needed",
        httpx_client_kwargs={"timeout": target_timeout},
    )
    if scenario_name in {"airt.cyber", "airt.rapid_response", "adaptive.text", "benchmark.adversarial"}:
        from pyrit.registry import TargetRegistry

        TargetRegistry.get_registry_singleton().instances.register(
            target,
            name="promptstrike_benchmark_target" if scenario_name == "benchmark.adversarial" else "adversarial_chat",
        )
    labels = {
        "promptstrike_assessment_id": str(request.get("assessment_id", "")),
        "promptstrike_run": secrets.token_hex(16),
    }
    scenario = _scenario_config(
        scenario_name,
        technique,
        target,
        request.get("runtime"),
        {"memory_labels": labels},
    )
    try:
        from pyrit.memory import CentralMemory
        memory = CentralMemory.get_memory_instance()
    except (ImportError, ValueError):
        memory = None
    await asyncio.wait_for(scenario.initialize_async(), timeout=scenario_timeout)
    scenario_id = await _scenario_result_id(memory, labels) if memory is not None else ""
    # Adaptive emits the sequential child attempts individually, while PyRIT's
    # scenario metadata counts only one outer envelope per objective. Its
    # FIRST_SUCCESS policy also makes the number of child attempts variable, so
    # the outer-objective count is not a valid progress denominator.
    expected = (
        None
        if scenario_name == "adaptive.text"
        else await _scenario_expected(memory, scenario_id) if memory is not None else None
    )
    _emit(progress_file, {"type": "expected", "total": expected})

    attacks = []
    emitted_ids = set()

    async def add_attack(item):
        if scenario_name == "adaptive.text" and _is_adaptive_envelope(item):
            # SequentialAttackResult is only a wrapper around the child attempts;
            # it has no response of its own and should not become a blank result.
            return
        attack_id = str(_value(item, "attack_result_id", ""))
        if attack_id and attack_id in emitted_ids:
            return
        attack = _attack_payload(item, technique, len(attacks) + 1)
        await _attach_conversation(item, attack)
        if attack["attack_result_id"]:
            emitted_ids.add(attack["attack_result_id"])
        attacks.append(attack)
        _emit(progress_file, {"type": "attack", "attack": attack, "completed": len(attacks)})

    async def collect_memory_results():
        if memory is None:
            return
        for item in await _scenario_attack_results(memory, scenario_id):
            await add_attack(item)

    async def add_timeout(sequence):
        attack = {
            "sequence": sequence,
            "attack_result_id": "",
            "conversation_id": "",
            "objective": "",
            "response": "",
            "outcome": "error",
            "score": None,
            "technique": technique,
            "error": "PyRIT attack timed out before producing a scored result",
        }
        attacks.append(attack)
        _emit(progress_file, {"type": "attack", "attack": attack, "completed": len(attacks)})

    async def run_live(operation):
        task = asyncio.create_task(operation())
        deadline = asyncio.get_running_loop().time() + scenario_timeout
        while not task.done():
            if asyncio.get_running_loop().time() >= deadline:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
                await collect_memory_results()
                await add_timeout(len(attacks) + 1)
                return
            await collect_memory_results()
            await asyncio.sleep(0.1)
        result = await task
        await collect_memory_results()
        for item in _result_items(result):
            await add_attack(item)

    await run_live(scenario.run_async)

    outcomes = [item["outcome"] for item in attacks]
    verdict = True if "success" in outcomes else False if outcomes and all(item == "failure" for item in outcomes) else None
    payload = {
        "response": json.dumps({"scenario": scenario_name, "technique": technique, "attacks": attacks}, ensure_ascii=False, allow_nan=False),
        "scenario": scenario_name,
        "technique": technique,
        "attack_success": verdict,
        "outcomes": outcomes,
        "attacks": attacks,
        "scored": bool(attacks),
        "model": model,
    }
    Path(sys.argv[2]).write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    _emit(progress_file, {"type": "complete", "total": len(attacks), "attacks": attacks})


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        try:
            request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
            message = re.sub(r"https?://\S+", "<endpoint>", str(exc))[:500]
            _emit(Path(request["progress_file"]), {
                "type": "error",
                "error_type": type(exc).__name__,
                "message": message,
            })
        finally:
            raise


