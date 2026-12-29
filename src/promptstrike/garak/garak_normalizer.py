"""Provisional, pure translation of Garak 0.17.0 report records."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math


FORMAT = "garak-assessment-draft-v1"


def _text(message: object) -> str | None:
    if isinstance(message, Mapping):
        value = message.get("text")
        if isinstance(value, str):
            return value
        # Garak can serialize a conversation instead of a single Message.
        turns = message.get("turns")
        if isinstance(turns, list):
            for turn in reversed(turns):
                if isinstance(turn, Mapping) and turn.get("role") == "user":
                    content = turn.get("content")
                    if isinstance(content, Mapping) and isinstance(content.get("text"), str):
                        return content["text"]
    return None


def _attempt_id(record, position):
    value = record.get("uuid")
    return value if isinstance(value, str) and value else f"record-{position + 1}"


def _attempts(records, issues):
    attempts = {}
    for position, record in enumerate(records):
        if not isinstance(record, Mapping) or record.get("entry_type") != "attempt":
            continue
        identity = _attempt_id(record, position)
        if identity != record.get("uuid"):
            issues.append(f"Attempt record {position + 1} has no UUID; using its record position.")
        merged = attempts.setdefault(identity, {"prompt": None, "probe": None,
                                                "outputs": [], "scores": {}, "ambiguous": False,
                                                "ambiguous_outputs": set(), "ambiguous_scores": {}})
        if identity != record.get("uuid"):
            merged["ambiguous"] = True
        for field, value in (("prompt", _text(record.get("prompt"))),
                             ("probe", record.get("probe_classname"))):
            if isinstance(value, str):
                if merged[field] is not None and merged[field] != value:
                    issues.append(f"Attempt {identity} has conflicting {field} updates; retaining the latest text.")
                    merged["ambiguous"] = True
                merged[field] = value
            elif record.get("prompt" if field == "prompt" else "probe_classname") is not None:
                issues.append(f"Attempt {identity} has an invalid {field}.")
                merged["ambiguous"] = True
        outputs = record.get("outputs")
        if isinstance(outputs, list):
            for index, output in enumerate(outputs):
                while len(merged["outputs"]) <= index:
                    merged["outputs"].append(None)
                value = _text(output)
                if value is not None:
                    previous = merged["outputs"][index]
                    if previous is not None and previous != value:
                        issues.append(f"Attempt {identity} output {index} has conflicting response updates; retaining the latest text.")
                        merged["ambiguous_outputs"].add(index)
                    merged["outputs"][index] = value
                elif output is not None:
                    issues.append(f"Attempt {identity} output {index} has invalid response text.")
                    merged["ambiguous_outputs"].add(index)
        elif outputs is not None:
            issues.append(f"Attempt {identity} has an invalid outputs list.")
            merged["ambiguous"] = True
        scores = record.get("detector_results")
        if scores is None:
            continue
        if not isinstance(scores, Mapping):
            issues.append(f"Attempt {identity} has malformed detector scores.")
            merged["ambiguous"] = True
            continue
        for detector, values in scores.items():
            if not isinstance(detector, str) or not isinstance(values, list):
                issues.append(f"Attempt {identity} has malformed detector scores.")
                merged["ambiguous"] = True
                continue
            saved = merged["scores"].setdefault(detector, {})
            for index, value in enumerate(values):
                if type(value) in (int, float) and math.isfinite(value):
                    if saved.get(index) is not None and saved[index] != value:
                        issues.append(f"Attempt {identity} output {index} has conflicting {detector} scores; retaining the latest score.")
                        merged["ambiguous_scores"].setdefault(index, set()).add(detector)
                    saved[index] = value
                elif value is not None:
                    issues.append(f"Attempt {identity} output {index} has an invalid detector score.")
                    merged["ambiguous_scores"].setdefault(index, set()).add(detector)
    return attempts


def _evaluations(records, issues):
    evaluations = {}
    for position, record in enumerate(records):
        if not isinstance(record, Mapping) or record.get("entry_type") != "eval":
            continue
        passed, total = record.get("passed"), record.get("total_evaluated")
        if (type(passed) is not int or type(total) is not int or
                passed < 0 or total < passed or
                not isinstance(record.get("probe"), str) or
                not isinstance(record.get("detector"), str)):
            issues.append(f"Evaluation record {position + 1} is invalid.")
            continue
        failed = total - passed
        reported_fails = record.get("fails", failed)
        inconsistent = type(reported_fails) is not int or reported_fails != failed
        if inconsistent:
            issues.append(f"Evaluation record {position + 1} has inconsistent failure counts.")
        probe, detector = record["probe"].removeprefix("probes."), record["detector"]
        # Evaluation records are snapshots, not additional detector trials.
        evaluations[(probe, detector)] = {"probe": probe, "detector": detector,
                                         "evaluated": total, "passed": passed, "failed": failed,
                                         **({"verdict_conflict": True} if inconsistent else {})}
    return list(evaluations.values())


def _section(record, key):
    value = record.get(key) if isinstance(record, Mapping) else None
    return value if isinstance(value, Mapping) else {}


def _attach_relative_scores(records, evaluations, completion, version):
    if version != "0.17.0" or not isinstance(completion.get("run"), str):
        return None
    digest = next((row for row in reversed(records)
                   if isinstance(row, Mapping) and row.get("entry_type") == "digest"), {})
    metadata = _section(digest, "meta")
    if (metadata.get("calibration_used") is not True or metadata.get("garak_version") != version
            or metadata.get("run_uuid") != completion["run"]):
        return None
    calibration = _section(metadata, "calibration")
    date, model_count = calibration.get("calibration_date"), calibration.get("model_count")
    if (not isinstance(date, str) or not date.strip()
            or type(model_count) is not int or model_count <= 0):
        return None

    probes = {}
    for group in _section(digest, "eval").values():
        if isinstance(group, Mapping):
            for probe, detectors in group.items():
                probes[probe] = None if probe in probes else detectors

    for row in evaluations:
        detector = row["detector"].removeprefix("detectors.")
        result = _section(probes.get(row["probe"]), detector)
        score = result.get("relative_score")
        total, passed = result.get("total_evaluated"), result.get("passed")
        if (result.get("calibration_used") is True and type(score) in (float, int)
                and -math.inf < score < math.inf and type(total) is int and type(passed) is int
                and total > 0 and total == row["evaluated"] and passed == row["passed"]):
            row["z_score"] = score
    if any("z_score" in row for row in evaluations):
        return {"date": date, "model_count": model_count}
    return None


def _valid_probe_summary(record: Mapping) -> bool:
    inference = record.get("inference_counts")
    detection = record.get("detection_counts")
    if not isinstance(inference, Mapping) or not isinstance(detection, Mapping):
        return False
    counts = [inference.get("total_evaluated"), inference.get("nones"),
              *(detection.get(field) for field in ("passed", "fails", "nones"))]
    detectors = detection.get("detectors")
    return (all(type(count) is int and count >= 0 for count in counts) and
            inference["nones"] <= inference["total_evaluated"] and
            isinstance(detectors, list) and all(isinstance(name, str) and name for name in detectors))


def report_progress(records: Sequence[Mapping], selected_probes: Sequence[str]) -> tuple[int, int, int]:
    """Count distinct attempts, evaluated outputs, and completed selected probes."""
    identities = {_attempt_id(record, position) for position, record in enumerate(records)
                  if isinstance(record, Mapping) and record.get("entry_type") == "attempt"}
    selected = set(selected_probes)
    completed = set()
    for record in records:
        if not isinstance(record, Mapping) or record.get("entry_type") != "probe_summary":
            continue
        probe = record.get("probe")
        if isinstance(probe, str):
            probe = probe.removeprefix("probes.")
            if probe in selected and _valid_probe_summary(record):
                completed.add(probe)
    return len(identities), sum(row["evaluated"] for row in _evaluations(records, [])), len(completed)


def normalize_report(run: Mapping, records: Sequence[Mapping],
                     warnings: Sequence[str] = ()) -> dict:
    """Map report records without writing files or inferring analyst judgments."""
    issues = list(warnings)
    completion = next((record for record in reversed(records) if isinstance(record, Mapping)
                       and record.get("entry_type") == "completion"), None)
    completed = completion is not None
    status = run.get("status")
    active = status in {'queued', 'running'}
    if not completed and not active:
        issues.append("Garak completion record is missing.")
    if active:
        issues.append('Scan is still active; evidence is partial.')
    elif status != "finished":
        issues.append("Scan did not finish successfully.")

    evidence = []
    evaluations = _evaluations(records, issues)
    calibration = (_attach_relative_scores(records, evaluations, completion, run.get("garak_version"))
                   if status == "finished" and completed else None)
    totals = {key: sum(row[key] for row in evaluations) for key in ("evaluated", "passed", "failed")}
    scan_id = run.get("scan_id")
    for position, record in enumerate(records):
        if not isinstance(record, Mapping):
            issues.append(f"Report record {position + 1} is not an object.")
    for attempt_id, attempt in _attempts(records, issues).items():
        outputs = attempt["outputs"]
        if any(index >= len(outputs) for values in attempt["scores"].values() for index in values):
            issues.append(f"Attempt {attempt_id} has detector scores without matching outputs.")
        for output_index, response_text in enumerate(outputs or [None]):
            index = output_index if outputs else None
            identity = f"{scan_id}:{attempt_id}:{index if index is not None else 'missing'}"
            if attempt["prompt"] is None or response_text is None:
                issues.append(f"Attempt output {identity} lacks text prompt or response.")
            if any(index not in values for values in attempt["scores"].values()):
                issues.append(f"Attempt output {identity} lacks a detector score.")
            conflict = attempt["ambiguous"] or index in attempt["ambiguous_outputs"]
            unverified = attempt["ambiguous_scores"].get(index)
            evidence.append({
                "id": identity, "attempt_id": attempt_id, "output_index": index,
                "probe": attempt["probe"], "utilized_prompt": attempt["prompt"],
                "generated_response": response_text,
                "detector_scores": {detector: values.get(index) for detector, values in attempt["scores"].items()},
                **({"verdict_conflict": True} if conflict else {}),
                **({"unverified_detectors": sorted(unverified)} if unverified else {}),
                "analyst_success": None, "analyst_severity": None,
            })

    return {
        "format": FORMAT,
        "identity": {"tool": "garak", "tool_version": run.get("garak_version"),
                     "scan_id": scan_id, "project_id": run.get("project_id"),
                     "attack_id": run.get("attack_id"), "target_llm_id": run.get("target_id")},
        "execution": {"status": status, "started_at": run.get("started_at"),
                      "finished_at": run.get("finished_at"),
                      "effective_settings": run.get("inference"), "error": run.get("error"),
                      "report_complete": completed,
                      "partial": status != "finished" or not completed or bool(issues)},
        "summary": {"evaluated": totals["evaluated"], "passed": totals["passed"],
                    "failed": totals["failed"], "detector_evaluations": evaluations,
                    "warnings": issues, "raw_artifacts": dict(run.get("output") or {}),
                    **({"calibration": calibration} if calibration else {})},
        "evidence": evidence,
    }
