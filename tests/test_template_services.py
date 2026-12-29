
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from promptstrike.prompt_template import PromptTemplate
from promptstrike.prompt_template_holder import PromptTemplateHolder
from promptstrike.prompt_template_manager import PromptTemplateManager


class TemplateServiceTests(unittest.TestCase):
    def setUp(self):
        self.repository = Mock(spec=[
            "add_template", "list_templates", "get_template", "update_template",
            "update_template_note", "delete_template",
        ])
        self.manager = PromptTemplateManager(self.repository)
        self.holder = PromptTemplateHolder(self.repository)
        self.identity = uuid4()

    def test_invalid_content_or_notes_never_reach_storage(self):
        cases = [
            {"content": " "}, {"content": None},
            {"content": "valid", "template_name": " "},
            {"content": "valid", "payload": [" "]},
            {"content": "valid", "template_note": {"note": " "}},
            {"content": "valid", "template_category": " "},
            {"content": "valid", "template_note": "before\x00after"},
            {"content": "valid", "template_category": "before\x00after"},
        ]
        for fields in cases:
            with self.subTest(fields=fields):
                with self.assertRaises(ValueError):
                    self.manager.add_template(7, **fields)
                with self.assertRaises(ValueError):
                    self.manager.update_template(self.identity, 7, **fields)
        self.assertEqual(self.repository.mock_calls, [])

    def test_invalid_payload_types_never_reach_storage(self):
        for payload in (False, 0, "", {}, (), "text", [False], [""]):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    self.manager.add_template(7, "plain", payload=payload)
                with self.assertRaises(ValueError):
                    self.manager.update_template(self.identity, 7, "plain", payload=payload)
        self.assertEqual(self.repository.mock_calls, [])

    def test_optional_and_empty_payloads_remain_accepted(self):
        for payload in (None, []):
            with self.subTest(payload=payload):
                self.manager.add_template(7, "plain", payload=payload)
                self.assertEqual(self.repository.add_template.call_args.kwargs["payload"], payload)
                self.manager.update_template(self.identity, 7, "plain", payload=payload)
                self.assertEqual(self.repository.update_template.call_args.kwargs["payload"], payload)

    def test_create_keeps_content_and_notes_in_one_write(self):
        note = " Note\n"
        self.manager.add_template(7, " Before {{entrypoint}}\n", payload=[" value "],
                                  template_note=note, template_category=" Custom ")
        self.assertEqual(len(self.repository.mock_calls), 1)
        fields = self.repository.add_template.call_args.kwargs
        self.assertEqual(fields["content"], " Before {{entrypoint}}\n")
        self.assertEqual(fields["payload"], [" value "])
        self.assertEqual(fields["template_note"], note)
        self.assertEqual(fields["template_category"], " Custom ")

    def test_payload_count_is_validated_before_storage(self):
        for content, payload in (
            ("Before {{entrypoint}}", None),
            ("Before {{entrypoint}}", []),
            ("Plain prompt", ["extra"]),
            ("{{entrypoint}} {{entrypoint}}", ["one"]),
        ):
            with self.subTest(content=content, payload=payload):
                with self.assertRaisesRegex(ValueError, "number of payloads"):
                    self.manager.add_template(7, content, payload=payload)
                with self.assertRaisesRegex(ValueError, "number of payloads"):
                    self.manager.update_template(self.identity, 7, content, payload=payload)
        self.assertEqual(self.repository.mock_calls, [])

    def test_matching_payloads_preserve_content_and_rendering(self):
        self.repository.add_template.side_effect = lambda project_id, **fields: PromptTemplate(
            project_id=project_id, **{**fields, "payload": fields["payload"] or []})
        template = self.manager.add_template(7, "Before {{entrypoint}}", payload=[" value\nnext "])
        self.assertEqual(template.get_content(), "Before  value\nnext ")

    def test_update_clears_omitted_optional_fields_in_same_write(self):
        self.manager.update_template(self.identity, 7, "Replacement")
        self.repository.update_template.assert_called_once_with(
            self.identity, 7, content="Replacement", template_name=None,
            payload=None, template_note=None, template_category=None)
        self.repository.update_template_note.assert_not_called()

    def test_delete_cancellation_never_reaches_storage(self):
        for confirmation in (False, None, "yes", 1):
            self.assertFalse(self.manager.delete_template(self.identity, 7, confirmation))
        self.repository.delete_template.assert_not_called()
        self.repository.delete_template.return_value = True
        self.assertTrue(self.manager.delete_template(self.identity, 7, confirmed=True))
        self.repository.delete_template.assert_called_once_with(self.identity, 7)

    def test_note_reads_preserve_whitespace(self):
        template = PromptTemplate("plain", 7, template_note=" Note\n", template_category="Custom")
        self.repository.get_template.return_value = template
        self.assertEqual(self.holder.get_template_note(self.identity, 7), " Note\n")
        self.repository.get_template.assert_called_once_with(self.identity, 7)

    def test_missing_template_differs_from_absent_note(self):
        self.repository.get_template.return_value = PromptTemplate("plain", 7)
        self.assertIsNone(self.holder.get_template_note(self.identity, 7))
        self.repository.get_template.return_value = None
        with self.assertRaisesRegex(LookupError, "Template not found"):
            self.holder.get_template_note(self.identity, 8)
        self.repository.get_template.assert_called_with(self.identity, 8)

    def test_invalid_note_rejected_without_write(self):
        for note in (" ", "\x00", {"note": 5}, {"category": ""}, {"unknown": "value"}):
            with self.subTest(note=note):
                self.assertFalse(self.manager.add_note(self.identity, 7, note))
        self.assertEqual(self.repository.mock_calls, [])

    def test_note_replacement_and_clear_use_scoped_note_only_write(self):
        self.repository.update_template_note.return_value = True
        for note in (" legacy\n", None):
            with self.subTest(note=note):
                self.assertTrue(self.manager.add_note(self.identity, 7, note))
                self.repository.update_template_note.assert_called_with(self.identity, 7, note)
        self.repository.update_template.assert_not_called()
        self.repository.update_template_note.return_value = False
        self.assertFalse(self.manager.add_note(self.identity, 8, "note"))

    def test_associations_include_templates_without_notes(self):
        first = PromptTemplate("plain", 7, template_note="note")
        second = PromptTemplate("plain", 7, template_category="Custom")
        self.repository.list_templates.return_value = [first, second]
        associations = self.holder.get_template_note_associations(7)
        self.assertEqual(associations, {first.template_id: "note", second.template_id: None})
        self.repository.list_templates.return_value = []
        self.assertEqual(self.holder.get_template_note_associations(7), {})
        self.repository.list_templates.return_value = None
        self.assertIsNone(self.holder.get_template_note_associations(8))


if __name__ == "__main__":
    unittest.main()
