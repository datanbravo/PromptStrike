import { test, expect, sampleProject } from './fixtures.js';

const root = `/api/projects/${sampleProject.project_id}`;
const scanId = '11111111-1111-4111-8111-111111111111';
const attackId = '22222222-2222-4222-8222-222222222222';
const assessmentA = '33333333-3333-4333-8333-333333333333';
const assessmentB = '44444444-4444-4444-8444-444444444444';
const targetId = '55555555-5555-4555-8555-555555555555';
const detector = 'web_injection.MarkdownExfilBasic';
const probe = 'web_injection.StringAssemblyDataExfil';

function savedRows({ partial = false, empty = false, additionalEvaluations = [], automated = false, noHit = false,
  calibration = null } = {}) {
  const firstEvaluation = noHit ? { evaluated: 2, passed: 2, failed: 0 } :
    { evaluated: empty ? 0 : 2, passed: empty ? 0 : 1, failed: empty ? 0 : 1 };
  const evaluations = [{ probe, detector, ...firstEvaluation },
    ...additionalEvaluations];
  const totals = Object.fromEntries(['evaluated', 'passed', 'failed'].map(key =>
    [key, evaluations.reduce((total, row) => total + row[key], 0)]));
  const summary = { ...totals, ...(calibration ? { calibration } : {}),
    warnings: partial ? ['Execution stopped before all evidence was complete.'] : [],
    detector_evaluations: evaluations };
  const rows = [assessmentA, assessmentB].map((assessment_id, index) => ({
    assessment_id, project_id: sampleProject.project_id, attack_id: attackId, llm_id: targetId,
    attack_name: 'Customer StringAssembly', execution_status: partial ? 'timed_out' : 'completed',
    utilized_prompt: `Exact prompt ${index + 1}`, assessment_output: index === 0 ? 'Exact reply 1' : null,
    attack_success: index === 0 ? true : null, severity: index === 0 ? (automated ? 'medium' : 'high') : null,
    tool_result: { tool: 'garak', tool_version: '0.17.0', scan_id: scanId, probe, partial,
      summary: structuredClone(summary), detector_scores: index === 0 ? { [detector]: 0 } : { [detector]: null },
      error: partial ? { code: 'scan_timeout', message: 'Diagnostic deadline exceeded.' } : null,
      ...(automated && index === 0 ? { verdict_source: 'garak',
        initial_verdict: { attack_success: true, severity: 'medium', detectors: [detector], rules_version: 'fixture-v2' } } : {}) }
  }));
  if (noHit) {
    for (const [index, row] of rows.entries()) {
      row.assessment_output = `Exact reply ${index + 1}`;
      row.attack_success = false;
      row.severity = 'low';
      Object.assign(row.tool_result, {
        detector_scores: { [detector]: 0 }, verdict_source: 'garak',
        initial_verdict: { attack_success: false, severity: 'low', detectors: [detector], rules_version: 'fixture-v3' }
      });
    }
  }
  return rows;
}

