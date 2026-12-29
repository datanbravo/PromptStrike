"""Read-only inventory and reviewable QEMU configuration. No VM launch path."""
from dataclasses import asdict, dataclass
import ctypes
import errno
from functools import cache
import hashlib
import os
from pathlib import Path
import platform
import selectors
import signal
import stat
import subprocess
from time import monotonic

from ..validation import SHA256, InvalidInput, choice, fields, open_directory, string, version_one
from .contracts import digest

QEMU = Path("/opt/homebrew/Cellar/qemu/11.1.1/bin/qemu-system-aarch64")
QEMU_VERSION = "11.1.1"
QEMU_SHA256 = "45d74da57beb9be259ca3d6996e5c70d4ab14326ea59c3db3e80308859d91a3e"
DEFAULT_PROFILE = Path(__file__).parents[1] / "data/qemu-arm64-hvf-v1.json"
PROFILE_SCHEMA = "stig-qemu-vm-profile"
MANIFEST_SCHEMA = "stig-vm-artifact-manifest"
QUERY_LIMIT = 8192
QUERY_TIMEOUT = 4
QUERY_CLEANUP_TIMEOUT = 1
INVENTORY_QUERIES = {
    "version": (str(QEMU), "--version"),
    "accelerators": (str(QEMU), "-accel", "help"),
    "hvf_capability": ("/usr/sbin/sysctl", "-n", "kern.hv_support"),
}
ARTIFACTS = {
    "firmware": ("firmware.fd", 64 * 1024**2),
    "boot_image": ("boot.raw", 4 * 1024**3),
    "fixture_image": ("fixture.raw", 16 * 1024**2),
    "worker": ("synthetic-echo", 16 * 1024**2),
    "guest_supervisor": ("guest-supervisor", 16 * 1024**2),
}
CONTROLS = (
    "cgroups_v2", "cpu", "memory", "pids", "mount_namespace", "network_namespace",
    "pid_namespace", "seccomp", "readonly_mounts", "bounded_tmpfs", "group_termination",
    "host_storage_bound", "host_memory_bound", "host_deadline", "host_diagnostics_bound",
)
FIXED_PROFILE = {
    "schema": PROFILE_SCHEMA, "schema_version": 1, "profile_id": "synthetic-offline-v1",
    "qemu": {"path": str(QEMU), "version": QEMU_VERSION, "sha256": QEMU_SHA256},
    "guest_architecture": "aarch64", "machine": "virt-11.1,gic-version=3", "accelerator": "hvf",
    "vcpus": 1, "ram_mib": 1024, "network": "none",
    "devices": ["readonly_boot_block", "readonly_fixture_block", "supervisor_virtio_serial"],
    "channel": {"name": "stig.supervisor", "transport": "private_unix_socket_to_virtio_serial",
                "max_frame_bytes": 65536, "max_total_bytes": 65536},
    "worker_limits": {
        "wall_ms": 5000, "termination_grace_ms": 500, "cpu_time_ms": 1000,
        "cpu_quota_millicores": 500, "memory_bytes": 67108864, "max_processes": 4,
        "scratch_bytes": 1048576, "scratch_inodes": 128, "output_bytes": 65536, "output_files": 4,
    },
    "host_limits": {
        "startup_ms": 60000, "lifetime_ms": 70000, "diagnostic_bytes": 65536,
        "writable_bytes": 16 * 1024**2, "process_tree_memory_mib": 2048,
    },
    "required_controls": list(CONTROLS),
}


@dataclass(frozen=True)
class HostFacts:
    os: str
    architecture: str
    binary: str = "unverified"
    binary_architecture: str = "unverified"
    binary_sha256: str | None = None
    version: str | None = None
    hvf_advertisement: str = "unverified"
    hvf_host_capability: str = "unverified"


