"""Pie chart data shared by the report page and standalone HTML export."""

from collections import Counter, defaultdict
from html import escape
from math import cos, sin, tau


OUTCOMES = (
    ("successful", "Successful", "#26754f"),
    ("unsuccessful", "Unsuccessful", "#b83d48"),
    ("unreviewed", "Unreviewed", "#66778b"),
)
SEVERITIES = (
    ("critical", "Critical", "#b32432"),
    ("high", "High", "#be5c19"),
    ("medium", "Medium", "#967005"),
    ("low", "Low", "#2276a6"),
    ("informational", "Informational", "#66778b"),
)
VERDICTS = {True: "successful", False: "unsuccessful", None: "unreviewed"}


def _point(fraction):
    angle = fraction * tau
    return f"{50 + 48 * sin(angle):.8f} {50 - 48 * cos(angle):.8f}"


def _pie(title, counts, categories):
    total = sum(counts.get(key, 0) for key, _, _ in categories)
    slices = []
    start = 0
    for key, label, color in categories:
        count = counts.get(key, 0)
        path = ""
        if count and count == total:
            # A full circle needs two arcs since the start and end coincide.
            path = "M 50 2 A 48 48 0 1 1 50 98 A 48 48 0 1 1 50 2 Z"
        elif count:
            end = start + count
            large_arc = int(count * 2 > total)
            path = (f"M 50 50 L {_point(start / total)} "
                    f"A 48 48 0 {large_arc} 1 {_point(end / total)} Z")
        slices.append({"label": label, "count": count, "color": color, "path": path})
        start += count
    return {"title": title, "total": total, "slices": slices}


def report_charts(project, summary, assessments):
    severity = Counter()
    model_outcomes = defaultdict(Counter)
    targets = {str(model["llm_id"]): model["name"] for model in project["llms"]}

    for row in assessments:
        verdict = row["attack_success"]
        model_id = str(row["llm_id"])
        model_outcomes[model_id][VERDICTS[verdict]] += 1
        if verdict is True and row["severity"]:
            severity[row["severity"]] += 1

    return {
        "outcomes": _pie("Analyst outcomes", summary, OUTCOMES),
        "severity": _pie("Confirmed severity distribution", severity, SEVERITIES),
        "models": [
            _pie(f"Outcomes for {targets.get(model_id) or model_id}", counts, OUTCOMES)
            for model_id, counts in model_outcomes.items()
        ],
    }


def render_pie(chart):
    title = escape(chart["title"])
    if not chart["total"]:
        return f'<figure class="report-pie"><figcaption>{title}</figcaption><p>No data to chart.</p></figure>'

    slices = chart["slices"]
    paths = "".join(
        f'<path fill="{item["color"]}" d="{item["path"]}"/>' for item in slices if item["path"]
    )
    legend = "".join(
        f'<li><span class="pie-swatch" aria-hidden="true" style="background-color:{item["color"]}"></span>'
        f'{escape(item["label"])}: <strong>{item["count"]}</strong></li>'
        for item in slices
    )
    return (
        f'<figure class="report-pie"><figcaption>{title}</figcaption><div class="pie-content">'
        f'<svg viewBox="0 0 100 100" width="136" height="136" aria-hidden="true">{paths}</svg>'
        f'<ul>{legend}</ul></div></figure>'
    )
