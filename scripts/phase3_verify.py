"""Run fixed allowlisted Phase 3 tests and export auditable evidence.

Usage: python scripts/phase3_verify.py --base-url http://127.0.0.1:8000
Set TEST_DATABASE_URL to a disposable PostgreSQL 18.6 admin database before running.
No API mutations are performed against --base-url (OpenAPI GET only).
"""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import platform
import subprocess
import sys
from urllib.request import urlopen
from urllib.error import URLError
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
OFFICIAL = {
    ('POST', '/api/projects'): '3.4.3.2',
    ('GET', '/api/projects'): '3.4.3.3',
    ('GET', '/api/projects/{project_id}'): '3.4.3.4',
    ('POST', '/api/projects/{project_id}/endpoints'): '3.4.3.5',
    ('GET', '/api/projects/{project_id}/endpoints'): '3.4.3.6',
    ('PUT', '/api/projects/{project_id}'): '3.4.3.7',
    ('DELETE', '/api/projects/{project_id}'): '3.4.3.8',
    ('POST', '/api/projects/{project_id}/llms'): '3.4.3.9',
    ('GET', '/api/projects/{project_id}/llms'): '3.4.3.10',
}


def git(*args):
    result = subprocess.run(['git', *args], cwd=ROOT, text=True, capture_output=True)
    return result.stdout.strip() if result.returncode == 0 else f'ERROR: {result.stderr.strip()}'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:8000')
    parser.add_argument('--skip-tests', action='store_true')
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    folder = ROOT / 'test-results' / 'phase3' / f'lucas-{stamp}'
    folder.mkdir(parents=True, exist_ok=True)
    report = {
        'date_utc': datetime.now(timezone.utc).isoformat(),
        'git_head': git('rev-parse', 'HEAD'),
        'git_status': git('status', '--porcelain'),
        'branch': git('branch', '--show-current'),
        'python': sys.version,
        'os': platform.platform(),
        'api_base': args.base_url,
        'openapi_result': 'BLOCKED',
        'endpoint_matrix': [],
        'tests_result': 'SKIPPED',
        'security_review': 'NOT REVIEWED',
        'vm_live_acceptance': 'NOT RUN',
    }
    try:
        with urlopen(args.base_url.rstrip('/') + '/openapi.json', timeout=8) as response:
            spec = json.load(response)
        (folder / 'openapi.json').write_text(json.dumps(spec, indent=2), encoding='utf-8')
        report['openapi_result'] = 'PASS'
        for (method, route), srs in OFFICIAL.items():
            registered = method.lower() in spec.get('paths', {}).get(route, {})
            report['endpoint_matrix'].append({
                'srs': srs, 'method': method, 'route': route,
                'registered': registered, 'contract_test': 'NOT INFERRED FROM OPENAPI'
            })
    except (OSError, URLError, ValueError, TimeoutError) as error:
        report['openapi_error_type'] = type(error).__name__
    if not args.skip_tests:
        if not os.environ.get('TEST_DATABASE_URL'):
            report['tests_result'] = 'BLOCKED: TEST_DATABASE_URL not set; do not use production DB'
        else:
            cmd = [sys.executable, '-m', 'pytest', '-q',
                   'tests/test_phase3_external_api.py', 'tests/test_project_api.py',
                   f'--junitxml={folder / "pytest.xml"}']
            result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
            (folder / 'pytest-output.txt').write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
            report['tests_exit_code'] = result.returncode
            report['tests_result'] = 'PASS' if result.returncode == 0 else 'FAIL'
            if (folder / 'pytest.xml').is_file():
                root = ET.parse(folder / 'pytest.xml').getroot()
                node = root if root.tag == 'testsuite' else root.find('testsuite')
                if node is not None:
                    report['tests_counts'] = {a: node.attrib.get(a) for a in ('tests', 'failures', 'errors', 'skipped')}
    (folder / 'summary.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('Evidence directory:', folder)
    print('OpenAPI:', report['openapi_result'])
    print('Registered SRS endpoints:', sum(r['registered'] for r in report['endpoint_matrix']), '/ 9')
    print('Isolated tests:', report['tests_result'])
    if report['tests_result'] == 'FAIL' or report['openapi_result'] != 'PASS' or any(not r['registered'] for r in report['endpoint_matrix']):
        sys.exit(1)


if __name__ == '__main__':
    main()
