"""Fixed artifact names and descriptor-based reads of project-owned scan storage."""
import os
import errno
from pathlib import Path
import stat
from uuid import UUID


ARTIFACTS = {
    'config': ('scan.config.yaml', 'application/yaml'),
    'report': ('scan.report.jsonl', 'application/x-ndjson'),
    'normalized': ('scan.normalized.json', 'application/json'),
    'stdout': ('stdout.log', 'text/plain'),
    'stderr': ('stderr.log', 'text/plain'),
    'scanner_log': ('data/garak/garak.log', 'text/plain'),
    'html': ('scan.report.html', 'application/octet-stream'),
    'html_status': ('scan.html-status.json', 'application/json'),
    'status': ('status.json', 'application/json'),
}


class ArtifactError(ValueError):
    pass


def open_artifact(output_dir, scan_id, key):
    if key not in ARTIFACTS:
        raise FileNotFoundError('Unknown artifact key.')
    relative, media_type = ARTIFACTS[key]
    root = Path(output_dir).resolve()
    parts = [UUID(str(scan_id)).hex, *Path(relative).parts]
    descriptors = []
    try:
        if os.open in os.supports_dir_fd:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            descriptors.append(os.open(root, flags))
            for part in parts[:-1]:
                descriptors.append(os.open(part, flags, dir_fd=descriptors[-1]))
            descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptors[-1])
        else:
            # Windows development fallback; production Linux uses anchored dirfds.
            path = root
            for part in parts:
                path = path / part
                if path.is_symlink():
                    raise ArtifactError('Artifact links are not allowed.')
            if path.resolve().parent != (root / Path(*parts[:-1])).resolve():
                raise ArtifactError('Invalid artifact location.')
            descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_BINARY', 0))
        stream = os.fdopen(descriptor, 'rb')
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            stream.close()
            raise ArtifactError('Artifacts must be regular files.')
        return stream, info.st_size, Path(relative).name, media_type
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENOTDIR):
            raise ArtifactError('Invalid artifact path.') from error
        raise
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def chunks(stream, length):
    try:
        remaining = length
        while remaining:
            value = stream.read(min(65536, remaining))
            if not value:
                break
            remaining -= len(value)
            yield value
    finally:
        stream.close()