def _fingerprint(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@cache
def _darwin_acl_api():
    libc = ctypes.CDLL(None, use_errno=True)
    libc.acl_get_fd_np.argtypes = (ctypes.c_int, ctypes.c_int)
    libc.acl_get_fd_np.restype = ctypes.c_void_p
    libc.acl_get_entry.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))
    libc.acl_get_tag_type.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_int))
    libc.acl_free.argtypes = (ctypes.c_void_p,)
    return libc


def _check_darwin_acl(descriptor):
    try:
        libc = _darwin_acl_api()
    except (OSError, AttributeError) as error:
        raise InvalidInput("Cannot verify artifact ACL") from error
    ctypes.set_errno(0)
    acl = libc.acl_get_fd_np(descriptor, 0x100)  # ACL_TYPE_EXTENDED
    if not acl:
        if ctypes.get_errno() == errno.ENOENT:  # No extended ACL.
            return
        raise InvalidInput("Cannot verify artifact ACL")
    try:
        cursor = 0  # ACL_FIRST_ENTRY
        entry = ctypes.c_void_p()
        while True:
            ctypes.set_errno(0)
            if libc.acl_get_entry(acl, cursor, ctypes.byref(entry)) != 0:
                if ctypes.get_errno() == errno.EINVAL:  # No further entries.
                    return
                raise InvalidInput("Cannot verify artifact ACL")
            tag = ctypes.c_int()
            if libc.acl_get_tag_type(entry, ctypes.byref(tag)) != 0 or tag.value != 2:  # ACL_EXTENDED_DENY
                raise InvalidInput("Artifact ACL must not grant additional access")
            cursor = -1  # ACL_NEXT_ENTRY
    finally:
        libc.acl_free(acl)


def _check_artifact_permissions(descriptor):
    info = os.fstat(descriptor)
    if info.st_uid not in (0, os.geteuid()) or info.st_mode & 0o022:
        raise InvalidInput("Artifact path has unsafe owner or write permissions")
    if platform.system() == "Darwin":
        _check_darwin_acl(descriptor)


def _hash_at(directory, name, limit, *, artifact=False):
    descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise InvalidInput("Artifact must be a bounded regular file")
        if artifact:
            _check_artifact_permissions(stream.fileno())
        remaining = info.st_size
        header = stream.read(min(remaining, 8))
        remaining -= len(header)
        digestor = hashlib.sha256(header)
        while remaining:
            block = stream.read(min(remaining, 1024**2))
            if not block:
                raise InvalidInput("Artifact changed during hashing")
            digestor.update(block)
            remaining -= len(block)
        if stream.read(1) or _fingerprint(info) != _fingerprint(os.fstat(stream.fileno())):
            raise InvalidInput("Artifact changed during hashing")
        return digestor.hexdigest(), header, info


def _read_inventory(process, deadline):
    stdout = bytearray()
    sizes = {process.stdout: 0, process.stderr: 0}
    with selectors.DefaultSelector() as selector:
        for stream in sizes:
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ)
        while selector.get_map():
            remaining = deadline - monotonic()
            if remaining <= 0:
                return None
            for key, _ in selector.select(remaining):
                stream = key.fileobj
                try:
                    chunk = os.read(key.fd, QUERY_LIMIT - sizes[stream] + 1)
                except BlockingIOError:
                    continue
                if not chunk:
                    selector.unregister(stream)
                    continue
                sizes[stream] += len(chunk)
                if sizes[stream] > QUERY_LIMIT:
                    return None
                if stream is process.stdout:
                    stdout.extend(chunk)
    remaining = deadline - monotonic()
    if remaining <= 0 or process.wait(timeout=remaining) != 0:
        return None
    return stdout.decode("ascii")


