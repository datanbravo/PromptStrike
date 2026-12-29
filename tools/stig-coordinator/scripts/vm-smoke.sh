#!/bin/sh
# Offline smoke test: standard-library unit tests, registry and fixture reporting.
# Does not connect to a backend, run security checks or change STIG dispositions.
set -eu
umask 077
BASE=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$BASE"
# Prefer the customer Kali interpreter; keep 3.14 compatible for other hosts.
if [ -z "${PYTHON_BIN:-}" ]; then
    if command -v python3.13 >/dev/null 2>&1; then
        PYTHON_BIN=python3.13
    elif command -v python3.14 >/dev/null 2>&1; then
        PYTHON_BIN=python3.14
    else
        echo "Python 3.13 or newer is required. Set PYTHON_BIN to a supported interpreter." >&2
        exit 10
    fi
fi
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    echo "Missing $PYTHON_BIN. Set PYTHON_BIN to an installed Python 3.13+ interpreter." >&2
    exit 10
fi
if ! "$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 13) else 1)'; then
    echo "Python 3.13 or newer is required; found $PYTHON_BIN." >&2
    exit 10
fi
printf 'Interpreter: '
"$PYTHON_BIN" --version
printf '\nChecking registry...\n'
"$PYTHON_BIN" -B -m stig_coordinator validate
printf '\nRunning coordinator unit tests...\n'
"$PYTHON_BIN" -B -m unittest discover -s tests -q
printf '\nCreating a fixture-only offline demonstration...\n'
# Never reuse an existing output directory; prevent overwrites.
STAMP=$(date -u '+%Y%m%d-%H%M%S')
NAME="vm-smoke-$STAMP-$$"
"$PYTHON_BIN" -B -m stig_coordinator demo --output "$NAME"
printf '\nDemo output: %s/demo-output/%s\n' "$BASE" "$NAME"
printf 'IMPORTANT: This fixture demo does not run any live STIG checks.\n'
