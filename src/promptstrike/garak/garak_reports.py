"""Incremental JSONL reads and atomic, revisioned evidence snapshots."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile

from .garak_normalizer import normalize_report


class ReportTail:
    def __init__(self, path):
        self.path = Path(path)
        self.offset = self.line = 0
        self.pending = b''
        self.identity = None
        self.records, self.warnings = [], []

    def _record(self, line):
        self.line += 1
        if not line.strip():
            return
        try:
            record = json.loads(line.decode('utf-8'))
        except (ValueError, UnicodeError):
            self.warnings.append(f'Report line {self.line} is not valid JSON.')
            return
        if isinstance(record, dict):
            self.records.append(record)
        else:
            self.warnings.append(f'Report line {self.line} is not an object.')

    def read(self, *, final=False):
        before = (len(self.records), len(self.warnings), self.offset)
        try:
            if self.path.is_symlink():
                raise OSError('Report must be a regular file.')
            with self.path.open('rb') as stream:
                info = os.fstat(stream.fileno())
                identity = (info.st_dev, info.st_ino)
                if self.identity is not None and (identity != self.identity or info.st_size < self.offset):
                    self.records.clear()
                    self.pending = b''
                    self.offset = self.line = 0
                    self.warnings.append('Garak report was replaced or truncated; evidence may be incomplete.')
                self.identity = identity
                stream.seek(self.offset)
                while chunk := stream.read(1024 * 1024):
                    self.offset += len(chunk)
                    lines = (self.pending + chunk).split(b'\n')
                    self.pending = lines.pop()
                    for line in lines:
                        self._record(line)
        except FileNotFoundError:
            if final:
                self.warnings.append('Garak report is missing.')
        except OSError:
            self.warnings.append('Garak report could not be read.')
        if final and self.pending:
            self._record(self.pending)
            self.pending = b''
        return before != (len(self.records), len(self.warnings), self.offset)


def snapshot_metadata(artifact):
    """Hash the full snapshot, never a requested page or a wall-clock timestamp."""
    artifact = deepcopy(artifact)
    artifact.pop('snapshot', None)
    evidence = artifact['evidence']
    artifact['snapshot'] = {
        'evidence_count': len(evidence), 'attempts': len({row['attempt_id'] for row in evidence}),
        'evaluations': artifact['summary']['evaluated'],
        'live': artifact['execution']['status'] in {'queued', 'running'},
    }
    encoded = json.dumps(artifact, sort_keys=True, ensure_ascii=False, allow_nan=False).encode('utf-8')
    artifact['snapshot']['revision'] = sha256(encoded).hexdigest()
    return artifact


def write_snapshot(folder, run, records, warnings=()):
    artifact = normalize_report(run, records, warnings)
    artifact['rendering'] = run.get('rendering', {})
    artifact = snapshot_metadata(artifact)
    descriptor, temporary = tempfile.mkstemp(prefix='.normalized-', dir=folder)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump(artifact, stream, ensure_ascii=False, allow_nan=False, indent=2)
        os.replace(temporary, folder / 'scan.normalized.json')
    finally:
        Path(temporary).unlink(missing_ok=True)
    return artifact['snapshot']
