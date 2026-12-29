"""Synthetic preflight inputs and mocked host observations. No subprocesses."""
from contextlib import redirect_stdout
from copy import deepcopy
from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from stig_coordinator.cli import main
from stig_coordinator.execution import preflight
from stig_coordinator.validation import InvalidInput, load_json

WORK = Path(__file__).resolve().parents[1]
HOST = preflight.HostFacts(
    "Darwin", "arm64", "digest_matched", "arm64", preflight.QEMU_SHA256,
    preflight.QEMU_VERSION, "advertised", "reported_supported",
)


class QemuPreflightTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        self.profile = load_json(preflight.DEFAULT_PROFILE)
        self.manifest = {"schema": preflight.MANIFEST_SCHEMA, "schema_version": 1, "artifacts": {}}
        for role, (filename, _) in preflight.ARTIFACTS.items():
            content = f"synthetic {role}".encode()
            sha256 = hashlib.sha256(content).hexdigest()
            (self.root / filename).write_bytes(content)
            self.profile["artifact_sha256"][role] = sha256
            self.manifest["artifacts"][role] = {
                "filename": filename, "sha256": sha256,
                "provenance": {"publisher": "synthetic", "release": "unit-test",
                               "approval_reference": "unverified synthetic claim"},
            }
        self.enterContext(patch("stig_coordinator.execution.preflight.subprocess.Popen",
                                side_effect=AssertionError("Preflight tests must not spawn processes")))

    def assess(self, *, host=HOST, root=None):
        result = preflight.assess(self.profile, self.manifest, root or self.root, host=host)
        self.assertEqual(result["readiness"], "blocked")
        self.assertFalse(result["execution_authorized"])
        return result

    def test_matching_files_and_advertised_hvf_never_verify_enforcement_or_origin(self):
        result = self.assess()
        self.assertEqual(result, self.assess())
        self.assertTrue(all(item["integrity"] == "digest_matched" and item["provenance"] == "unverified"
                            for item in result["artifacts"].values()))
        self.assertEqual(result["experimental_enforcement"], "unverified")
        self.assertEqual(set(result["required_controls"].values()), {"unverified"})
        self.assertIn("trusted_approval_verification_unavailable", result["blockers"])
        self.assertIn("trusted_time_unavailable", result["blockers"])
        self.assertIn("environment_attestation_unavailable", result["blockers"])
        self.assertIn("host_memory_bound_unverified", result["blockers"])
        argv = result["proposed_launch"]["argv_template"]
        self.assertEqual(argv.count("-accel"), 1)
        self.assertEqual(argv[argv.index("-accel") + 1], "hvf")
        self.assertEqual(argv[argv.index("-nic") + 1], "none")
        self.assertNotIn("tcg", argv)
        self.assertNotIn(str(self.root), json.dumps(result))

    def test_missing_firmware_and_unprovisioned_pins_are_blockers(self):
        (self.root / "firmware.fd").unlink()
        self.assertIn("firmware:file_missing", self.assess()["blockers"])
        self.profile["artifact_sha256"]["firmware"] = None
        self.assertIn("firmware:pin_missing", self.assess()["blockers"])
        del self.manifest["artifacts"]["firmware"]
        self.assertIn("firmware:manifest_entry_missing", self.assess()["blockers"])

    def test_changed_file_and_conflicting_manifest_pin_are_blocked(self):
        (self.root / "boot.raw").write_bytes(b"altered")
        self.assertIn("boot_image:digest_mismatch", self.assess()["blockers"])
        self.manifest["artifacts"]["boot_image"]["sha256"] = "a" * 64
        self.assertIn("boot_image:manifest_pin_mismatch", self.assess()["blockers"])

    def test_insecure_artifact_paths_and_symlinks_are_rejected(self):
        path = self.root / "firmware.fd"
        path.rename(self.root / "real.fd")
        path.symlink_to("real.fd")
        self.assertIn("firmware:unsafe_or_unreadable", self.assess()["blockers"])
        self.assertIn("unsafe_or_unreadable_artifact_root", self.assess(root=self.root / "..")["blockers"])
        self.manifest["artifacts"]["firmware"]["filename"] = "../firmware.fd"
        result = self.assess()
        self.assertIn("invalid_artifact_manifest", result["blockers"])
        self.assertNotIn("proposed_launch", result)

    def test_shared_writable_roots_and_ancestors_are_rejected(self):
        child = self.root / "child"
        child.mkdir(mode=0o700)
        for mode in (0o770, 0o707, 0o777):
            with self.subTest(mode=oct(mode)):
                self.root.chmod(mode)
                for root in (self.root, child):
                    self.assertIn("unsafe_or_unreadable_artifact_root", self.assess(root=root)["blockers"])
        self.root.chmod(0o700)
        alias = self.root / "alias"
        alias.symlink_to(child, target_is_directory=True)
        self.assertIn("unsafe_or_unreadable_artifact_root", self.assess(root=alias)["blockers"])

    def test_shared_writable_files_are_rejected_before_digest_match(self):
        path = self.root / "boot.raw"
        for mode in (0o660, 0o606):
            with self.subTest(mode=oct(mode)):
                path.chmod(mode)
                self.assertIn("boot_image:unsafe_or_unreadable", self.assess()["blockers"])

    def test_unauthorized_owner_is_rejected_and_private_special_bits_are_allowed(self):
        inode = self.root.stat().st_ino
        fstat = os.fstat
        outsider = max(1, os.geteuid() + 1)

        def root_metadata(descriptor, owner):
            info = fstat(descriptor)
            if info.st_ino == inode and stat.S_ISDIR(info.st_mode):
                return SimpleNamespace(st_uid=owner, st_mode=stat.S_IFDIR | 0o2700)
            return info

        with patch.object(preflight.os, "fstat", side_effect=lambda fd: root_metadata(fd, outsider)):
            self.assertIn("unsafe_or_unreadable_artifact_root", self.assess()["blockers"])
        with patch.object(preflight.os, "fstat", side_effect=lambda fd: root_metadata(fd, os.geteuid())):
            result = self.assess()
            self.assertEqual(result["artifacts"]["firmware"]["integrity"], "digest_matched")
            self.assertEqual(result["artifacts"]["firmware"]["provenance"], "unverified")

    def test_macos_acl_allow_is_rejected_and_deny_only_is_accepted(self):
        for tag in (1, 2):
            with self.subTest(tag=tag):
                api = Mock()
                api.acl_get_fd_np.return_value = 1
                def read_entry(_, cursor, entry):
                    if cursor == 0:
                        return 0
                    preflight.ctypes.set_errno(preflight.errno.EINVAL)
                    return -1
                def read_tag(_, target):
                    target._obj.value = tag
                    return 0
                api.acl_get_entry.side_effect = read_entry
                api.acl_get_tag_type.side_effect = read_tag
                with patch.object(preflight, "_darwin_acl_api", return_value=api):
                    if tag == 1:
                        with self.assertRaises(InvalidInput):
                            preflight._check_darwin_acl(5)
                    else:
                        preflight._check_darwin_acl(5)
                api.acl_free.assert_called_once_with(1)

    def test_unapproved_provenance_fields_cannot_authorize(self):
        self.manifest["artifacts"]["worker"]["provenance"]["approved"] = True
        self.assertIn("invalid_artifact_manifest", self.assess()["blockers"])

    def test_accelerator_network_devices_and_other_profile_changes_rejected(self):
        for change in (
            {"accelerator": "hvf:tcg"}, {"network": "enabled"}, {"devices": ["virtio-net"]},
            {"devices": [*preflight.FIXED_PROFILE["devices"], "host_folder"]},
            {"qemu_args": ["-netdev", "user"]}, {"vcpus": True}, {"ram_mib": 4096},
            {"machine": "virt"}, {"required_controls": []},
            {"host_limits": {"diagnostic_bytes": 99999999}},
        ):
            with self.subTest(change=change):
                original = deepcopy(self.profile)
                self.profile.update(change)
                result = self.assess()
                self.assertIn("invalid_vm_profile", result["blockers"])
                self.assertNotIn("proposed_launch", result)
                self.profile = original

    def test_host_capability_absence_denial_and_wrong_identity_block(self):
        for observed, reason in (
            (replace(HOST, hvf_advertisement="not_advertised"), "hvf_advertisement_unverified_or_unsupported"),
            (replace(HOST, hvf_host_capability="unverified"), "host_hvf_unverified_or_unsupported"),
            (replace(HOST, hvf_host_capability="reported_unsupported"), "host_hvf_unverified_or_unsupported"),
            (replace(HOST, binary_sha256="a" * 64), "qemu_identity_unverified"),
            (replace(HOST, architecture="x86_64"), "unsupported_host"),
        ):
            with self.subTest(reason=reason):
                self.assertIn(reason, self.assess(host=observed)["blockers"])

    def test_cli_uses_readonly_inspection_and_reports_blocked(self):
        with patch.object(preflight, "inspect_host", return_value=HOST), redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(main(["vm-preflight"]), 3)
        result = json.loads(stdout.getvalue())
        self.assertEqual(result["readiness"], "blocked")
        self.assertIn("firmware:manifest_entry_missing", result["blockers"])
        self.assertFalse(result["execution_authorized"])