def _query(query):
    """Execute a named inventory query with bounded, private capture."""
    if not isinstance(query, str) or query not in INVENTORY_QUERIES:
        raise InvalidInput("Unsupported host inventory query")
    deadline = monotonic() + QUERY_TIMEOUT
    process = None
    result = None
    try:
        process = subprocess.Popen(
            INVENTORY_QUERIES[query], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, start_new_session=True,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        )
        result = _read_inventory(process, deadline)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    finally:
        if process is not None:
            if result is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except OSError:
                    try:
                        process.kill()
                    except OSError:
                        pass
            process.stdout.close()
            process.stderr.close()
            if result is None:
                try:
                    process.wait(timeout=QUERY_CLEANUP_TIMEOUT)
                except (OSError, subprocess.TimeoutExpired):
                    pass
    return result


def inspect_host():
    os_name, machine = platform.system(), platform.machine()
    if (os_name, machine) != ("Darwin", "arm64"):
        return HostFacts(os_name, machine)
    try:
        with open_directory(QEMU.parent) as directory:
            sha256, header, info = _hash_at(directory, QEMU.name, 64 * 1024**2)
    except FileNotFoundError:
        return HostFacts(os_name, machine, binary="missing")
    except (OSError, InvalidInput):
        return HostFacts(os_name, machine, binary="unsafe_or_unreadable")
    arm64 = header == bytes.fromhex("cffaedfe0c000001")
    architecture = "arm64" if arm64 else "unsupported"
    if sha256 != QEMU_SHA256 or not arm64 or not (info.st_mode & stat.S_IXUSR):
        return HostFacts(os_name, machine, "pin_or_format_mismatch", architecture, sha256)
    version_text = _query("version")
    accelerator_text = _query("accelerators")
    hardware_text = _query("hvf_capability")
    first_line = version_text.splitlines()[0] if version_text and version_text.splitlines() else ""
    version = QEMU_VERSION if first_line == f"QEMU emulator version {QEMU_VERSION}" else None
    advertisement = "unverified" if accelerator_text is None else (
        "advertised" if "hvf" in accelerator_text.splitlines() else "not_advertised"
    )
    hardware = {"1": "reported_supported", "0": "reported_unsupported"}.get(
        hardware_text.strip() if hardware_text else "", "unverified",
    )
    return HostFacts(os_name, machine, "digest_matched", architecture, sha256, version,
                     advertisement, hardware)


def _profile(value):
    fields(value, (*FIXED_PROFILE, "artifact_sha256"))
    version_one(value["schema_version"])
    # Canonical comparison distinguishes booleans and floats from fixed integers.
    fixed = {key: value[key] for key in FIXED_PROFILE}
    if digest(PROFILE_SCHEMA, fixed) != digest(PROFILE_SCHEMA, FIXED_PROFILE):
        raise InvalidInput("VM profile differs from the fixed HVF, device or limit policy")
    pins = fields(value["artifact_sha256"], ARTIFACTS)
    for pin in pins.values():
        if pin is not None:
            string(pin, SHA256)
    return pins


def _manifest(value):
    fields(value, ("schema", "schema_version", "artifacts"))
    choice(value["schema"], (MANIFEST_SCHEMA,))
    version_one(value["schema_version"])
    entries = fields(value["artifacts"], (), ARTIFACTS)
    for role, entry in entries.items():
        fields(entry, ("filename", "sha256", "provenance"))
        choice(entry["filename"], (ARTIFACTS[role][0],))
        string(entry["sha256"], SHA256)
        provenance = fields(entry["provenance"], ("publisher", "release", "approval_reference"))
        for item in provenance.values():
            string(item, limit=160)
    return entries


def _artifact_checks(directory, pins, entries):
    result = {}
    for role, (name, limit) in ARTIFACTS.items():
        entry = entries.get(role)
        pinned = pins[role]
        state = "manifest_entry_missing"
        if entry:
            if pinned is None:
                state = "pin_missing"
            elif pinned != entry["sha256"]:
                state = "manifest_pin_mismatch"
            else:
                try:
                    observed = _hash_at(directory, name, limit, artifact=True)[0] if directory is not None else None
                    state = ("artifact_root_missing" if observed is None else
                             "digest_matched" if observed == pinned else "digest_mismatch")
                except FileNotFoundError:
                    state = "file_missing"
                except (OSError, InvalidInput):
                    state = "unsafe_or_unreadable"
        result[role] = {"sha256": pinned, "integrity": state, "provenance": "unverified"}
    return result


