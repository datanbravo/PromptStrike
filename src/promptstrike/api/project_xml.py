"""Versioned project XML for moving saved assessment evidence between installations."""

from base64 import b64decode, b64encode
from datetime import datetime, timezone
import re
from urllib.parse import urlsplit
from uuid import UUID
from xml.etree import ElementTree as ET

from .assessment_repository import _validate_record
from .llm_repository import _validated_url

ROOT = "promptstrike-project"
LEGACY_FORMAT = {"version": "1.0", "scope": "metadata-only"}
PROJECT_FORMAT = {"version": "2.0", "scope": "project"}
MAX_BYTES = 16 * 1024 * 1024
MAX_LEGACY_CHARACTERS = 150_000
PROJECT_FIELDS = (
    "project_name", "description", "assessment_name", "assessment_type", "start_date",
    "end_date", "analyst_initials", "target_environment", "risk_level", "attack_mode",
    "report_format",
)
REQUIRED_PROJECT_FIELDS = {
    "project_name", "assessment_name", "assessment_type", "start_date", "end_date", "analyst_initials",
}
LLM_FIELDS = ("llm_id", "name", "provider", "model", "connection_url")
ATTACK_FIELDS = ("attack_id", "attack_name", "prompt_input")
RESULT_FIELDS = (
    "attack_id", "llm_id", "utilized_prompt", "assessment_output", "attack_success",
    "severity", "execution_status", "assessed_at",
)
INVALID_XML_TEXT = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
UNSUPPORTED_XML = re.compile(r"<!|<\?(?!xml\s)", re.IGNORECASE)


def _endpoint(url):
    # URLs in older project records may have bypassed the LLM API validator.
    parts = urlsplit(url)
    if parts.username is not None or parts.password is not None:
        raise ValueError("Project LLM URLs must exclude credentials")
    return _validated_url(url)


def _write_fields(node, values, fields):
    for field in fields:
        child = ET.SubElement(node, field)
        value = values[field]
        if value is None:
            child.set("nil", "true")
            continue
        if isinstance(value, datetime):
            value = value.isoformat()
        elif isinstance(value, bool):
            value = str(value).lower()
        else:
            value = str(value)
        if INVALID_XML_TEXT.search(value):
            child.set("encoding", "base64-utf8")
            value = b64encode(value.encode("utf-8")).decode("ascii")
        child.text = value


def export_project_xml(project, attacks, assessments):
    root = ET.Element(ROOT, PROJECT_FORMAT)
    _write_fields(ET.SubElement(root, "metadata"), project, PROJECT_FIELDS)
    llms = ET.SubElement(root, "llms")
    for llm in project["llms"]:
        _write_fields(ET.SubElement(llms, "llm"), {
            **llm, "connection_url": _endpoint(llm["connection_url"]),
        }, LLM_FIELDS)
    for section, tag, records, fields in (
        ("attacks", "attack", attacks, ATTACK_FIELDS),
        ("assessments", "assessment", assessments, RESULT_FIELDS),
    ):
        container = ET.SubElement(root, section)
        for record in records:
            _write_fields(ET.SubElement(container, tag), record, fields)
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True).replace(b"\r", b"&#13;")


def _children(node):
    if (node.text or "").strip() or any((child.tail or "").strip() for child in node):
        raise ValueError("Unexpected text in project XML")
    return list(node)


def _text(node):
    if len(node):
        raise ValueError("Project XML values must contain text only")
    raw = node.text or ""
    if node.attrib == {"nil": "true"} and not raw:
        return None
    if node.attrib == {"encoding": "base64-utf8"}:
        try:
            raw = b64decode(raw, validate=True).decode("utf-8")
        except ValueError as exc:
            raise ValueError("Invalid encoded text in project XML") from exc
    elif node.attrib:
        raise ValueError("Unexpected attribute in project XML")
    if "\x00" in raw:
        raise ValueError("Project XML cannot contain null characters")
    return raw


