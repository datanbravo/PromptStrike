"""Fragmented report input, lifecycle enrichment and snapshot revisions."""
import json
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

from promptstrike.garak.garak_reports import ReportTail, write_snapshot
from promptstrike.garak.garak_runtime import observe_html
from promptstrike.garak.garak_service import ScanResult, html_state, save_normalized_report


def attempt(**changes):
    return {'entry_type': 'attempt', 'uuid': 'a', 'probe_classname': 'test.Blank',
            'prompt': {'text': 'café'}, 'outputs': [{'text': 'reply'}], **changes}


def test_fragmented_utf8_and_json_are_buffered_until_newline(tmp_path):
    path = tmp_path / 'report'
    tail = ReportTail(path)
    assert not tail.read() and not tail.warnings
    encoded = json.dumps(attempt(), ensure_ascii=False).encode('utf-8')
    split = encoded.index('é'.encode()) + 1
    path.write_bytes(encoded[:split])
    tail.read()
    assert not tail.records and not tail.warnings
    with path.open('ab') as stream:
        stream.write(encoded[split:])
    tail.read()
    assert not tail.records and not tail.warnings
    with path.open('ab') as stream:
        stream.write(b'\n')
    tail.read()
    assert tail.records == [attempt()] and not tail.warnings
    assert not tail.read() and tail.offset == len(encoded) + 1


def test_terminal_read_keeps_valid_unterminated_record_and_warns_on_truncation(tmp_path):
    path = tmp_path / 'report'
    path.write_text(json.dumps(attempt()) + '\n{broken\n' + json.dumps({'entry_type': 'completion'}))
    tail = ReportTail(path)
    tail.read()
    assert len(tail.records) == 1
    tail.read(final=True)
    assert tail.records[-1]['entry_type'] == 'completion'
    assert tail.warnings == ['Report line 2 is not valid JSON.']
    path.write_text(json.dumps(attempt()) + '\n{"entry_type":')
    tail = ReportTail(path)
    tail.read(final=True)
    assert tail.records == [attempt()] and tail.warnings == ['Report line 2 is not valid JSON.']


def test_truncated_or_replaced_report_does_not_merge_stale_attempts(tmp_path):
    path = tmp_path / 'report'
    path.write_text(json.dumps(attempt()) + '\n')
    tail = ReportTail(path)
    tail.read()
    replacement = tmp_path / 'new'
    replacement.write_text(json.dumps(attempt(uuid='b')) + '\n')
    replacement.replace(path)
    tail.read()
    assert [row['uuid'] for row in tail.records] == ['b']
    assert any('replaced or truncated' in warning for warning in tail.warnings)


def test_terminal_read_failure_retains_already_observed_evidence(tmp_path):
    path = tmp_path / 'scan.report.jsonl'
    path.write_text(json.dumps(attempt()) + '\n')
    tail = ReportTail(path)
    tail.read()
    path.unlink()
    result = ScanResult('scan', '1', 'target', 'model', ['test.Blank'], status='error')
    save_normalized_report(tmp_path, result, tail=tail)
    artifact = json.loads((tmp_path / 'scan.normalized.json').read_text())
    assert artifact['evidence'][0]['generated_response'] == 'reply'
    assert artifact['execution']['partial']
    assert 'Garak report is missing.' in artifact['summary']['warnings']


def test_later_scores_enrich_one_identity_and_change_revision_not_evidence_count(tmp_path):
    run = {'scan_id': 'scan', 'status': 'running', 'output': {'report': 'scan.report.jsonl'}}
    records = [attempt()]
    first = write_snapshot(tmp_path, run, records)
    assert write_snapshot(tmp_path, run, records) == first
    records.append(attempt(detector_results={'d': [1.0]}))
    second = write_snapshot(tmp_path, run, records)
    saved = json.loads((tmp_path / 'scan.normalized.json').read_text())
    assert first['revision'] != second['revision']
    assert second['evidence_count'] == second['attempts'] == 1
    assert saved['evidence'][0]['id'] == 'scan:a:0'
    assert saved['evidence'][0]['detector_scores'] == {'d': 1.0}
    assert saved['execution']['partial'] and second['live']
    assert not any('conflict' in warning for warning in saved['summary']['warnings'])


@pytest.mark.parametrize('fail', [False, True])
def test_html_generation_is_observed_without_changing_scanner_exceptions(tmp_path, monkeypatch, fail):
    def generate(*args, **kwargs):
        if fail:
            raise ValueError('HTML fixture failure')
        (tmp_path / 'scan.report.html').write_text('<html>summary</html>')
    command = SimpleNamespace(write_report_digest=generate)
    monkeypatch.setitem(sys.modules, 'garak', SimpleNamespace(command=command))
    observe_html(tmp_path)
    if fail:
        with pytest.raises(ValueError, match='HTML fixture failure'):
            command.write_report_digest()
    else:
        command.write_report_digest()
    state = html_state(tmp_path, 'finished')
    assert state['state'] == ('failed' if fail else 'ready')
    assert json.loads((tmp_path / 'scan.html-status.json').read_text())['state'] == state['state']