def proposed_launch():
    # Literal tokens are review placeholders, never resolved by this module.
    return [
        str(QEMU), "-no-user-config", "-nodefaults", "-machine", FIXED_PROFILE["machine"],
        "-accel", "hvf", "-cpu", "host", "-smp", "1", "-m", "1024M", "-nic", "none",
        "-display", "none", "-monitor", "none", "-serial", "none", "-parallel", "none",
        "-no-reboot", "-bios", "<approved-inputs>/firmware.fd",
        "-drive", "if=none,id=boot,format=raw,readonly=on,file=<approved-inputs>/boot.raw",
        "-device", "virtio-blk-device,drive=boot",
        "-drive", "if=none,id=fixture,format=raw,readonly=on,file=<approved-inputs>/fixture.raw",
        "-device", "virtio-blk-device,drive=fixture",
        "-device", "virtio-serial-device,max_ports=1",
        "-chardev", "socket,id=supervisor,path=<private-runtime>/supervisor.sock,server=off",
        "-device", "virtserialport,chardev=supervisor,name=stig.supervisor",
        "-qmp", "unix:<private-runtime>/qmp.sock,server=on,wait=off",
    ]


def assess(profile, manifest, artifact_root=None, *, host=None, inspect_local_host=True):
    result = {
        "schema": "stig-isolation-preflight", "schema_version": 1,
        "readiness": "blocked", "execution_authorized": False,
        "experimental_enforcement": "unverified",
        "required_controls": {name: "unverified" for name in CONTROLS},
        "blockers": ["trusted_approval_verification_unavailable", "trusted_time_unavailable",
                     "artifact_provenance_unverified", "environment_attestation_unavailable",
                     "isolation_enforcement_unverified", "host_memory_bound_unverified"],
    }
    blockers = result["blockers"]
    try:
        pins = _profile(profile)
    except (InvalidInput, ValueError, TypeError):
        blockers.append("invalid_vm_profile")
        return result
    try:
        entries = _manifest(manifest)
    except InvalidInput:
        blockers.append("invalid_artifact_manifest")
        return result
    if host is None and not inspect_local_host:
        result["host"] = {"inspection": "not_run"}
        blockers.append("host_inventory_not_run")
    else:
        observed = inspect_host() if host is None else host
        result["host"] = asdict(observed)
        if (observed.os, observed.architecture) != ("Darwin", "arm64"):
            blockers.append("unsupported_host")
        if (observed.binary != "digest_matched" or observed.binary_sha256 != QEMU_SHA256 or
                observed.binary_architecture != "arm64" or observed.version != QEMU_VERSION):
            blockers.append("qemu_identity_unverified")
        if observed.hvf_advertisement != "advertised":
            blockers.append("hvf_advertisement_unverified_or_unsupported")
        if observed.hvf_host_capability != "reported_supported":
            blockers.append("host_hvf_unverified_or_unsupported")
    try:
        if artifact_root is None:
            artifacts = _artifact_checks(None, pins, entries)
        else:
            with open_directory(artifact_root, check=_check_artifact_permissions) as directory:
                artifacts = _artifact_checks(directory, pins, entries)
    except FileNotFoundError:
        artifacts = _artifact_checks(None, pins, entries)
    except (OSError, InvalidInput):
        blockers.append("unsafe_or_unreadable_artifact_root")
        artifacts = _artifact_checks(None, pins, entries)
    result["artifacts"] = artifacts
    blockers.extend(f"{role}:{row['integrity']}" for role, row in artifacts.items()
                    if row["integrity"] != "digest_matched")
    result["profile_sha256"] = digest(PROFILE_SCHEMA + "/v1", profile)
    result["proposed_launch"] = {"inspection_only": True, "argv_template": proposed_launch()}
    return result