class InventoryQueryTests(unittest.TestCase):
    def _pipe(self, content):
        read, write = os.pipe()
        reader = self.enterContext(os.fdopen(read, "rb"))
        with os.fdopen(write, "wb") as writer:
            writer.write(content)
        return reader

    def _query(self, stdout=b"", stderr=b"", *, status=0, timeout=False, wait_timeout=False):
        process = Mock(pid=1234, stdout=self._pipe(stdout), stderr=self._pipe(stderr))
        process.wait.return_value = status
        if wait_timeout:
            process.wait.side_effect = [subprocess.TimeoutExpired("mock", 1), -9]
        clock = [0, 5] if timeout else None
        with (patch.object(preflight.subprocess, "Popen", return_value=process) as spawn,
              patch.object(preflight.os, "killpg") as kill,
              patch.object(preflight, "QUERY_LIMIT", 8),
              patch.object(preflight, "monotonic", return_value=0, side_effect=clock)):
            value = preflight._query("version")
        self.assertTrue(process.stdout.closed and process.stderr.closed)
        spawn.assert_called_once()
        self.assertEqual(spawn.call_args.args[0], (str(preflight.QEMU), "--version"))
        self.assertTrue(spawn.call_args.kwargs["start_new_session"])
        return value, kill, process

    def test_bounded_output_and_success_return_only_stdout(self):
        value, kill, _ = self._query(b"12345678", b"private")
        self.assertEqual(value, "12345678")
        kill.assert_not_called()

    def test_each_stream_overflow_kills_group_and_reaps(self):
        for stdout, stderr in ((b"123456789", b""), (b"ok", b"123456789")):
            with self.subTest(stdout=stdout, stderr=stderr):
                value, kill, process = self._query(stdout, stderr)
                self.assertIsNone(value)
                kill.assert_called_once_with(1234, signal.SIGKILL)
                process.wait.assert_called_once_with(timeout=preflight.QUERY_CLEANUP_TIMEOUT)

    def test_read_deadline_and_exit_timeout_kill_group(self):
        for options in ({"timeout": True}, {"wait_timeout": True}):
            with self.subTest(options=options):
                value, kill, process = self._query(b"partial", **options)
                self.assertIsNone(value)
                kill.assert_called_once_with(1234, signal.SIGKILL)
                self.assertEqual(process.wait.call_args.kwargs["timeout"], preflight.QUERY_CLEANUP_TIMEOUT)

    def test_unexpected_exit_and_unreadable_stdout_are_unverified(self):
        for stdout, status in ((b"partial", -9), (b"\xff", 0)):
            with self.subTest(status=status):
                value, kill, _ = self._query(stdout, status=status)
                self.assertIsNone(value)
                kill.assert_called_once_with(1234, signal.SIGKILL)

    def test_unknown_queries_never_spawn(self):
        with patch.object(preflight.subprocess, "Popen") as spawn:
            with self.assertRaises(InvalidInput):
                preflight._query("arbitrary")
        spawn.assert_not_called()
