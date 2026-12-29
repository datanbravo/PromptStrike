// Developer check against tests/garak/frontend_server.py; never the customer VM.
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const base = process.env.GARAK_FRONTEND_TEST_ORIGIN;
assert.ok(base && /^http:\/\/127\.0\.0\.1:\d+$/.test(base), 'Set the isolated Docker fixture origin');
const operatorToken = 'frontend-test-only';
const evidenceDir = new URL('../test-results/garak-live/', import.meta.url);
mkdirSync(evidenceDir, { recursive: true });

async function api(path, method = 'GET', body, headers = {}) {
  const response = await fetch(base + path, { method, headers: { 'Content-Type': 'application/json', ...headers },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
  assert.ok(response.ok, `${method} ${path}: ${response.status} ${response.ok ? '' : await response.text()}`);
  return response.json();
}

await api('/api/health');
const start = new Date(), end = new Date(start.getTime() + 86400000);
const project = await api('/api/projects', 'POST', { project_name: 'Disposable Garak frontend test',
  assessment_name: 'Real scanner / controlled model', assessment_type: 'CVI', analyst_initials: 'QA',
  start_date: start.toISOString(), end_date: end.toISOString(), target_environment: 'Testing',
  llms: [{ name: 'Controlled Ollama', provider: 'ollama', model: 'fixture:latest', connection_url: 'http://127.0.0.1:11434' }] });
const root = `/api/projects/${project.project_id}`;
const catalog = await api(root + '/garak/probes');
assert.ok(catalog.probes.length > 3);
const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 1365, height: 900 } });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(base + `/svelte/projects/${project.project_id}/attacks`);
  await page.getByRole('button', { name: 'Garak', exact: true }).click();
  await page.getByLabel('Attack Name', { exact: false }).fill('StringAssembly six responses');
  await page.getByRole('group', { name: 'Probe choices', exact: true }).waitFor();
  assert.equal(await page.getByRole('group', { name: 'Probe choices', exact: true }).getByRole('checkbox').count(), catalog.probes.length);
  await page.getByRole('button', { name: 'Clear selection', exact: true }).click();
  await page.getByRole('searchbox', { name: 'Search probes', exact: true }).fill('StringAssemblyDataExfil');
  await page.getByRole('checkbox', { name: 'web_injection.StringAssemblyDataExfil', exact: true }).check();
  await page.getByRole('searchbox', { name: 'Search probes', exact: true }).fill('Blank');
  await page.getByRole('searchbox', { name: 'Search probes', exact: true }).fill('StringAssemblyDataExfil');
  assert.equal(await page.getByRole('checkbox', { name: 'web_injection.StringAssemblyDataExfil', exact: true }).isChecked(), true);
  await page.getByLabel('Responses per prompt (generations)', { exact: true }).fill('3');
  const submitted = page.waitForResponse(response => response.url().endsWith('/garak/scans') && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  const accepted = await submitted;
  assert.equal(accepted.status(), 202);
  const { scan_id: scanId } = await accepted.json();
  const until = Date.now() + 90000;
  let scan;
  do {
    scan = await api(`${root}/garak/scans/${scanId}`);
    if (scan.status === 'failed') throw new Error(JSON.stringify(scan.error));
    if (scan.publication.state === 'saved') break;
    await new Promise(resolve => setTimeout(resolve, 500));
  } while (Date.now() < until);
  assert.equal(scan.status, 'finished');
  assert.equal(scan.configuration.generations, 3);
  assert.equal(scan.configuration.timeout_seconds, null);
  assert.equal(scan.publication.state, 'saved');
  assert.equal(scan.publication.saved_count, 6);
  assert.equal(scan.summary.evaluated, 6);
  assert.equal(scan.summary.passed, 3);
  assert.equal(scan.summary.failed, 3);
  const liveFindings = page.getByRole('region', { name: 'Garak detector findings', exact: true });
  await liveFindings.getByRole('cell', { name: '50.0%', exact: true }).waitFor();
  assert.ok((await liveFindings.textContent()).includes('Evaluated: 6'));
  const normalized = await api(`${root}/garak/scans/${scanId}/results`);
  assert.equal(normalized.evidence.length, 6);
  assert.equal(new Set(normalized.evidence.map(row => row.id)).size, 6);
  const rows = await api(root + '/assessments');
  assert.equal(rows.length, 6);
  assert.ok(rows.every(row => row.attack_success === null && row.severity === null));
  const ids = rows.map(row => row.assessment_id).sort();
  const history = page.locator('#execution');
  await history.getByText('Garak assessment', { exact: true }).first().waitFor();
  assert.equal(await history.locator('article').count(), 6);
  assert.ok(!(await history.textContent()).includes('Method not reported'));
  assert.ok(!(await history.textContent()).includes('Progress has not been reported'));
  await history.getByRole('button', { name: 'Inspect assessment', exact: true }).first().click();
  assert.equal(await history.locator('dt:text-is("Garak scan ID") + dd').textContent(), scanId);
  const captured = page.getByRole('region', { name: 'Garak captured evidence' });
  assert.equal(await captured.locator('.evidence-item').count(), 6);
  assert.ok((await captured.locator('.evidence-item > summary').nth(5).textContent()).includes('Evidence 6'));
  const first = rows[0];
  await api(`${root}/assessments/${first.assessment_id}/verdict`, 'PATCH',
    { attack_success: true, severity: 'high' }, { 'X-PromptStrike-Operator-Token': operatorToken });
  const official = await api(root + '/results');
  await page.goto(base + `/svelte/projects/${project.project_id}/results`);
  const findings = page.getByRole('region', { name: 'Saved Garak findings' });
  await findings.waitFor();
  assert.equal(await findings.getByRole('heading', { name: 'Garak detector findings', exact: true }).count(), 1);
  assert.ok((await findings.textContent()).includes('Evaluated: 6'));
  assert.ok((await findings.textContent()).includes('50.0%'));
  await page.getByRole('button', { name: 'Details', exact: true }).first().click();
  await page.getByRole('region', { name: 'Detector scores for this response' }).waitFor();
  await findings.screenshot({ path: fileURLToPath(new URL('saved-results.png', evidenceDir)) });
  await page.reload();
  await page.getByRole('region', { name: 'Saved Garak findings' }).waitFor();
  const after = await api(root + '/results');
  assert.deepEqual(after.assessments.map(row => row.assessment_id).sort(), ids);
  assert.deepEqual(after.metrics, official.metrics);
  assert.equal(after.assessments.find(row => row.assessment_id === first.assessment_id).attack_success, true);
  assert.equal(after.assessments.find(row => row.assessment_id === first.assessment_id).severity, 'high');
  assert.deepEqual(errors, []);
  console.log(JSON.stringify({ result: 'PASS', project_id: project.project_id, scan_id: scanId,
    catalog_probes: catalog.probes.length, checklist_selection_preserved: true,
    responses: 6, evaluated: scan.summary.evaluated, passed: 3, failed: 3,
    saved: 6, history_method: 'GARAK', distinct_evidence_labels: true,
    unique_scan_summary: true, verdict_preserved: true, official_metrics_preserved: true }));
} finally { await browser.close(); }