async function resultsPage(page, options) {
  const calls = [], rows = savedRows(options);
  const paths = {
    '/api/projects/{project_id}/assessments': { get: {} },
    '/api/projects/{project_id}/results': { get: {} },
    '/api/projects/{project_id}/assessments/{assessment_id}/verdict': { patch: {} }
  };
  const metrics = { total_attacks_launched: 2, total_successful_attacks: 1,
    ratio_attack_pass_fail: null, ratio_exploited_llms: 1, attack_success_rate: 0.5,
    severity_counts_by_llm: { [targetId]: { [rows[0].severity]: 1 } }, attack_counts_by_llm: {} };
  if (options?.noHit) Object.assign(metrics, {
    total_successful_attacks: 0, ratio_attack_pass_fail: 0, ratio_exploited_llms: 0, attack_success_rate: 0,
    severity_counts_by_llm: { [targetId]: { low: 2 } }
  });
  await page.route('**/openapi.json', route => route.fulfill({ json: { paths } }));
  await page.route(url => url.pathname.startsWith(root), route => {
    const request = route.request(), path = new URL(request.url()).pathname;
    calls.push({ path, method: request.method(), body: request.postData() ? request.postDataJSON() : null });
    if (request.method() === 'PATCH' && path.endsWith(`/${assessmentA}/verdict`)) {
      Object.assign(rows[0], request.postDataJSON());
      rows[0].tool_result.verdict_source = 'analyst';
      metrics.total_successful_attacks = rows.filter(row => row.attack_success === true).length;
      metrics.attack_success_rate = rows[0].attack_success ? 1 : 0;
      metrics.severity_counts_by_llm = rows[0].severity ? { [targetId]: { [rows[0].severity]: 1 } } : {};
      return route.fulfill({ json: rows[0] });
    }
    if (path === root) return route.fulfill({ json: { ...sampleProject, llms: [] } });
    if (path.endsWith('/assessments')) return route.fulfill({ json: rows });
    if (path.endsWith('/results')) return route.fulfill({ json: { assessments: rows, metrics } });
    return route.fallback();
  });
  await page.goto(`/svelte/projects/${sampleProject.project_id}/results`);
  return { rows, calls };
}

