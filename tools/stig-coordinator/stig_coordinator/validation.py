"""Bounded, strict JSON ingestion shared by the offline input adapters."""
import json
import os
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
import re
import stat

MAX_JSON_BYTES = 1024 * 1024
MAX_JSON_DEPTH = 32
JSON_STRUCTURE = re.compile(r'"(?:[^"\\]|\\.)*"|[\[\]{}]')
SHA256 = r"[0-9a-f]{64}"
COMMIT = r"[0-9a-f]{40}"
NODE_ID = r"[A-Za-z0-9_./-]+\.py::[A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z_][A-Za-z0-9_]*)?(?:\[[A-Za-z0-9_.-]+\])?"


class InvalidInput(ValueError):
    """An input violates its declared schema."""


def fields(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() <= set(required) | set(optional):
        raise InvalidInput("Missing or unexpected object fields")
    return value


def string(value, pattern=None, *, limit=4096):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise InvalidInput("Expected bounded nonempty text")
    if any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise InvalidInput("Text contains a control character or surrogate")
    if pattern is not None and not re.fullmatch(pattern, value):
        raise InvalidInput("Text does not match the expected identifier format")
    return value


def choice(value, options):
    if value not in options:
        raise InvalidInput("Unexpected enum value")
    return value


def version_one(value):
    if type(value) is not int or value != 1:
        raise InvalidInput("Unsupported schema version")


def array(value, maximum):
    if not isinstance(value, list) or len(value) > maximum:
        raise InvalidInput("Expected a bounded array")
    return value


def unique(values):
    result = tuple(values)
    if len(set(result)) != len(result):
        raise InvalidInput("Duplicate identifier")
    return result


def relative_path(value):
    string(value, r"[A-Za-z0-9_./-]+", limit=512)
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or not path.parts or path.as_posix() != value:
        raise InvalidInput("Expected a canonical relative path")
    return value


def pytest_node(value):
    string(value, NODE_ID, limit=1024)
    relative_path(value.split("::", 1)[0])
    return value


def _object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise InvalidInput("Duplicate JSON field")
    return value


def _non_json_number(_):
    raise InvalidInput("Non-finite number in JSON")


def _check_depth(document):
    depth = 0
    for match in JSON_STRUCTURE.finditer(document):
        token = match.group()
        if token in ("[", "{"):
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise InvalidInput("JSON input exceeds the nesting limit")
        elif token in ("]", "}"):
            depth -= 1
            if depth < 0:
                raise InvalidInput("Malformed JSON input")


@contextmanager
def open_directory(path: Path, *, check=None):
    """Pin a directory by descriptor, refusing symlinks in all components."""
    absolute = path.absolute()
    if ".." in absolute.parts or absolute.anchor != "/":
        raise InvalidInput("Unsafe local directory path")
    directory = os.open(absolute.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        if check is not None:
            check(directory)
        for part in absolute.parts[1:]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
            if check is not None:
                check(directory)
        yield directory
    finally:
        os.close(directory)


def read_regular_at(directory, name, limit):
    """Read a bounded regular file relative to a pinned directory."""
    parts = relative_path(name).split("/")
    descriptor = os.dup(directory)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return _read_file(descriptor, parts[-1], limit)
    except OSError as error:
        raise InvalidInput("Cannot open input safely") from error
    finally:
        os.close(descriptor)


def _read_file(directory, name, limit):
    descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise InvalidInput("Expected a regular input file within the size limit")
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise InvalidInput("Input exceeds the size limit")
    return raw


def read_local(path: Path, limit):
    if path.name in ("", ".", ".."):
        raise InvalidInput("Unsafe local file path")
    try:
        with open_directory(path.parent) as directory:
            return _read_file(directory, path.name, limit)
    except OSError as error:
        raise InvalidInput("Cannot open input safely") from error


def decode_json(raw):
    if len(raw) > MAX_JSON_BYTES:
        raise InvalidInput("JSON input exceeds the size limit")
    try:
        document = raw.decode("utf-8")
        _check_depth(document)
        return json.loads(document, object_pairs_hook=_object, parse_constant=_non_json_number)
    except (ValueError, RecursionError) as error:
        if isinstance(error, InvalidInput):
            raise
        raise InvalidInput("Malformed JSON input") from error


def load_json(path: Path):
    return decode_json(read_local(path, MAX_JSON_BYTES))
