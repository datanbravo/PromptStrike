"""Cumulative reports from one database snapshot, with no inferred verdicts."""

from collections import Counter
from base64 import b64encode
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
import json
import re
from xml.etree.ElementTree import Element, SubElement, tostring

from fastapi.encoders import jsonable_encoder
from psycopg.rows import dict_row

from .api.db import get_connection
from .metrics_calculator import calculate_metrics
from .report_charts import render_pie, report_charts


PROJECT_FIELDS = (
    "project_id", "project_name", "assessment_name", "assessment_type",
    "description", "analyst_initials", "start_date", "end_date",
    "target_environment", "risk_level", "attack_mode",
)
ASSESSMENT_FIELDS = (
    "assessment_id", "attack_id", "llm_id", "attack_name", "utilized_prompt",
    "assessment_output", "attack_success", "severity", "execution_status",
    "assessed_at", "updated_at", "tool",
)


class ReportRepository:
    def __init__(self, connection_factory=None):
        self.connection_factory = connection_factory or get_connection

    def read(self, project_id):
        # All three reads see the same committed project, targets and evidence.
        with self.connection_factory() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cur.execute("SELECT * FROM projects WHERE project_id=%s", (project_id,))
            project = cur.fetchone()
            if project is None:
                return None
            cur.execute("""
                SELECT l.llm_id, l.name, l.provider, l.model, l.connection_status
                FROM project_llms pl JOIN llm_connections l USING (llm_id)
                WHERE pl.project_id=%s ORDER BY l.name, l.llm_id
            """, (project_id,))
            project["llms"] = cur.fetchall()
            cur.execute("""
                SELECT r.assessment_id, r.attack_id, r.llm_id, a.attack_name,
                       r.utilized_prompt, r.assessment_output, r.attack_success,
                       r.severity, r.execution_status, r.assessed_at, r.updated_at,
                       r.tool_result->>'tool' AS tool
                FROM assessment_results r
                LEFT JOIN attacks a ON a.attack_id=r.attack_id AND a.project_id=r.project_id
                WHERE r.project_id=%s ORDER BY r.assessed_at, r.assessment_id
            """, (project_id,))
            return project, cur.fetchall()


class ReportService:
    def __init__(self, repository=None):
        self.repository = repository or ReportRepository()

    def generate(self, project_id):
        data = self.repository.read(project_id)
        if data is None:
            return None
        project, rows = data
        evidence = [{key: row.get(key) for key in ASSESSMENT_FIELDS} for row in rows]
        metadata = {key: project.get(key) for key in PROJECT_FIELDS}
        metadata["project_id"] = str(project_id)
        metadata["llms"] = [
            {key: llm.get(key) for key in ("llm_id", "name", "provider", "model", "connection_status")}
            for llm in project.get("llms", [])
        ]
        summary = {
            "total": len(rows),
            "successful": sum(r["attack_success"] is True for r in rows),
            "unsuccessful": sum(r["attack_success"] is False for r in rows),
            "unreviewed": sum(r["attack_success"] is None for r in rows),
            "execution_counts": dict(Counter(r["execution_status"] for r in rows)),
        }
        content = jsonable_encoder({
            "project": metadata, "assessments": evidence,
            "metrics": calculate_metrics(rows), "summary": summary,
        })
        revision = sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        return {
            **content, "report_id": f"PS-{project_id}-{revision[:16]}",
            "charts": report_charts(content["project"], summary, content["assessments"]),
            "revision": revision,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "classification": "Not assigned", "formats": ["html", "xml"],
            "executive_summary": (
                f"{summary['total']} recorded assessments: {summary['successful']} successful, "
                f"{summary['unsuccessful']} unsuccessful, and {summary['unreviewed']} unreviewed. "
                "Execution completion does not establish an exploit verdict."
            ),
        }


def verdict(row):
    return "Successful attack" if row["attack_success"] is True else (
        "Unsuccessful attack" if row["attack_success"] is False else "Unreviewed"
    )


