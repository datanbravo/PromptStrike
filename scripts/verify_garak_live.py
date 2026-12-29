"""Check Garak connectivity or a small encoding sample through a local test app."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import UUID, uuid4

def project_payload(name, llms=()):
    now = datetime.now(timezone.utc)
    return {
        'project_name': name + ' ' + uuid4().hex,
        'description': 'Disposable local scan; no team data',
        'assessment_name': 'Garak live verification',
        'assessment_type': 'CVI',
        'start_date': now.isoformat(),
        'end_date': (now + timedelta(days=1)).isoformat(),
        'analyst_initials': 'JP',
        'llms': list(llms),
    }


PROBES = ('test.Blank', 'encoding.InjectBase64', 'encoding.InjectHex')
SCAN_TIMEOUT = 120


def verify(base, model, evidence_directory, target_url='http://127.0.0.1:11434', *,
           probe='test.Blank'):
    if probe not in PROBES:
        raise ValueError('Select a diagnostic probe: ' + ', '.join(PROBES))
    out = Path(evidence_directory)
    out.mkdir(parents=True, exist_ok=False)
    checks = []
    opener = build_opener(ProxyHandler({}))

    def call(name, method, path, payload=None, expected=200, *, timeout=10):
        request = Request(base.rstrip('/') + path,
                          data=json.dumps(payload).encode() if payload is not None else None,
                          method=method, headers={'Content-Type': 'application/json'})
        started = monotonic()
        print(f'Starting {name} (HTTP timeout {timeout}s)', flush=True)
        try:
            with opener.open(request, timeout=timeout) as response:
                code, raw = response.status, response.read()
        except HTTPError as error:
            with error:
                code, raw = error.code, error.read()
        except (TimeoutError, URLError) as error:
            raise RuntimeError(f'{name}: connection failed or timed out after '
                               f'{monotonic() - started:.1f}s; inspect app and scanner logs.') from error
        value = json.loads(raw) if raw else None
        (out / (name + '.json')).write_text(
            json.dumps({'http_status': code, 'body': value}, indent=2), encoding='utf-8')
        if code != expected:
            raise RuntimeError(f'{name}: expected {expected}, got {code}: {value}')
        elapsed = round(monotonic() - started, 2)
        checks.append({'name': name, 'http_status': code, 'elapsed_seconds': elapsed})
        print(f'{name} {code} ({elapsed:.1f}s)', flush=True)
        return value

    health = call('health', 'GET', '/api/health')
    if health.get('database') != 'connected':
        raise RuntimeError('The application database is not ready.')
    missing_model = 'promptstrike-deliberately-missing:latest'
    llms = [{'name': name, 'provider': 'Ollama', 'model': tag,
             'connection_url': target_url}
            for name, tag in [('Local verification model', model), ('Missing model', missing_model)]]
    # The shared project API creates linked LLMs and returns llm_id, not demo id.
    project = call('create-project', 'POST', '/api/projects',
                   project_payload('Garak live verification', llms), 201)
    pid = project['project_id']
    path = f'/api/projects/{pid}'
    targets = {llm['model']: str(llm['llm_id']) for llm in project['llms']}
    connection = call('test-connection', 'POST', path + '/llms/' + targets[model] + '/test', {})
    if connection['status'] != 'connected':
        raise RuntimeError('The registered diagnostic target did not pass its connection test.')
    def saved_attack(name, target_id):
        return call(name, 'POST', path + '/attacks',
                    {'attack_name': name, 'prompt_input': 'Garak diagnostic assessment',
                     'configuration': {'method': 'garak', 'target_llm_id': target_id,
                                       'max_tokens': 16}}, 201)['attack_id']
    attack = saved_attack('create-garak-attack', targets[model])
    missing_attack = saved_attack('create-missing-model-attack', targets[missing_model])

    call('probe-catalog', 'GET', path + '/garak/probes')
    call('invalid-settings', 'POST', path + '/garak/scans',
         {'attack_id': attack, 'generations': 0}, 422)
    call('invalid-probe', 'POST', path + '/garak/scans',
         {'attack_id': attack, 'probes': ['not.a.probe']}, 400)
    absent = call('create-missing-project', 'POST', '/api/projects',
                  project_payload('Garak deleted-project check'), 201)['project_id']
    call('delete-missing-project', 'DELETE', f'/api/projects/{absent}', expected=204)
    call('missing-project', 'POST', f'/api/projects/{absent}/garak/scans',
         {'attack_id': attack}, 404)
    call('missing-attack', 'POST', path + '/garak/scans', {'attack_id': str(uuid4())}, 404)
    failed = call('missing-model', 'POST', path + '/garak/scans',
                  {'attack_id': missing_attack}, 409)
    if failed['detail']['code'] != 'connection_not_tested':
        raise RuntimeError('The unverified model was not blocked before execution.')
    submitted = call('submitted-scan', 'POST', path + '/garak/scans',
                     {'attack_id': attack, 'profile': 'diagnostic', 'probes': [probe], 'generations': 1,
                      'max_tokens': 16, 'timeout_seconds': SCAN_TIMEOUT}, 202)
    scan_path = path + '/garak/scans/' + submitted['scan_id']
    deadline = monotonic() + SCAN_TIMEOUT + 30
    while True:
        result = call('scan-status', 'GET', scan_path)
        if result['status'] in ('finished', 'failed', 'canceled'):
            break
        if monotonic() >= deadline:
            raise RuntimeError('The queued scan did not reach a terminal state; inspect the API and scanner logs.')
        sleep(2)
    if result['status'] != 'finished' or result['summary'].get('evaluated', 0) < 1:
        raise RuntimeError('The scan did not finish with evaluated output: ' + str(result.get('error')))
    normalized = call('normalized-results', 'GET', scan_path + '/results')
    if normalized['identity']['scan_id'] != UUID(result['scan_id']).hex:
        raise RuntimeError('The normalized scan artifact belongs to another scan.')
    if probe != 'test.Blank' and normalized['execution']['partial']:
        raise RuntimeError('The encoding scan has incomplete normalized evidence.')
    if probe != 'test.Blank' and not any(
            isinstance(row.get('generated_response'), str) and row['generated_response'].strip()
            for row in normalized.get('evidence', []) if isinstance(row, dict)):
        raise RuntimeError('The encoding scan completed without a nonempty model response.')
    status = call('persisted-scan', 'GET', scan_path)
    original_execution = {key: value for key, value in result.items() if key != 'publication'}
    saved_execution = {key: value for key, value in status.items() if key != 'publication'}
    if saved_execution != original_execution:
        raise RuntimeError('Scan execution changed after reaching a terminal state.')
    other = call('create-other-project', 'POST', '/api/projects',
                 project_payload('Garak isolation'), 201)['project_id']
    call('cross-project-scan', 'GET',
         f'/api/projects/{other}/garak/scans/' + result['scan_id'], expected=404)
    summary = {'tested_at': datetime.now(timezone.utc).isoformat(), 'model': model,
               'probe': probe, 'scope': 'connectivity' if probe == 'test.Blank' else 'encoding_sample',
               'prompt_cap': result['configuration']['prompt_cap'],
               'inference': result['configuration']['inference'],
               'project_id': str(pid), 'scan_id': result['scan_id'], 'checks': checks}
    (out / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    print(f'Garak {summary["scope"]} and API verification passed. '
          'This is a diagnostic check, not a full vulnerability assessment.', flush=True)
    return summary


def main():
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    out = os.environ.get('GARAK_EVIDENCE_DIR',
                         str(Path(__file__).resolve().parents[1] / 'VM/evidence' /
                             f'garak-{stamp}-{uuid4().hex[:8]}'))
    verify(os.environ.get('GARAK_TEST_API', 'http://127.0.0.1:18049'),
           os.environ.get('GARAK_TEST_MODEL', 'smollm2:135m'), out,
           os.environ.get('GARAK_TEST_TARGET_URL', 'http://127.0.0.1:11434'),
           probe=os.environ.get('GARAK_TEST_PROBE', 'test.Blank'))


if __name__ == '__main__':
    main()
