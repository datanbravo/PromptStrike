"""Validate the bounded pytest xunit1 subset emitted by PR #81."""
from collections import Counter
import hashlib
import re
from xml.etree import ElementTree as ET

from .models import Outcome
from .validation import InvalidInput, decode_json

MAX_JUNIT_BYTES = 8 * 1024 * 1024
OUTCOMES = {"failure": Outcome.FAIL, "error": Outcome.ERROR, "skipped": Outcome.SKIPPED}
DIAGNOSTICS = {"system-out", "system-err"}


class _BoundedTree(ET.TreeBuilder):
    depth = 0
    elements = 0

    def start(self, tag, attrs):
        self.depth += 1
        self.elements += 1
        if self.depth > 8 or self.elements > 4096 or len(attrs) > 16:
            raise InvalidInput("JUnit exceeds structural limits")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)

    def doctype(self, name, pubid, system):
        raise InvalidInput("Forbidden JUnit declaration")


def _require_shape(element, attributes, *, text=False, leaf=False):
    if (element.attrib.keys() - set(attributes) or
            (not text and (element.text or "").strip()) or
            (element.tail or "").strip() or (leaf and len(element))):
        raise InvalidInput("Unexpected JUnit structure")


def _properties(element):
    _require_shape(element, ())
    result = {}
    for prop in element:
        _require_shape(prop, ("name", "value"), leaf=True)
        if prop.tag != "property" or set(prop.attrib) != {"name", "value"}:
            raise InvalidInput("Unexpected JUnit property")
        name = prop.get("name")
        if name in result or name not in {"v_id", "check_id", "evidence_owner", "assessment_evidence_metadata"}:
            raise InvalidInput("Unexpected or duplicate JUnit property")
        result[name] = prop.get("value")
    return result


def _diagnostic(element, attributes=()):
    _require_shape(element, attributes, text=True, leaf=True)


def _case(element, expected, receipt):
    _require_shape(element, ("classname", "name", "time", "file", "line", "url"))
    children = {}
    for child in element:
        if child.tag in children or child.tag not in {"properties", *OUTCOMES, *DIAGNOSTICS}:
            raise InvalidInput("Unexpected or duplicate JUnit case element")
        children[child.tag] = child
    if "properties" not in children:
        raise InvalidInput("JUnit case lacks PR #81 identity properties")
    props = _properties(children["properties"])
    node = props.get("check_id")
    if node not in expected or props.get("v_id") != expected[node][0]:
        raise InvalidInput("Unexpected JUnit test identity")
    if props.get("evidence_owner", receipt["owner"]) != receipt["owner"]:
        raise InvalidInput("JUnit evidence owner conflicts with receipt")
    path, *parts = node.split("::")
    classname = ".".join((path.removesuffix(".py").replace("/", "."), *parts[:-1]))
    if (element.get("name") != parts[-1] or element.get("file", path) != path or
            element.get("classname", classname) != classname):
        raise InvalidInput("JUnit case attributes conflict with pytest identity")
    metadata = props.get("assessment_evidence_metadata")
    if metadata is not None:
        if decode_json(metadata.encode("utf-8")) != receipt["run"]:
            raise InvalidInput("JUnit run metadata conflicts with receipt")
    outcome_tags = children.keys() & OUTCOMES.keys()
    if len(outcome_tags) > 1:
        raise InvalidInput("Conflicting JUnit case outcomes")
    for tag in outcome_tags:
        _diagnostic(children[tag], ("message", "type"))
    for tag in children.keys() & DIAGNOSTICS:
        _diagnostic(children[tag])
    outcome = OUTCOMES[next(iter(outcome_tags))] if outcome_tags else Outcome.PASS
    if outcome != expected[node][1]:
        raise InvalidInput("JUnit outcome conflicts with receipt")
    return node, outcome, metadata is not None


def verify_junit(raw, receipt, bundle):
    if len(raw) > MAX_JUNIT_BYTES:
        raise InvalidInput("JUnit exceeds the size limit")
    if hashlib.sha256(raw).hexdigest() != bundle.junit_sha256:
        raise InvalidInput("JUnit digest does not match receipt")
    try:
        document = raw.decode("utf-8-sig")
        if "\x00" in document or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", document, re.IGNORECASE):
            raise InvalidInput("Forbidden JUnit declaration")
        root = ET.fromstring(document, parser=ET.XMLParser(target=_BoundedTree()))
    except (ET.ParseError, UnicodeError) as error:
        raise InvalidInput("Malformed UTF-8 JUnit XML") from error
    if root.tag == "testsuites":
        _require_shape(root, ("name",))
        if len(root) != 1:
            raise InvalidInput("Expected one pytest JUnit suite")
        root = root[0]
    if root.tag != "testsuite":
        raise InvalidInput("Expected a pytest JUnit suite")
    _require_shape(root, ("name", "errors", "failures", "skipped", "tests", "time", "timestamp", "hostname"))
    expected = {
        item.pytest_node_id: (row.control_id, item.outcome)
        for row in bundle.controls for item in row.observations
    }
    seen = set()
    suite_diagnostics = set()
    outcomes = Counter()
    has_metadata = False
    for child in root:
        if child.tag in DIAGNOSTICS and child.tag not in suite_diagnostics:
            _diagnostic(child)
            suite_diagnostics.add(child.tag)
            continue
        if child.tag != "testcase":
            raise InvalidInput("Unexpected JUnit suite element")
        node, outcome, metadata = _case(child, expected, receipt)
        if node in seen:
            raise InvalidInput("Duplicate JUnit test case")
        seen.add(node)
        outcomes[outcome] += 1
        has_metadata |= metadata
    if seen != expected.keys():
        raise InvalidInput("JUnit is missing reported test cases")
    if not has_metadata:
        raise InvalidInput("JUnit is missing PR #81 run metadata")
    counts = {"tests": len(seen), "errors": outcomes[Outcome.ERROR],
              "failures": outcomes[Outcome.FAIL], "skipped": outcomes[Outcome.SKIPPED]}
    if any(root.get(key) != str(count) for key, count in counts.items()):
        raise InvalidInput("JUnit suite counters conflict with test cases")
