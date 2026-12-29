"""Private local evidence and audit storage using descriptor-relative writes."""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import stat
from uuid import uuid4

from .integration import evidence_json
from .reporting import render_bundle, render_receipt
from .validation import InvalidInput, SHA256, decode_json, open_directory, read_regular_at, string

OUTPUT = Path(__file__).absolute().parents[1] / "output"
PUBLISHED_FILES = frozenset({"evidence.json", "evidence-index.json", "control-matrix.json", "control-matrix.csv"})
AUDIT_EVENTS = frozenset({
    "validation_passed", "validation_failed", "import_started", "evidence_accepted",
    "evidence_rejected", "report_generated",
})


@contextmanager
def _private_directory(parent, name):
    try:
        os.mkdir(name, 0o700, dir_fd=parent)
    except FileExistsError:
        pass
    directory = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        info = os.fstat(directory)
        mode = stat.S_IMODE(info.st_mode)
        if info.st_uid != os.geteuid() or mode & 0o077 or mode & 0o700 != 0o700:
            raise InvalidInput("Evidence and audit directories require owner-only permissions")
        yield directory
    finally:
        os.close(directory)


def _write_new(directory, name, data):
    descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        _unlink(directory, name)
        raise


class EvidenceStore:
    def __init__(self, output=None):
        self.output = (OUTPUT if output is None else output).absolute()
        if not self.output.is_relative_to(OUTPUT) or ".." in self.output.parts:
            raise InvalidInput("Evidence storage must stay under the workspace output directory")

    @contextmanager
    def _root(self):
        with open_directory(self.output.parent) as parent, _private_directory(parent, self.output.name) as root:
            yield root

    def audit(self, event, *, operation_id, receipt_id=None, verification_id=None):
        if event not in AUDIT_EVENTS:
            raise InvalidInput("Unknown evidence audit event")
        string(operation_id, r"[0-9a-f]{32}")
        if receipt_id is not None:
            string(receipt_id, r"sha256-[0-9a-f]{64}")
        if verification_id is not None:
            string(verification_id, r"sha256-[0-9a-f]{64}")
        record = evidence_json({
            "schema": "stig-evidence-audit", "schema_version": 1, "event": event,
            "operation_id": operation_id, "receipt_id": receipt_id,
            "verification_id": verification_id,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        })
        with self._root() as root, _private_directory(root, "audit") as directory:
            _publish_file(directory, uuid4().hex + ".json", record)

    def write_report(self, name, data):
        string(name, r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}\.(?:json|csv)")
        with self._root() as root, _private_directory(root, "reports") as directory:
            try:
                _publish_file(directory, name, data)
            except FileExistsError as error:
                raise InvalidInput("Report destination already exists") from error
        return self.output / "reports" / name

    def import_bundle(self, validated, registry):
        artifacts = render_bundle(registry, validated)
        identity = string(validated.verification_id, r"sha256-[0-9a-f]{64}")
        with self._root() as root, _private_directory(root, "evidence") as directory:
            # Serialize cooperative writers to prevent rename from replacing an empty directory.
            fcntl.flock(directory, fcntl.LOCK_EX)
            try:
                os.stat(identity, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise InvalidInput("Evidence verification already imported or destination occupied")
            with _private_directory(root, "receipts") as receipts:
                _preserve_receipt(receipts, validated)
            temporary = "." + uuid4().hex + ".tmp"
            os.mkdir(temporary, 0o700, dir_fd=directory)
            try:
                with _private_directory(directory, temporary) as staging:
                    for name, data in artifacts.items():
                        _write_new(staging, name, data)
                    os.fsync(staging)
                os.rename(temporary, identity, src_dir_fd=directory, dst_dir_fd=directory)
                os.fsync(directory)
            finally:
                _clean_staging(directory, temporary)
        return self.output / "evidence" / identity


def _publish_file(directory, name, data):
    temporary = "." + uuid4().hex + ".tmp"
    _write_new(directory, temporary, data)
    try:
        os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        os.fsync(directory)
    finally:
        _unlink(directory, temporary)


def _preserve_receipt(directory, validated):
    identity = string(validated.receipt_id, r"sha256-[0-9a-f]{64}")
    name = identity + ".json"
    expected = render_receipt(validated)
    try:
        _publish_file(directory, name, evidence_json(expected))
    except FileExistsError:
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
                stat.S_IMODE(info.st_mode) & 0o077):
            raise InvalidInput("Unsafe existing receipt record")
        actual = decode_json(read_regular_at(directory, name, 8192))
        if not isinstance(actual, dict):
            raise InvalidInput("Invalid existing receipt record")
        string(actual.get("original_input_sha256"), SHA256)
        if actual != {**expected, "original_input_sha256": actual["original_input_sha256"]}:
            raise InvalidInput("Existing receipt record conflicts with input")


def _unlink(directory, name):
    try:
        os.unlink(name, dir_fd=directory)
    except FileNotFoundError:
        pass


def _clean_staging(directory, name):
    try:
        staging = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
    except FileNotFoundError:
        return
    try:
        for filename in PUBLISHED_FILES:
            _unlink(staging, filename)
    finally:
        os.close(staging)
    os.rmdir(name, dir_fd=directory)