def _fields(node, allowed, required):
    result = {}
    for child in _children(node):
        if child.tag not in allowed or child.tag in result:
            raise ValueError("Unknown or duplicate field in project XML")
        result[child.tag] = _text(child)
    if not set(required) <= result.keys():
        raise ValueError("Project XML is missing required fields")
    return result


def _records(node, tag, fields):
    for item in _children(node):
        if item.tag != tag or item.attrib:
            raise ValueError("Unexpected record in project XML")
        yield _fields(item, fields, fields)


def _id(value):
    try:
        return UUID(value)
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid record ID in project XML") from exc


def _unique_records(rows, key):
    by_id = {}
    for row in rows:
        identity = _id(row[key])
        if identity in by_id:
            raise ValueError("Duplicate record ID in project XML")
        by_id[identity] = row
    return by_id


def _metadata(node, *, legacy=False):
    values = _fields(node, PROJECT_FIELDS, REQUIRED_PROJECT_FIELDS)
    if legacy:
        # Older metadata files can use the SRS date-only representation.
        for key in ("start_date", "end_date"):
            value = values[key]
            if value and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                values[key] = datetime.fromisoformat(value).replace(tzinfo=timezone.utc).isoformat()
        return {key: value for key, value in values.items() if value or key in REQUIRED_PROJECT_FIELDS}
    return values


def parse_project_xml(data):
    if len(data) > MAX_BYTES:
        raise ValueError("Project XML exceeds the 16 MiB limit")
    text = data.decode("utf-8-sig")
    if UNSUPPORTED_XML.search(text):
        raise ValueError("Unsupported XML instruction or entity")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError("Malformed project XML") from exc
    if root.tag != ROOT or root.attrib not in (LEGACY_FORMAT, PROJECT_FORMAT):
        raise ValueError("Unsupported PromptStrike project XML version")
    if root.attrib == LEGACY_FORMAT:
        if len(text) > MAX_LEGACY_CHARACTERS:
            raise ValueError("Metadata-only project XML exceeds 150,000 characters")
        return _metadata(root, legacy=True), {}, {}, []

    sections = {child.tag: child for child in _children(root)}
    if len(root) != 4 or sections.keys() != {"metadata", "llms", "attacks", "assessments"}:
        raise ValueError("Project XML requires metadata, llms, attacks, and assessments")
    if any(section.attrib for section in sections.values()):
        raise ValueError("Unexpected project section attribute")

    metadata = _metadata(sections["metadata"])
    llms = _unique_records(_records(sections["llms"], "llm", LLM_FIELDS), "llm_id")
    for llm in llms.values():
        for field in ("name", "provider", "model"):
            value = llm[field]
            if not value or not value.strip() or len(value) > 2048:
                raise ValueError("Invalid LLM name, provider, or model in project XML")
        llm["connection_url"] = _endpoint(llm["connection_url"] or "")

    attacks = _unique_records(_records(sections["attacks"], "attack", ATTACK_FIELDS), "attack_id")
    for attack in attacks.values():
        if not attack["attack_name"] or not attack["attack_name"].strip() or attack["prompt_input"] is None:
            raise ValueError("Invalid attack in project XML")

    results = []
    for row in _records(sections["assessments"], "assessment", RESULT_FIELDS):
        row["attack_id"] = _id(row["attack_id"])
        row["llm_id"] = _id(row["llm_id"])
        if row["attack_id"] not in attacks or row["llm_id"] not in llms:
            raise ValueError("Assessment references an unknown attack or LLM")
        if row["attack_success"] not in ("true", "false", None):
            raise ValueError("Assessment status must be true, false, or null")
        row["attack_success"] = {"true": True, "false": False, None: None}[row["attack_success"]]
        _validate_record(row["utilized_prompt"], row["assessment_output"], row["attack_success"],
                         row["severity"], row["execution_status"], None)
        assessed_at = datetime.fromisoformat(row["assessed_at"] or "")
        if assessed_at.tzinfo is None:
            raise ValueError("Assessment date must include a timezone offset")
        row["assessed_at"] = assessed_at
        results.append(row)
    return metadata, llms, attacks, results