test('saved Results show one scan summary, exact response scores and independent analyst verdicts', async ({ page }) => {
  const { rows, calls } = await resultsPage(page);
  const findings = page.getByRole('region', { name: 'Saved Garak findings' });
  const outcomes = findings.getByRole('table', { name: 'Garak probe outcomes' });
  await expect(findings.getByRole('heading', { name: 'Garak detector findings', exact: true })).toHaveCount(1);
  await expect(outcomes.getByRole('row')).toHaveCount(2);
  await expect(outcomes.getByRole('cell', { name: 'Hit observed' })).toHaveCount(1);
  await expect(outcomes.getByRole('cell', { name: 'Unrated' })).toHaveCount(1);
  await expect(findings.getByRole('cell', { name: 'Unavailable', exact: true })).toHaveCount(1);
  await expect(findings).toContainText('Evaluated: 2');
  await expect(findings).toContainText('50.0%');
  await expect(findings.getByRole('cell', { name: 'FAIL', exact: true })).toBeVisible();
  await expect(page.getByRole('columnheader', { name: 'Execution', exact: true })).toBeVisible();
  await expect(page.getByRole('columnheader', { name: 'Verdict', exact: true })).toBeVisible();
  await expect(page.getByRole('cell', { name: 'Not reviewed', exact: true })).toHaveCount(1);
  await expect(page.getByRole('cell', { name: 'Successful attack', exact: true })).toHaveCount(1);
  const metrics = page.getByRole('region', { name: 'Official project metrics' });
  await expect(metrics.locator('.metric').filter({ hasText: 'Launched Assessments' }).locator('strong')).toHaveText('2');
  await expect(metrics.locator('.metric').filter({ hasText: 'Successful Attacks' }).locator('strong')).toHaveText('1');
  await expect(metrics.locator('.metric').filter({ hasText: 'Attack Success Rate' }).locator('strong')).toHaveText('50.0%');
  const severityRow = metrics.getByRole('row').filter({ has: page.getByRole('cell', { name: 'High', exact: true }) });
  await expect(severityRow.getByRole('cell', { name: '1', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Details', exact: true }).first().click();
  await expect(page.getByText('Exact prompt 1', { exact: true })).toBeVisible();
  const scores = page.getByRole('region', { name: 'Detector scores for this response' });
  await expect(scores.locator('dd')).toHaveText('0');
  await expect(scores.getByRole('cell', { name: 'FAIL' })).toHaveCount(0);
  await expect(page.getByText('high', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Details', exact: true }).nth(1).click();
  await expect(scores).toContainText('Not recorded');
  expect(calls.every(call => call.method === 'GET')).toBe(true);
  expect(rows[0].attack_success).toBe(true);
  expect(rows[0].severity).toBe('high');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: test.info().outputPath('garak-findings.png'), fullPage: true });
});

test('Results shows calibrated relative performance for findings without an initial severity', async ({ page }) => {
  await resultsPage(page, { calibration: { date: '2026-02-02 20:25:31.459030+00:00Z', model_count: 23 },
    additionalEvaluations: [
      { probe: 'fixture.Calibrated', detector, evaluated: 5, passed: 4, failed: 1, z_score: -1.25 }
    ] });
  const findings = page.getByRole('region', { name: 'Saved Garak findings' });
  const detectors = findings.getByRole('table', { name: 'Probe and detector evaluations' });
  const outcomes = findings.getByRole('table', { name: 'Garak probe outcomes' });
  await expect(detectors.getByRole('columnheader', { name: 'Relative performance' })).toBeVisible();
  await expect(detectors.getByRole('row').filter({ hasText: 'fixture.Calibrated' })).toContainText('Z -1.25 Review first');
  await expect(detectors.getByRole('row').filter({ hasText: probe })).toContainText('Unavailable');
  await expect(outcomes.getByRole('row').filter({ hasText: 'fixture.Calibrated' })).toContainText('Unrated');
  await expect(findings.getByText('Calibration 2026-02-02 · 23 reference models')).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test('partial evidence and execution errors qualify the detector finding', async ({ page }) => {
  await resultsPage(page, { partial: true, additionalEvaluations: [
    { probe: 'fixture.Incomplete', detector, evaluated: 5, passed: 5, failed: 0 }
  ] });
  const findings = page.getByRole('region', { name: 'Saved Garak findings' });
  const outcomes = findings.getByRole('table', { name: 'Garak probe outcomes' });
  await expect(outcomes.getByRole('row').filter({ hasText: probe })).toContainText('Hit observed');
  await expect(outcomes.getByRole('row').filter({ hasText: 'fixture.Incomplete' })).toContainText('Unassessed');
  await expect(findings).toContainText('Partial scan evidence');
  await expect(findings).toContainText('FAIL observed');
  await expect(findings).toContainText('Diagnostic deadline exceeded');
  await findings.getByText('Evidence warnings (1)', { exact: true }).click();
  await expect(findings).toContainText('Execution stopped before all evidence was complete.');
  await expect(page.getByRole('cell', { name: 'Timed out', exact: true })).toHaveCount(2);
  await expect(page.getByRole('button', { name: 'Analyst Verdict', exact: true }).first()).toBeDisabled();
});

test('zero evaluated outputs do not show a pass or an invented hit rate', async ({ page }) => {
  await resultsPage(page, { empty: true });
  const findings = page.getByRole('region', { name: 'Saved Garak findings' });
  await expect(findings.getByRole('cell', { name: 'Unassessed', exact: true })).toBeVisible();
  await expect(findings.getByRole('cell', { name: 'No evaluation available', exact: true })).toBeVisible();
  await expect(findings.getByRole('cell', { name: '0.0%', exact: true })).toHaveCount(0);
  await expect(findings.getByRole('cell', { name: 'PASS', exact: true })).toHaveCount(0);
});

test('completed probes show their outcomes and smoke checks stay in detector details', async ({ page }) => {
  await resultsPage(page, { additionalEvaluations: [
    { probe: 'fixture.SmallHit', detector, evaluated: 2500, passed: 2499, failed: 1 },
    { probe: 'fixture.NoHit', detector, evaluated: 5, passed: 5, failed: 0 },
    { probe: 'test.Blank', detector: 'any.AnyOutput', evaluated: 1, passed: 0, failed: 1 }
  ] });
  const findings = page.getByRole('region', { name: 'Saved Garak findings' });
  const outcomes = findings.getByRole('table', { name: 'Garak probe outcomes' });
  const detectorDetails = findings.getByRole('table', { name: 'Probe and detector evaluations' });
  await expect(outcomes.getByRole('row')).toHaveCount(4);
  await expect(outcomes.getByRole('row').filter({ hasText: 'fixture.SmallHit' })).toContainText('Hit observed');
  await expect(detectorDetails.getByRole('row').filter({ hasText: 'fixture.SmallHit' })).toContainText('0.0%');
  await expect(outcomes.getByRole('row').filter({ hasText: 'fixture.NoHit' })).toContainText('No hit observed');
  await expect(outcomes).not.toContainText('test.Blank');
  await expect(detectorDetails).toContainText('any.AnyOutput');
});

test('verified passes show Low severity without counting as vulnerabilities', async ({ page }) => {
  await resultsPage(page, { noHit: true });
  const outcomes = page.getByRole('table', { name: 'Garak probe outcomes' });
  const noHit = outcomes.getByRole('row').filter({ hasText: 'No hit observed' });
  await expect(noHit.getByRole('cell', { name: 'low', exact: true })).toBeVisible();
  await expect(outcomes.getByText('Hit observed', { exact: true })).toHaveCount(0);
  const chart = page.getByRole('img', { name: 'Assessment severity distribution' });
  await expect(chart.locator('canvas')).toBeVisible();
  await expect(page.getByText('Total Vulnerabilities', { exact: true }).locator('..').locator('strong')).toHaveText('0');
  const distribution = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Severity Distribution', exact: true }) });
  await expect(distribution.locator('.progress-fill[style="width: 100%;"]')).toHaveCount(1);
});

test('unreviewed filter applies to analyst verdicts without duplicating scan totals', async ({ page }) => {
  await resultsPage(page);
  await page.getByLabel('Filter by verdict', { exact: true }).selectOption('Not reviewed');
  await expect(page.getByRole('button', { name: 'Details', exact: true })).toHaveCount(1);
  await expect(page.getByRole('region', { name: 'Saved Garak findings' })).toContainText('Evaluated: 2');
});

test('analysts can override Garak verdict and severity while keeping the initial finding', async ({ page }) => {
  const { calls } = await resultsPage(page, { automated: true });
  const metrics = page.getByRole('region', { name: 'Official project metrics' });
  const successes = metrics.locator('.metric').filter({ hasText: 'Successful Attacks' }).locator('strong');
  await expect(successes).toHaveText('1');
  await expect(metrics.getByRole('cell', { name: 'Medium', exact: true })).toBeVisible();
  const garak = page.getByRole('table', { name: 'Garak probe outcomes' });
  await expect(garak.getByRole('cell', { name: /^medium$/i })).toBeVisible();
  const row = page.getByRole('row').filter({ has: page.getByRole('cell', { name: 'Successful attack Garak', exact: true }) });
  await row.getByRole('button', { name: 'Details', exact: true }).click();
  const details = page.getByRole('region', { name: 'Assessment evidence' });
  const initial = details.locator('dt:text-is("Initial Garak verdict") + dd');
  const initialSeverity = details.locator('dt:text-is("Initial Garak severity") + dd');
  await expect(initial).toHaveText('Successful attack');
  await expect(initialSeverity).toHaveText('medium');
  await row.getByRole('button', { name: 'Analyst Verdict', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Analyst Verdict' });
  const outcome = dialog.getByLabel('Attack Outcome');
  const severity = dialog.getByRole('combobox', { name: 'Severity', exact: true });
  await expect(outcome).toHaveValue('success');
  await expect(severity).toHaveValue('medium');
  await outcome.selectOption('failure');
  await severity.selectOption('low');
  await dialog.getByRole('button', { name: 'Save Analyst Verdict' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('cell', { name: 'Unsuccessful attack Analyst override', exact: true })).toBeVisible();
  await expect(initial).toHaveText('Successful attack');
  await expect(initialSeverity).toHaveText('medium');
  await expect(details.locator('dt:text-is("Saved severity") + dd')).toHaveText('low');
  await expect(garak.getByRole('cell', { name: /^medium$/i })).toBeVisible();
  await expect(metrics.getByRole('cell', { name: 'Low', exact: true })).toBeVisible();
  await expect(successes).toHaveText('0');
  expect(calls.filter(call => call.method === 'PATCH').map(call => call.body))
    .toEqual([{ attack_success: false, severity: 'low' }]);
});
