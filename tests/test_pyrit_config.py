import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from promptstrike.pyrit_config import (PyritScanConfig, configure_pyrit_execution,
                                       select_pyrit_model_profile)


class ConfigTests(unittest.TestCase):
    def make(self, **changes):
        return PyritScanConfig(**({"project_id": 1, "attack_id": uuid4(), "llm_id": uuid4()} | changes))

    def test_valid_and_supported_flags(self):
        flags = configure_pyrit_execution(self.make())
        self.assertEqual(flags[:2], ["--target", "openai_chat"])
        self.assertIn("--strategies", flags)
        self.assertNotIn("--techniques", flags)

    def test_reject_invalid_scenario(self):
        with self.assertRaises(ValueError): self.make(scenario="../../bin/sh")

    def test_reject_concurrency(self):
        with self.assertRaises(ValueError): self.make(max_concurrency=500)

    def test_reject_unapproved_technique(self):
        with self.assertRaises(ValueError): self.make(techniques=("anything",))

    def test_reject_boolean_project_id(self):
        with self.assertRaises(ValueError): self.make(project_id=True)

    def test_profile_fails_closed_without_operator_settings(self):
        llm = {"llm_id": uuid4(), "model": "small", "provider": "ollama", "connection_status": "connected", "connection_url": "http://localhost:11434"}
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(RuntimeError):
            select_pyrit_model_profile(llm)

    def test_sdk_demo_accepts_ui_provider_without_a_copied_uuid(self):
        llm = {"llm_id": uuid4(), "model": "smollm2:135m", "provider": "Local / Ollama",
               "connection_status": "connected", "connection_url": "http://ollama:11434"}
        env = {"PROMPTSTRIKE_PYRIT_DEMO_AUTOSELECT": "1",
               "PYRIT_ACTIVE_MODEL": llm['model'], "PYRIT_ACTIVE_ENDPOINT": llm['connection_url']}
        with patch.dict(os.environ, env, clear=True):
            profile = select_pyrit_model_profile(llm, require_backend_config=False)
            self.assertEqual(profile.llm_id, llm['llm_id'])
            for changes in ({"model": "other"}, {"connection_url": "http://other:11434"},
                            {"connection_status": "unknown"}, {"provider": "openai"}):
                with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                    select_pyrit_model_profile(llm | changes, require_backend_config=False)
            with self.assertRaises(RuntimeError):
                select_pyrit_model_profile(llm)
        for changes in ({"PROMPTSTRIKE_PYRIT_DEMO_AUTOSELECT": "0"},
                        {"PYRIT_ACTIVE_LLM_ID": str(uuid4())},
                        {"PYRIT_ACTIVE_LLM_ID": "invalid"},
                        {"PYRIT_ACTIVE_MODEL": ""}, {"PYRIT_ACTIVE_ENDPOINT": ""}):
            with self.subTest(env=changes), patch.dict(os.environ, env | changes, clear=True):
                with self.assertRaises(RuntimeError):
                    select_pyrit_model_profile(llm, require_backend_config=False)

    def test_sdk_profile_does_not_require_a_cli_backend_config_file(self):
        llm = {"llm_id": uuid4(), "model": "smollm2:135m", "provider": "ollama",
               "connection_status": "connected", "connection_url": "http://localhost:11434"}
        env = {"PYRIT_ACTIVE_LLM_ID": str(llm['llm_id']), "PYRIT_ACTIVE_MODEL": llm['model'],
               "PYRIT_ACTIVE_ENDPOINT": llm['connection_url']}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(RuntimeError):
                select_pyrit_model_profile(llm)
            profile = select_pyrit_model_profile(llm, require_backend_config=False)
            self.assertEqual(profile.llm_id, llm['llm_id'])
            self.assertIsNone(profile.backend_config_file)
            for changes in ({"llm_id": uuid4()}, {"model": "other"},
                            {"connection_url": "http://other:11434"}, {"connection_status": "unknown"}):
                with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                    select_pyrit_model_profile(llm | changes, require_backend_config=False)

    def test_profile_must_match_selected_llm_model_and_endpoint(self):
        llm = {"llm_id": uuid4(), "model": "small", "provider": "ollama", "connection_status": "connected", "connection_url": "http://localhost:11434"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".pyrit_conf"
            path.write_text("# operator-owned")
            cfg = {"PYRIT_ACTIVE_LLM_ID": str(llm["llm_id"]), "PYRIT_ACTIVE_MODEL": "small",
                   "PYRIT_ACTIVE_ENDPOINT": llm["connection_url"], "PYRIT_BACKEND_CONFIG_FILE": str(path)}
            with patch.dict(os.environ, cfg, clear=True):
                self.assertEqual(select_pyrit_model_profile(llm).llm_id, llm["llm_id"])
                with self.assertRaises(RuntimeError):
                    select_pyrit_model_profile({**llm, "model": "wrong"})
                with self.assertRaises(RuntimeError):
                    select_pyrit_model_profile({**llm, "connection_url": "http://otherhost:11434"})


    def test_unverified_and_non_ollama_connections_are_rejected(self):
        llm = {"llm_id": uuid4(), "model": "smollm2:135m",
               "provider": "ollama", "connection_status": "connected",
               "connection_url": "http://localhost:11434"}
        for status in ("unknown", "disconnected", "error", None):
            with self.subTest(status=status), self.assertRaisesRegex(RuntimeError, "connection test"):
                select_pyrit_model_profile({**llm, "connection_status": status})
        with self.assertRaisesRegex(RuntimeError, "connection test"):
            select_pyrit_model_profile({key: val for key, val in llm.items() if key != "connection_status"})
        with self.assertRaisesRegex(RuntimeError, "keyless Ollama"):
            select_pyrit_model_profile({**llm, "provider": "groq"})
        with self.assertRaisesRegex(RuntimeError, "keyless Ollama"):
            select_pyrit_model_profile({**llm, "provider": "openai"})

    def test_invalid_scenario_and_target_types_rejected(self):
        with self.assertRaises(ValueError): self.make(scenario=[])
        with self.assertRaises(ValueError): self.make(target={})

    def test_verified_registry_with_matching_operator_profile(self):
        llm = {"llm_id": uuid4(), "model": "smollm2:135m",
               "provider": "OLLAMA", "connection_status": "connected",
               "connection_url": "http://localhost:11434"}
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "pyrit.yaml"
            profile.write_text("# private operator profile")
            config = {"PYRIT_ACTIVE_LLM_ID": str(llm["llm_id"]),
                      "PYRIT_ACTIVE_MODEL": llm["model"],
                      "PYRIT_ACTIVE_ENDPOINT": llm["connection_url"],
                      "PYRIT_BACKEND_CONFIG_FILE": str(profile)}
            with patch.dict(os.environ, config, clear=True):
                selected = select_pyrit_model_profile(llm)
                self.assertEqual(selected.llm_id, llm["llm_id"])
                self.assertEqual(selected.model, llm["model"])


if __name__ == "__main__": unittest.main()
