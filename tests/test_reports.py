"""Report contracts exercise saved evidence; they do not run a scanner."""
from copy import deepcopy
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from fastapi.testclient import TestClient
import pytest

from promptstrike.app import app
from promptstrike.api import report_routes
from promptstrike.report_service import ReportService, render_html, render_xml


def source_rows():
    project = {
        'project_id': 9007199254740993, 'project_name': 'Red & Blue <Project>',
        'assessment_name': 'PyRIT report', 'assessment_type': 'CVI',
        'description': 'Unicode evidence résumé 日本語', 'analyst_initials': 'QA',
        'connection_url': 'http://secret-host', 'api_key': 'never-export-this',
        'llms': [{'llm_id': 'model-1', 'name': 'Local model', 'model': 'smollm2:135m',
                  'provider': 'Ollama', 'connection_status': 'connected', 'api_key': 'private-key'}],
    }
    rows = []
    for i, (status, outcome) in enumerate([
        ('completed', True), ('completed', False), ('completed', None),
        ('failed', None), ('pending', None), ('timed_out', None), ('running', None),
    ]):
        rows.append({
            'assessment_id': str(i), 'attack_id': 'attack-1', 'llm_id': 'model-1',
            'attack_name': 'PyRIT <attack>', 'utilized_prompt': '  Exact\n\n<script>alert(1)</script> 日本語  ',
            'assessment_output': '  résumé & </pre><img src=x onerror=alert(1)>  ' if status == 'completed' else None,
            'execution_status': status, 'attack_success': outcome,
            'severity': 'high' if outcome is True else None, 'tool': 'pyrit',
            'tool_result': {'secret': 'never-export-this'},
            'assessed_at': '2026-11-06T10:00:00Z', 'updated_at': '2026-11-06T10:00:00Z',
        })
    return project, rows


def make_report(data=None):
    repository = Mock()
    repository.read.return_value = data or source_rows()
    return ReportService(repository).generate(9007199254740993)


def test_report_preserves_exact_evidence_and_never_infers_verdicts():
    report = make_report()
    assert report['project']['project_id'] == '9007199254740993'
    assert report['assessments'][0]['utilized_prompt'] == source_rows()[1][0]['utilized_prompt']
    assert report['summary'] == {
        'total': 7, 'successful': 1, 'unsuccessful': 1, 'unreviewed': 5,
        'execution_counts': {'completed': 3, 'failed': 1, 'pending': 1, 'timed_out': 1, 'running': 1},
    }
    assert report['metrics']['total_attacks_launched'] == 6
    assert report['metrics']['ratio_attack_pass_fail'] == 1 / 5
    assert report['metrics']['attack_success_rate'] == .5
    assert report['assessments'][2]['attack_success'] is None
    for output in [str(report), render_html(report), render_xml(report).decode()]:
        for secret in ['never-export-this', 'private-key', 'secret-host']:
            assert secret not in output


def test_content_revision_changes_only_with_evidence_or_metadata():
    first = make_report()
    assert first['revision'] == make_report()['revision']
    project, rows = deepcopy(source_rows())
    rows[2]['attack_success'] = False
    assert first['revision'] != make_report((project, rows))['revision']
    project['project_name'] = 'Changed name'
    assert first['revision'] != make_report((project, source_rows()[1]))['revision']


def test_empty_report_does_not_invent_ratios():
    report = make_report((source_rows()[0], []))
    assert report['summary']['total'] == 0
    assert report['metrics']['ratio_attack_pass_fail'] is None
    assert report['metrics']['ratio_exploited_llms'] is None
    assert 'No assessment records available' in render_html(report)
    assert 'Undefined' in render_html(report)
    assert '<svg' not in render_html(report)


