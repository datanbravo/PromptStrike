"""Run browser CRUD against a disposable PostgreSQL database and isolated API."""
import os
from pathlib import Path
import subprocess
import sys

from test_project_api import ProjectAPITests

ROOT = Path(__file__).resolve().parents[1]


def main():
    frontend = ROOT / 'frontend-sveltekit'
    if not (frontend / 'build/index.html').is_file():
        raise RuntimeError('Run npm run build in frontend-sveltekit before checking live CRUD')
    cli = frontend / 'node_modules/@playwright/test/cli.js'
    if not cli.is_file():
        raise RuntimeError('Run npm ci in frontend-sveltekit before checking live CRUD')
    try:
        ProjectAPITests.setUpClass()
        return subprocess.run(
            [os.environ.get('NODE_BINARY', 'node'), str(cli), 'test',
             '--config', 'playwright.crud.config.js'],
            cwd=frontend,
            env={**os.environ, 'PLAYWRIGHT_CRUD_ORIGIN': ProjectAPITests.base},
            check=False,
        ).returncode
    finally:
        ProjectAPITests.doClassCleanups()
        if ProjectAPITests.tearDown_exceptions:
            raise RuntimeError('Browser CRUD cleanup failed') from ProjectAPITests.tearDown_exceptions[0][1]


if __name__ == '__main__':
    sys.exit(main())
