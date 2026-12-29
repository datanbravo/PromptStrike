"""Unattended save-failure and API-restart tests for the three highest project IDs.

Run without arguments on an idle isolated VM. Temporary DB outages and one API
restart are part of this test. No credentials or IDs are requested interactively.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import signal
import sys
from time import monotonic, sleep
from urllib.parse import urlsplit
from uuid import UUID

if __package__:
    from .garak_recovery_common import ROOT, ApiError, Evidence, RecoveryError, VmRuntime, setup
else:
    from garak_recovery_common import ROOT, ApiError, Evidence, RecoveryError, VmRuntime, setup


PROBES = ('encoding.InjectBase64', 'encoding.InjectHex')
ACTIVE = {'queued', 'running'}


class CaseSkipped(RecoveryError):
    pass


def project_id(value):
    if not value.isdecimal() or not 0 < int(value) <= 9223372036854775807:
        raise RecoveryError('Project inventory contains an invalid PostgreSQL bigint ID.')
    return str(int(value))


def scan_path(pid, sid):
    return f'/api/projects/{pid}/garak/scans/{sid}'


def publication(value):
    if not isinstance(value, dict) or value.get('state') not in {
        'not_ready', 'pending', 'publishing', 'saved', 'failed', 'no_evidence'
    }:
        raise RecoveryError('API returned an invalid publication state.')
    ids = value.get('assessment_ids')
    try:
        valid = (isinstance(ids, list) and len(set(ids)) == len(ids) and
                 all(str(UUID(item)) == item for item in ids) and
                 type(value['retryable']) is bool and
                 all(type(value[key]) is int and value[key] >= 0 for key in
                     ('saved_count', 'eligible_count', 'skipped_count')) and
                 value['saved_count'] == len(ids) <= value['eligible_count'] and
                 (value['state'] != 'saved' or value['saved_count'] == value['eligible_count']) and
                 (value['state'] != 'no_evidence' or value['eligible_count'] == 0))
    except (KeyError, ValueError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise RecoveryError('API returned invalid publication counts or assessment IDs.')
    return value


def read_state(runtime, pid, sid):
    try:
        row = runtime.request('GET', scan_path(pid, sid))
        state = row['status']
    except ApiError as error:
        if error.status != 404:
            raise
        row = runtime.request('GET', scan_path(pid, sid) + '/publication')
        state = 'unavailable'
    if str(row.get('project_id')) != pid or UUID(row.get('scan_id', '')) != sid:
        raise RecoveryError('API returned a different project or scan identity.')
    return {'project_id': pid, 'scan_id': str(sid), 'execution_status': state,
            'publication': publication(row['publication'])}, row


def saved_rows(runtime, pid, sid):
    rows = runtime.request('GET', f'/api/projects/{pid}/assessments')
    if not isinstance(rows, list):
        raise RecoveryError('API returned invalid shared assessment data.')
    selected = {}
    for row in rows:
        result = row.get('tool_result') or {}
        try:
            matches = result.get('tool') == 'garak' and UUID(str(result.get('scan_id'))) == sid
        except ValueError:
            matches = False
        if matches:
            key = str(UUID(row['assessment_id']))
            if key in selected or str(row['project_id']) != pid:
                raise RecoveryError('Shared results contain duplicate or cross-project evidence.')
            selected[key] = row
    return selected


def retry(runtime, pid, sid, evidence):
    current, _ = read_state(runtime, pid, sid)
    if current['execution_status'] in ACTIVE:
        raise RecoveryError('The scan is still active; publication cannot be retried.')
    before = saved_rows(runtime, pid, sid)
    hashes = runtime.hashes(pid, sid)
    evidence.event('retry_requested')
    value = runtime.request('POST', scan_path(pid, sid) + '/publication/retry', {}, authenticated=True)
    if str(value.get('project_id')) != pid or UUID(value.get('scan_id', '')) != sid:
        raise RecoveryError('Publication retry returned a different scan identity.')
    result = publication(value['publication'])
    evidence.event('retry_response', publication=result)
    if result['state'] not in {'saved', 'no_evidence'}:
        raise RecoveryError('Publication has not reached a saved/no-evidence state; check status.')
    after = saved_rows(runtime, pid, sid)
    if set(after) != set(result['assessment_ids']) or any(after.get(key) != row for key, row in before.items()):
        raise RecoveryError('Saved IDs or previously saved evidence/verdicts changed during verification.')
    if runtime.hashes(pid, sid) != hashes:
        raise RecoveryError('Original scan artifacts changed during save retry.')
    evidence.event('retry_verified', publication=result, artifact_hashes=hashes)
    return {'project_id': pid, 'scan_id': str(sid), 'execution_status': current['execution_status'],
            'publication': result}


def require_idle(runtime):
    for project in runtime.request('GET', '/api/projects'):
        pid = project_id(str(project['project_id']))
        offset = 0
        while True:
            page = runtime.request('GET', f'/api/projects/{pid}/garak/scans?limit=100&offset={offset}')
            if any(row['status'] in ACTIVE or row['publication']['state'] in {'pending', 'publishing'}
                   for row in page['items']):
                raise RecoveryError('Known scan/publication work is active; use an idle isolated VM.')
            if len(page['items']) < 100:
                break
            offset += 100
        if any(row['execution_status'] in {'pending', 'running'}
               for row in runtime.request('GET', f'/api/projects/{pid}/assessments')):
            raise RecoveryError('Known assessment work is active; use an idle isolated VM.')


@contextmanager
def finish_cleanup():
    previous = {}
    for name in ('SIGINT', 'SIGTERM'):
        signum = getattr(signal, name)
        previous[signum] = signal.signal(signum, signal.SIG_IGN)
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def test_save_failure(runtime, pid, attack_id, probe, evidence):
    if not runtime.values.get('PROMPTSTRIKE_OPERATOR_TOKEN'):
        raise RecoveryError('A configured operator token is required before the failure test.')
    runtime.owned_services(healthy=True)
    if runtime.request('GET', '/api/health').get('database') != 'connected':
        raise RecoveryError('Database/API health is not ready.')
    project = runtime.request('GET', f'/api/projects/{pid}')
    attack = runtime.request('GET', f'/api/projects/{pid}/attacks/{attack_id}')
    if (str(project['project_id']) != pid or str(attack['project_id']) != pid or
            UUID(attack['attack_id']) != attack_id or attack['configuration']['method'] != 'garak'):
        raise RecoveryError('Select an existing Garak Attack in this project.')
    catalog = runtime.request('GET', f'/api/projects/{pid}/garak/probes')
    limits = catalog.get('profiles', {}).get('diagnostic', {}).get('limits', {})
    if (probe not in {item['id'] for item in catalog['probes']} or
            not 1 <= limits.get('prompt_cap', 0) <= 3 or
            limits.get('ollama_num_threads') != 1):
        raise RecoveryError('This test requires the VM diagnostic probe cap and one inference thread.')
    require_idle(runtime)
    containers = runtime.prepare_outage()
    evidence.event('outage_ownership_validated', containers=containers)
    submitted = runtime.request('POST', f'/api/projects/{pid}/garak/scans',
                                {'attack_id': str(attack_id), 'profile': 'diagnostic', 'probes': [probe], 'generations': 1,
                                 'max_tokens': 16, 'timeout_seconds': 120}, expected=202)
    sid = UUID(submitted['scan_id'])
    evidence.event('scan_submitted', project_id=pid, scan_id=str(sid))
    deadline = monotonic() + 150
    witness = runtime.wait_for_scan_process(containers, pid, sid, deadline - monotonic())
    evidence.event('scan_process_observation', observation=witness)
    if not witness['observed']:
        raise CaseSkipped('Failure scenario not exercised: no live Garak subprocess observed before execution ended or deadline.')
    try:
        # Record intent before stop: even a partial stop or interruption needs restoration.
        evidence.event('database_stop_requested')
        outage = runtime.stop_database(containers)
        evidence.event('database_stopped', outage=outage)
        while monotonic() < deadline:
            current, _ = read_state(runtime, pid, sid)
            pub = current['publication']
            if current['execution_status'] not in ACTIVE:
                if pub['state'] == 'failed' and pub['retryable']:
                    evidence.event('failed_save_observed', state=current)
                    break
                if pub['state'] in {'saved', 'no_evidence'}:
                    evidence.event('outage_window_missed', state=current)
                    raise CaseSkipped(f"Failure scenario not exercised: publication was {pub['state']} despite the database stop; no retryable save failure observed.")
                if pub['state'] == 'failed':
                    raise RecoveryError('Publication failed non-retryably; review the saved evidence.')
            sleep(0.25)
        else:
            raise RecoveryError('No terminal retryable publication failure before deadline.')
    finally:
        with finish_cleanup():
            try:
                runtime.restore_database()
            except Exception:
                try:
                    evidence.event('database_restore_failed')
                except OSError:
                    pass
                raise RecoveryError('Database restoration failed. From this clone run: '
                                    'sudo docker compose --env-file VM/.env.vm -f VM/compose.yml up -d db') from None
            evidence.event('database_restored')
    first = retry(runtime, pid, sid, evidence)
    second = retry(runtime, pid, sid, evidence)
    if first != second or first['publication']['state'] != 'saved' or not first['publication']['saved_count']:
        raise RecoveryError('Failure test did not preserve saved publication across repeated retries.')
    return second


ERRORS = (RecoveryError, setup.SetupError, OSError, ValueError, KeyError, TypeError)
REQUIRED_ARTIFACTS = {'status.json', 'scan.report.jsonl', 'scan.normalized.json'}


def recent_projects(runtime, count=3):
    projects = runtime.request('GET', '/api/projects')
    identifiers = [project_id(str(item['project_id'])) for item in projects]
    if len(set(identifiers)) != len(identifiers):
        raise RecoveryError('Project inventory contains duplicate IDs.')
    return sorted(identifiers, key=int, reverse=True)[:count]


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError('Missing completion timestamp.')
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Completion timestamp has no timezone.')
    return result.astimezone(timezone.utc)


def discover_attack(runtime, pid):
    project = runtime.request('GET', f'/api/projects/{pid}')
    targets = {str(item['llm_id']): item for item in project['llms']}
    try:
        models = runtime.native_models()
    except RecoveryError as error:
        raise CaseSkipped(str(error)) from None
    attacks = runtime.request('GET', f'/api/projects/{pid}/attacks')
    for attack in sorted(attacks, key=lambda row: (timestamp(row['created_at']), row['attack_id']), reverse=True):
        configuration = attack['configuration']
        target = targets.get(str(configuration['target_llm_id']))
        if configuration['method'] != 'garak' or target is None:
            continue
        model = target.get('model', '')
        try:
            endpoint = urlsplit(target.get('connection_url', ''))
            local = (endpoint.scheme == 'http' and endpoint.hostname == '127.0.0.1' and
                     endpoint.port == 11434 and endpoint.path in {'', '/'} and
                     not endpoint.username and not endpoint.password and not endpoint.query and not endpoint.fragment)
        except (TypeError, ValueError):
            local = False
        if (str(target.get('provider', '')).strip().casefold() in {'ollama', 'local / ollama'} and
                local and isinstance(model, str) and model and (model in models or model + ':latest' in models)):
            return UUID(attack['attack_id'])
    raise CaseSkipped('No saved Garak Attack has a linked native Ollama target with an installed model.')


def snapshot(runtime, pid, sid):
    current, _ = read_state(runtime, pid, sid)
    pub = current['publication']
    rows = saved_rows(runtime, pid, sid)
    hashes = runtime.hashes(pid, sid)
    if pub['state'] != 'saved' or not rows or set(rows) != set(pub['assessment_ids']):
        raise CaseSkipped('The latest completed scan does not have fully saved evidence.')
    if not REQUIRED_ARTIFACTS <= hashes.keys():
        raise CaseSkipped('The latest completed scan lacks usable retained artifacts; no older scan selected.')
    if not any(isinstance(row.get('utilized_prompt'), str) and row['utilized_prompt'].strip() and
               isinstance(row.get('assessment_output'), str) and row['assessment_output'].strip()
               for row in rows.values()):
        raise CaseSkipped('The latest completed scan has no nonempty prompt/response evidence.')
    return {'scan_id': str(sid), 'assessment_ids': sorted(rows), 'count': len(rows),
            'row_hashes': {key: sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                           for key, row in sorted(rows.items())},
            'verdicts': {key: {'attack_success': row.get('attack_success'), 'severity': row.get('severity')}
                         for key, row in sorted(rows.items())}, 'artifact_hashes': hashes}


def latest_saved_scan(runtime, pid):
    candidates = {}
    for row in runtime.request('GET', f'/api/projects/{pid}/assessments'):
        result = row.get('tool_result') or {}
        if (result.get('tool') != 'garak' or result.get('scan_status') != 'finished' or
                row.get('execution_status') != 'completed'):
            continue
        try:
            sid = str(UUID(result['scan_id']))
            finished = timestamp(result['finished_at'])
        except (ValueError, KeyError, TypeError, AttributeError):
            raise CaseSkipped('Cannot determine the latest completed Garak scan from its saved identity/timestamp.') from None
        if sid in candidates and candidates[sid] != finished:
            raise CaseSkipped('Saved scan completion timestamps conflict.')
        candidates[sid] = finished
    if not candidates:
        raise CaseSkipped('No completed Garak scan with saved evidence.')
    sid = UUID(max(candidates, key=lambda key: (candidates[key], key)))
    try:
        return snapshot(runtime, pid, sid)
    except ApiError as error:
        if error.status in {404, 409}:
            raise CaseSkipped('The latest completed scan has unavailable/untrusted artifacts; no older scan selected.') from None
        raise


def verify_snapshot(runtime, pid, original):
    try:
        actual = snapshot(runtime, pid, UUID(original['scan_id']))
    except CaseSkipped as error:
        raise RecoveryError('Previously captured evidence is no longer available: ' + str(error)) from None
    if actual != original:
        raise RecoveryError('Evidence, IDs, counts, verdicts or artifacts changed from the pre-restart baseline.')


def phase_status(cases):
    if any(case['status'] == 'FAIL' for case in cases):
        return 'FAIL'
    return 'PASS' if any(case['status'] == 'PASS' for case in cases) else 'SKIP'


def assert_ready(runtime):
    runtime.owned_services(healthy=True)
    if runtime.request('GET', '/api/health').get('database') != 'connected':
        raise RecoveryError('Source service health has not been restored; remaining tests aborted.')


def save_failure_phase(runtime, projects, evidence):
    phase = {'name': 'save_failure', 'status': 'SKIP', 'cases': []}
    evidence.data['phases'].append(phase)
    for pid in projects:
        case = {'project_id': pid, 'status': 'SKIP'}
        phase['cases'].append(case)
        event_start = len(evidence.data['events'])
        try:
            attack = discover_attack(runtime, pid)
            case['attack_id'] = str(attack)
            result = test_save_failure(runtime, pid, attack, PROBES[0], evidence)
            case.update(status='PASS', scan_id=result['scan_id'], publication=result['publication'])
        except CaseSkipped as error:
            case['reason'] = str(error)
        except ApiError as error:
            launched = any(event['event'] == 'scan_submitted' for event in evidence.data['events'][event_start:])
            case.update(status='SKIP' if not launched and error.status in {400, 404, 409} else 'FAIL', reason=str(error))
        except ERRORS as error:
            case.update(status='FAIL', reason=str(error))
        for event in evidence.data['events'][event_start:]:
            if event['event'] == 'scan_submitted':
                case['scan_id'] = event['scan_id']
        phase['status'] = phase_status(phase['cases'])
        evidence.event('case_completed', phase=phase['name'], case=case)
        assert_ready(runtime)
        require_idle(runtime)
    return phase


def restart_phase(runtime, projects, evidence):
    phase = {'name': 'api_restart', 'status': 'SKIP', 'cases': [], 'baselines': {}}
    evidence.data['phases'].append(phase)
    eligible = []
    for pid in projects:
        case = {'project_id': pid, 'status': 'SKIP'}
        phase['cases'].append(case)
        try:
            original = latest_saved_scan(runtime, pid)
            phase['baselines'][pid] = original
            case['scan_id'] = original['scan_id']
            eligible.append((pid, case, original))
        except CaseSkipped as error:
            case['reason'] = str(error)
        except ERRORS as error:
            case.update(status='FAIL', reason=str(error))
    if eligible:
        inventory = runtime.scan_inventory()
        phase['scan_inventory_before'] = inventory
        # Persist every baseline before the single restart, not inside retry afterward.
        evidence.event('restart_baselines_captured', eligible_projects=[pid for pid, _, _ in eligible])
        require_idle(runtime)
        evidence.event('api_restart_requested')
        runtime.restart_api()
        evidence.event('api_healthy_after_restart')
        for pid, case, original in eligible:
            try:
                verify_snapshot(runtime, pid, original)
                sid = UUID(original['scan_id'])
                for _ in range(2):
                    retry(runtime, pid, sid, evidence)
                    verify_snapshot(runtime, pid, original)
                history = runtime.request('GET', f'/api/projects/{pid}/garak/scans?limit=100&offset=0')
                if history['items']:
                    raise RecoveryError('New scan work appeared after restart; no-inference verification failed.')
                case.update(status='PASS', baseline_preserved=True)
            except ERRORS as error:
                case.update(status='FAIL', reason=str(error))
            evidence.event('case_completed', phase=phase['name'], case=case)
        if runtime.scan_inventory() != inventory:
            raise RecoveryError('Retained scan inventory changed after restart; new inference cannot be excluded.')
    phase['status'] = phase_status(phase['cases'])
    return phase


def interrupted(*_):
    raise KeyboardInterrupt


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments:
        print(__doc__)
        return 0 if arguments in (['--help'], ['-h']) else 2
    runtime = evidence = None
    previous = {signum: signal.signal(signum, interrupted) for signum in (signal.SIGINT, signal.SIGTERM)}
    try:
        evidence = Evidence(None, 'save_and_restart_recoverability', root=ROOT)
        evidence.data['phases'] = []
        print(f'Recovery report: {evidence.path / "summary.json"}', flush=True)
        runtime = VmRuntime()
        evidence.runtime = runtime
        evidence.data['installation'] = runtime.values['COMPOSE_PROJECT_NAME']
        runtime.preflight()
        require_idle(runtime)
        projects = recent_projects(runtime)
        evidence.data['selected_projects'] = projects
        evidence.event('projects_selected')
        print(runtime.redact(f"Testing {runtime.values['COMPOSE_PROJECT_NAME']}: temporary DB outages, "
                             'then one API restart. No external writers may be active.'), flush=True)
        save_failure_phase(runtime, projects, evidence)
        restart_phase(runtime, projects, evidence)
        statuses = [phase['status'] for phase in evidence.data['phases']]
        outcome = 'FAIL' if 'FAIL' in statuses else 'PASS' if statuses == ['PASS', 'PASS'] else 'SKIP'
        evidence.data['status'] = outcome
        if outcome == 'SKIP':
            evidence.data['reason'] = 'Not exercised: each required phase needs a passing case.'
        evidence.event('completed')
        summary = {'status': outcome, 'phases': [
            {key: phase[key] for key in ('name', 'status', 'cases')} for phase in evidence.data['phases']
        ]}
        if outcome == 'SKIP':
            summary['reason'] = evidence.data['reason']
        print(json.dumps(runtime.redact(summary), indent=2))
        return {'PASS': 0, 'FAIL': 1, 'SKIP': 2}[outcome]
    except (RecoveryError, setup.SetupError, OSError, ValueError, KeyError, TypeError, KeyboardInterrupt) as error:
        message = 'Interrupted; review the recovery report and service state.' if isinstance(error, KeyboardInterrupt) else str(error)
        message = runtime.redact(message) if runtime else 'Could not read private VM configuration; review setup.'
        if evidence:
            evidence.data['status'] = 'FAIL'
            if evidence.data['phases']:
                evidence.data['phases'][-1]['status'] = 'FAIL'
            try:
                evidence.event('failed', message=message)
            except OSError:
                print('Could not update the recovery report; review the last recorded event.')
        print('FAIL: ' + message)
        return 130 if isinstance(error, KeyboardInterrupt) else 1
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


if __name__ == '__main__':
    raise SystemExit(main())
