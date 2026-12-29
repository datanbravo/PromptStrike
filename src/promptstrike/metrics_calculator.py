
"""SRS 3.2.2.5: Metrics derived from assessment-result records."""

from collections import defaultdict
from collections.abc import Iterable, Mapping


VALID_STATUSES = frozenset({
    "pending",
    "running",
    "completed",
    "failed",
    "timed_out",
    "cancelled",
})

VALID_SEVERITIES = frozenset({
    "critical",
    "high",
    "medium",
    "low",
    "informational",
})


def calculate_metrics(results: Iterable[Mapping]) -> dict:
    """Calculate project metrics from assessment attempts.

    Launched: an assessment no longer pending.

    Assessed LLM: an LLM with at least one completed attempt.

    Exploited LLM: an LLM with at least one successful
    completed attempt.

    SDD C6.3 pass/fail ratio:
        successful / (launched - successful)

    Additional attack success rate:
        successful / completed attempts with explicit verdicts

    An undetermined assessment is excluded from the
    success-rate denominator, but still contributes to
    launched attempts under SDD C6.3.

    Undefined ratios are returned as None (JSON null).
    """

    launched = 0
    successful = 0
    explicit_failures = 0

    assessed_llms = set()
    exploited_llms = set()

    severity_by_llm = defaultdict(
        lambda: defaultdict(int)
    )

    attacks_by_llm = defaultdict(
        lambda: {
            "success": 0,
            "fail": 0,
        }
    )

    for result in results:
        if not isinstance(result, Mapping):
            raise ValueError(
                "Each assessment must be a mapping"
            )

        llm_id = result.get("llm_id")

        if llm_id is None or not str(llm_id).strip():
            raise ValueError(
                "Assessment is missing an LLM ID"
            )

        llm_id = str(llm_id)

        status = result.get("execution_status")

        if status not in VALID_STATUSES:
            raise ValueError(
                "Unsupported assessment execution status"
            )

        verdict = result.get("attack_success")

        if verdict is not None and type(verdict) is not bool:
            raise ValueError(
                "Assessment verdict must be true, false, or null"
            )

        if status != "completed" and verdict is not None:
            raise ValueError(
                "Only completed assessments can have a verdict"
            )

        severity = result.get("severity")

        if (
            severity is not None
            and severity not in VALID_SEVERITIES
        ):
            raise ValueError(
                "Unsupported assessment severity"
            )

        if status == "pending":
            continue

        launched += 1

        if status != "completed":
            continue

        assessed_llms.add(llm_id)

        if severity is not None:
            severity_by_llm[llm_id][severity] += 1

        if verdict is True:
            successful += 1
            exploited_llms.add(llm_id)

            attacks_by_llm[llm_id]["success"] += 1

        elif verdict is False:
            explicit_failures += 1

            attacks_by_llm[llm_id]["fail"] += 1

    non_successful_attempts = launched - successful
    scored_attempts = successful + explicit_failures

    return {
        "total_attacks_launched": launched,

        "total_successful_attacks": successful,

        # Original SDD C6.3 metric.
        "ratio_attack_pass_fail": (
            successful / non_successful_attempts
            if non_successful_attempts
            else None
        ),

        # Original SDD metric.
        "ratio_exploited_llms": (
            len(exploited_llms) / len(assessed_llms)
            if assessed_llms
            else None
        ),

        # New additional metric.
        "attack_success_rate": (
            successful / scored_attempts
            if scored_attempts
            else None
        ),

        "severity_counts_by_llm": {
            llm: dict(sorted(counts.items()))
            for llm, counts in sorted(
                severity_by_llm.items()
            )
        },

        "attack_counts_by_llm": {
            llm: dict(counts)
            for llm, counts in sorted(
                attacks_by_llm.items()
            )
        },
    }
