"""Regression tests for read-only VM collector (no Docker daemon needed)."""

import importlib.util
from pathlib import Path
import json
import os
import stat
import tempfile
import unittest
from unittest import mock

MODULE = Path(__file__).resolve().parents[1] / "scripts" / "collect_vm_evidence.py"
spec = importlib.util.spec_from_file_location("collect_vm_evidence", MODULE)
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)


class VmCollectorTests(unittest.TestCase):
    def test_scope_has_all_thirteen_controls_and_never_makes_findings(self):
        fake = lambda: {"status": "unavailable", "containers": []}
        report = collector.make_report(docker_collector=fake)
        self.assertEqual(report["control_count"], 13)
        self.assertEqual(len({c["control_id"] for c in report["controls"]}), 13)
        self.assertEqual(set(c["control_id"] for c in report["controls"]), set(collector.CONTROL_IDS))
        self.assertTrue(all(c["review_status"] == "Not Reviewed" for c in report["controls"]))
        self.assertTrue(all(c["machine_outcome"] is None for c in report["controls"]))
        self.assertFalse(report["execution_authorized"])

    def test_docker_projection_rejects_secret_fields_and_keeps_only_categories(self):
        raw = {
            "user": "1000:1000", "privileged": False, "readonly_rootfs": True,
            "cap_add": ["NET_ADMIN", "this_is_not_a_valid_cap"], "cap_drop": ["ALL"],
            "pids_limit": 100, "memory_bytes": 1024, "network_mode": "private-project-network",
            "security_opt": ["no-new-privileges:true", "apparmor=custom-secretname"],
            "running": True, "super_secret": "PASSWORD=do-not-disclose",
        }
        result = collector.parse_container_details(json.dumps(raw))
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn("PASSWORD", json.dumps(result))
        self.assertNotIn("private-project-network", json.dumps(result))
        self.assertNotIn("custom-secretname", json.dumps(result))
        self.assertEqual(result["declared_user_category"], "nondefault_declared")
        self.assertEqual(result["network_mode_category"], "custom_or_unavailable")
        self.assertEqual(result["cap_add"], ["NET_ADMIN"])
        self.assertIn("apparmor", result["security_option_categories"])

    def test_docker_info_without_access_is_not_a_pass(self):
        with mock.patch.object(collector.shutil, "which", return_value=None):
            result = collector.collect_docker()
        self.assertEqual(result["status"], "unavailable")
        report = collector.make_report(docker_collector=lambda: result)
        self.assertTrue(all(c["assessment"] == "incomplete_manual_review_required"
                            for c in report["controls"]))

    def test_docker_uses_local_unix_socket_and_only_read_commands(self):
        calls = []
        def fake_run(argv, **kwargs):
            calls.append(argv)
            if "version" in argv: return "28.1.1"
            if "ps" in argv: return "a" * 64
            if "inspect" in argv and collector._MOUNT_TEMPLATE in argv: return "rw:bind;ro:volume;"
            if "inspect" in argv: return json.dumps({
                "user": "", "privileged": False, "readonly_rootfs": False,
                "cap_add": None, "cap_drop": ["ALL"], "pids_limit": 0,
                "memory_bytes": 0, "network_mode": "bridge", "security_opt": [],
                "running": True,
            })
            return None
        with mock.patch.object(collector.shutil, "which", return_value="/usr/bin/docker"), \
             mock.patch.object(collector, "local_docker_socket", return_value="/var/run/docker.sock"), \
             mock.patch.object(collector, "run_local", side_effect=fake_run):
            data = collector.collect_docker()
        self.assertEqual(data["status"], "observed")
        self.assertEqual(data["container_count_observed"], 1)
        self.assertEqual(data["containers"][0]["mount_type_rw_counts"], {"ro_volume": 1, "rw_bind": 1})
        self.assertTrue(all(x[:3] == ["docker", "--host", "unix:///var/run/docker.sock"] for x in calls))
        self.assertFalse(any(any(x in a for x in ("run", "exec", "login", "pull", "push"))
                             for command in calls for a in command[3:4]))

    def test_output_files_private_and_hash_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "private"
            base.mkdir(mode=0o700)
            with mock.patch.object(collector, "parse_os_release", return_value={}):
                report = collector.make_report(docker_collector=lambda: {"status": "unavailable"})
            folder = collector.write_report(report, base)
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
            for p in folder.iterdir():
                self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            artifact = (folder / "vm-container-observation.json").read_bytes()
            expected = collector.sha256(artifact)
            self.assertTrue((folder / "SHA256SUMS").read_text().startswith(expected))

    def test_group_writable_destination_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "shared"
            base.mkdir(mode=0o770)
            os.chmod(base, 0o770)
            with self.assertRaisesRegex(ValueError, "owner-controlled"):
                collector.write_report({"test": 1}, base)

    def test_containers_do_not_disclose_mount_sources(self):
        raw = collector.read_mount_types("rw:bind;ro:volume;ro:tmpfs;rw:/home/secret-path;")
        self.assertEqual(raw["other_mount"], 1)
        self.assertNotIn("/home/secret-path", json.dumps(raw))


if __name__ == "__main__":
    unittest.main()