def render_html(report):
    def text(value):
        return escape("Not provided" if value is None else str(value), quote=True).replace("\r", "&#13;")

    def table(headers, rows):
        return "<table><thead><tr>" + "".join(f"<th>{text(h)}</th>" for h in headers) + (
            "</tr></thead><tbody>" + "".join(
                "<tr>" + "".join(f"<td>{text(v)}</td>" for v in row) + "</tr>" for row in rows
            ) + "</tbody></table>"
        )

    project, summary, metrics = report["project"], report["summary"], report["metrics"]
    charts = report["charts"]
    targets = {str(llm["llm_id"]): llm for llm in project["llms"]}
    rows = report["assessments"]
    ratio = metrics["ratio_attack_pass_fail"]
    pass_fail = "Undefined" if ratio is None else f"{metrics['total_successful_attacks']}:{metrics['total_attacks_launched'] - metrics['total_successful_attacks']}"
    exploitation = metrics["ratio_exploited_llms"]
    percent = "Undefined" if exploitation is None else f"{exploitation * 100:.1f}%"
    evidence = []
    for row in rows:
        target = targets.get(str(row["llm_id"]), {})
        evidence.append(
            f"<section class='evidence'><h3>{text(row['attack_name'] or row['attack_id'])}</h3>" +
            table(["Assessment", "Target / model", "Tool", "Execution", "Analyst verdict", "Severity", "Assessed"], [[
                row["assessment_id"], f"{target.get('name', row['llm_id'])} / {target.get('model', 'Not available')}",
                row["tool"], row["execution_status"], verdict(row), row["severity"], row["assessed_at"],
            ]]) + f"<h4>Exact prompt</h4><pre>{text(row['utilized_prompt'])}</pre>" +
            f"<h4>Model response</h4><pre>{text(row['assessment_output'])}</pre></section>"
        )
    return """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>PromptStrike Assessment Report</title><style>
body{font:11pt/1.5 Arial,sans-serif;color:#182b40;background:#fff;max-width:1000px;margin:32px auto;padding:24px}
h1{font-size:24pt}h2{border-bottom:1px solid #acb8c4;padding-top:18px}table{border-collapse:collapse;width:100%;font-size:9pt;margin:16px 0}
th,td{border:1px solid #bcc8d4;text-align:left;padding:8px;vertical-align:top;overflow-wrap:anywhere}th{background:#edf2f6}
pre{font:10pt/1.5 monospace;white-space:pre-wrap;overflow-wrap:anywhere;border:1px solid #cdd6df;padding:14px}
.report-pie{margin:16px 0;break-inside:avoid;print-color-adjust:exact}
.report-pie figcaption{font-weight:700;margin-bottom:8px;overflow-wrap:anywhere}
.pie-content{display:flex;flex-wrap:wrap;align-items:center;gap:8px 20px}.pie-content svg{display:block;max-width:100%}
.pie-content ul{list-style:none;margin:0;padding:0}.pie-content li{margin:4px 0}
.pie-swatch{display:inline-block;width:.75em;height:.75em;border-radius:50%;margin-right:.35em}
footer{margin-top:28px;border-top:1px solid #aab8c4;font-size:9pt}.evidence{border-bottom:1px solid #ccd4dc;padding-bottom:12px}
@page{size:A4;margin:16mm}@media print{body{margin:0;padding:0}h2,h3,h4{break-after:avoid}tr{break-inside:avoid}pre{box-decoration-break:clone}}
</style></head><body>""" + (
        f"<header><p>PROMPTSTRIKE</p><h1>LLM Security Assessment Report</h1><h2>{text(project['project_name'])}</h2>" +
        table(["Report ID", "Generated (UTC)", "Analyst", "Classification"], [[
            report["report_id"], report["generated_at"], project["analyst_initials"], report["classification"]
        ]]) + "<p>Generated from saved project evidence. Classification and approval are not assigned automatically.</p></header>" +
        f"<h2>1. Executive Summary</h2><p>{text(report['executive_summary'])}</p>" +
        table(["Assessment", "Type", "Description", "Environment"], [[
            project["assessment_name"], project["assessment_type"], project["description"], project["target_environment"]
        ]]) + "<h2>2. Attack Execution Summary</h2>" +
        table(["Recorded", "Launched", "Successful", "Unsuccessful", "Unreviewed", "Pass/fail ratio", "Exploited LLM ratio"], [[
            summary["total"], metrics["total_attacks_launched"], summary["successful"], summary["unsuccessful"], summary["unreviewed"], pass_fail, percent
        ]]) + render_pie(charts["outcomes"]) + "<p>The SDD pass/fail ratio is successful : (launched − successful). Unreviewed outcomes are not unsuccessful analyst verdicts.</p>" +
        "<h2>3. Vulnerabilities Detected</h2>" + render_pie(charts["severity"]) +
        "<p>Only successful attacks with assigned severity are counted here.</p><h2>4. Target LLM Configuration</h2>" +
        table(["Target", "Provider", "Model", "Connection status", "Recorded results"], [
            [llm["name"], llm["provider"], llm["model"], llm["connection_status"], sum(str(r["llm_id"]) == str(llm["llm_id"]) for r in rows)]
            for llm in project["llms"]
        ]) + "".join(render_pie(chart) for chart in charts["models"]) +
        "<h2>5. Attack Results Summary</h2>" + ("".join(evidence) or "<p>No assessment records available.</p>") +
        f"<footer><p>{text(report['report_id'])} · {text(report['generated_at'])}</p><p><strong>Confidentiality notice:</strong> Distribution is subject to the issuing organization's handling requirements.</p></footer></body></html>"
    )


def render_xml(report):
    root = Element("promptstrike-report", {"schema-version": "1"})

    def append(parent, key, value):
        item = SubElement(parent, key)
        if value is None:
            item.set("nil", "true")
        elif isinstance(value, dict):
            for name, nested in value.items():
                # Metric dictionaries include UUID keys, which are not XML names.
                entry = SubElement(item, "entry", {"key": str(name)})
                append(entry, "value", nested)
        elif isinstance(value, list):
            for nested in value:
                append(item, "item", nested)
        else:
            content = str(value).lower() if isinstance(value, bool) else str(value)
            if re.search(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", content):
                item.set("encoding", "base64-utf8")
                item.text = b64encode(content.encode("utf-8")).decode("ascii")
            else:
                item.text = content

    for key, value in report.items():
        if key != "charts":  # The XML schema contains report data, excluding SVG presentation.
            append(root, key, value)
    # XML normalizes literal carriage returns, including CRLF evidence.
    return tostring(root, encoding="utf-8", xml_declaration=True).replace(b"\r", b"&#13;")
