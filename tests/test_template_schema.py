"""Template request payload validation for both creation and updates."""
import sys
import unittest
from pathlib import Path

from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from promptstrike.api.template_schemas import TemplateInput


class TemplateSchemaTests(unittest.TestCase):
    def test_empty_payload_matches_omitted_and_null(self):
        for fields in ({}, {"payload": None}, {"payload": []}):
            with self.subTest(fields=fields):
                value = TemplateInput(prompt_content={"content": "plain", **fields})
                self.assertIsNone(value.prompt_content.payload)

    def test_metadata_requires_optional_nonblank_strings(self):
        for field in ("template_note", "template_category"):
            for invalid in ("", " \t", "before\x00after", False, 7, {"note": "old format"}):
                with self.subTest(field=field, value=invalid), self.assertRaises(ValidationError):
                    TemplateInput(prompt_content={"content": "test", field: invalid})
            for valid in (None, " Exact\n", r"literal \u0000"):
                with self.subTest(field=field, value=valid):
                    content = TemplateInput(prompt_content={"content": "test", field: valid}).prompt_content
                    self.assertEqual(getattr(content, field), valid)

    def test_invalid_payloads_still_fail(self):
        for payload in (False, 0, "", {}, [""], [" "], ["valid", " "], [False]):
            with self.subTest(payload=payload), self.assertRaises(ValidationError):
                TemplateInput(prompt_content={"content": "plain", "payload": payload})

    def test_valid_payload_preserves_whitespace(self):
        value = TemplateInput(prompt_content={"content": "plain", "payload": [" first\nsecond "]})
        self.assertEqual(value.prompt_content.payload, [" first\nsecond "])