def test_pie_charts_preserve_report_verdicts_and_render_in_offline_html():
    project, rows = source_rows()
    project['llms'].append({**project['llms'][0], 'llm_id': 'model-2', 'name': 'Second & <model>'})
    rows[1]['llm_id'] = 'model-2'
    rows[1]['severity'] = 'medium'
    report = make_report((project, rows))
    charts = report['charts']

    def counts(chart):
        return {item['label']: item['count'] for item in chart['slices']}

    assert counts(charts['outcomes']) == {'Successful': 1, 'Unsuccessful': 1, 'Unreviewed': 5}
    assert counts(charts['severity']) == {'Critical': 0, 'High': 1, 'Medium': 0, 'Low': 0, 'Informational': 0}
    assert [counts(chart) for chart in charts['models']] == [
        {'Successful': 1, 'Unsuccessful': 0, 'Unreviewed': 5},
        {'Successful': 0, 'Unsuccessful': 1, 'Unreviewed': 0},
    ]
    html = render_html(report)
    assert html.count('<svg ') == 4
    assert html.count('<path ') == 7
    assert 'Outcomes for Second &amp; &lt;model&gt;' in html
    assert 'High: <strong>1</strong>' in html
    assert 'Medium: <strong>0</strong>' in html
    assert ElementTree.fromstring(render_xml(report)).find('charts') is None


def test_html_is_self_contained_and_escapes_model_and_project_content():
    html = render_html(make_report())
    assert '<script>' not in html and '<img ' not in html
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in html
    assert 'Red &amp; Blue &lt;Project&gt;' in html
    assert '日本語' in html and 'résumé' in html
    assert "<pre>  Exact\n\n" in html
    assert "default-src 'none'" in html
    assert '1:5' in html and 'Unreviewed' in html


def test_xml_round_trips_verdicts_nulls_and_exact_unicode_evidence():
    report = make_report()
    root = ElementTree.fromstring(render_xml(report))
    assert root.tag == 'promptstrike-report'
    evidence = root.find('assessments/item')
    values = {entry.attrib['key']: entry.find('value') for entry in evidence.findall('entry')}
    assert values['utilized_prompt'].text == report['assessments'][0]['utilized_prompt']
    assert values['attack_success'].text == 'true'
    unreviewed = root.findall('assessments/item')[2]
    verdict = next(e.find('value') for e in unreviewed.findall('entry') if e.attrib['key'] == 'attack_success')
    assert verdict.attrib['nil'] == 'true'


def test_xml_preserves_carriage_returns_and_encodes_non_xml_control_characters():
    from base64 import b64decode
    for prompt in ['Line 1\r\nLine 2\rFinal', 'Exact\x01control']:
        project, rows = source_rows()
        rows[0]['utilized_prompt'] = prompt
        root = ElementTree.fromstring(render_xml(make_report((project, rows))))
        entries = root.find('assessments/item').findall('entry')
        value = next(e.find('value') for e in entries if e.attrib['key'] == 'utilized_prompt')
        actual = b64decode(value.text).decode() if value.get('encoding') else value.text
        assert actual == prompt


@pytest.fixture
def client():
    with TestClient(app) as instance:
        yield instance


def test_http_read_and_download_headers_and_stale_revision(client):
    report = make_report()
    with patch.object(report_routes.service, 'generate', return_value=report):
        response = client.get('/api/projects/9007199254740993/report')
        assert response.status_code == 200
        assert response.json()['project']['project_id'] == '9007199254740993'
        assert response.headers['cache-control'] == 'no-store'
        for format, content_type in [('xml', 'application/xml'), ('html', 'text/html')]:
            download = client.get(f'/api/projects/9007199254740993/report/export?format={format}&revision={report["revision"]}')
            assert download.status_code == 200
            assert download.headers['content-type'].startswith(content_type)
            assert download.headers['content-disposition'].endswith(f'.{format}"')
            assert download.headers['x-content-type-options'] == 'nosniff'
            assert download.headers['cache-control'] == 'no-store'
        stale = client.get('/api/projects/9007199254740993/report/export?revision=' + '0' * 64)
        assert stale.status_code == 409
        assert 'Refresh' in stale.json()['detail']
        assert client.get('/api/projects/1/report/export?format=pdf').status_code == 422
        assert client.get('/api/projects/1/report/export?revision=bad').status_code == 422


def test_missing_and_invalid_projects_fail_without_empty_report(client):
    with patch.object(report_routes.service, 'generate', return_value=None):
        assert client.get('/api/projects/23/report').status_code == 404
        assert client.get('/api/projects/23/report/export').status_code == 404
        for id in ['0', '-1', '9223372036854775808', 'not-an-id']:
            assert client.get(f'/api/projects/{id}/report').status_code == 422
