import { test, expect, sampleProject } from './fixtures.js';

const projectId = sampleProject.project_id;
const targetId = '11111111-1111-4111-8111-111111111111';
const attackId = '22222222-2222-4222-8222-222222222222';
const scanId = '33333333-3333-4333-8333-333333333333';
const root = `/api/projects/${projectId}`;
const paths = Object.fromEntries([
  ['/api/projects/{project_id}/attacks', ['get', 'post']],
  ['/api/projects/{project_id}/garak/probes', ['get']],
  ['/api/projects/{project_id}/garak/scans', ['get', 'post']],
  ['/api/projects/{project_id}/garak/scans/{scan_id}', ['get']],
  ['/api/projects/{project_id}/garak/scans/{scan_id}/results', ['get']],
  ['/api/projects/{project_id}/assessments', ['get']]
].map(([path, methods]) => [path, Object.fromEntries(methods.map(method => [method, {}]))]));

async function workspace(page, { profile = 'standard', draft, catalogFailure = false, probes } = {}) {
  const calls = [];
  const profiles = {
    standard: { defaults: { generations: 5, max_tokens: 150, temperature: null, timeout_seconds: null, extended_detectors: true },
      limits: { generations_max: null, max_tokens_max: null, timeout_seconds_max: null } },
    diagnostic: { defaults: { generations: 1, max_tokens: 16, temperature: 0.1, timeout_seconds: 120, extended_detectors: false },
      limits: { generations_max: 1, max_tokens_max: 16, timeout_seconds_max: 120 } }
  };
  const state = { started: false, revision: 'a'.repeat(64), status: 'running', evidence: [],
    partial: true, publication: 'not_ready', evidenceFailure: false, catalogFailure,
    mismatch: false, statusFailure: false, assessments: [],
    timeoutSeconds: profiles[profile].defaults.timeout_seconds };
  const scan = () => ({ scan_id: scanId, project_id: projectId, status: state.status,
    configuration: { profile, generations: 3, max_tokens: 150, timeout_seconds: state.timeoutSeconds,
      inference: { generator: 'ollama.OllamaGeneratorChat', request_timeout_seconds: 30 } },
    results: { revision: state.revision },
    progress: { attempts: state.evidence.length, evaluations: 0, percent: null },
    publication: { state: state.publication, partial: state.partial, eligible_count: state.evidence.length,
      saved_count: state.publication === 'saved' ? state.evidence.length : 0,
      assessment_ids: [], skipped_count: 0, retryable: false, error: null } });
  await page.clock.install();
  if (draft) await page.addInitScript(({ projectId, draft }) => {
    if (!sessionStorage.getItem(`promptstrike.attackDraft.${projectId}`)) {
      sessionStorage.setItem(`promptstrike.attackDraft.${projectId}`, JSON.stringify(draft));
    }
  }, { projectId, draft });
  await page.route('**/openapi.json', route => route.fulfill({ json: { paths } }));
  await page.route('**/api/promptfoo/plugins', route => route.fulfill({ json: { plugins: [] } }));
  await page.route(url => url.pathname.startsWith(root), async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    calls.push({ path, method: request.method(), body: request.postData() ? request.postDataJSON() : null, query: url.search });
    if (path === root) return route.fulfill({ json: { ...sampleProject, llms: [
      { llm_id: targetId, name: 'Local model', provider: 'ollama', model: 'smollm2:135m',
        connection_url: 'http://127.0.0.1:11434', connection_status: 'connected' }
    ] } });
    if (path.endsWith('/garak/probes')) return state.catalogFailure
      ? route.fulfill({ status: 503, json: { detail: 'Catalog unavailable' } })
      : route.fulfill({ json: { default_profile: profile, profiles, probes: probes ?? [
        { id: 'test.Blank', description: 'Blank prompt' },
        { id: 'web_injection.StringAssemblyDataExfil', description: 'String assembly injection' }
      ] } });
    if (path.endsWith('/assessments')) return route.fulfill({ json: state.assessments });
    if (path.endsWith('/attacks')) return route.fulfill(request.method() === 'POST'
      ? { status: 201, json: { attack_id: attackId } } : { json: [] });
    if (path.endsWith('/garak/scans')) {
      if (request.method() === 'POST') {
        state.started = true;
        state.timeoutSeconds = request.postDataJSON().timeout_seconds ?? profiles[profile].defaults.timeout_seconds;
        return route.fulfill({ status: 202, json: scan() });
      }
      return route.fulfill({ json: { items: state.started ? [scan()] : [] } });
    }
    if (path.endsWith(`/${scanId}/cancel`)) {
      state.status = 'canceled';
      return route.fulfill({ json: scan() });
    }
    if (path.endsWith(`/${scanId}`)) return state.statusFailure
      ? route.fulfill({ status: 503, json: { detail: 'Status temporarily unavailable' } })
      : route.fulfill({ json: scan() });
    if (path.endsWith(`/${scanId}/results`)) {
      if (state.evidenceFailure) return route.fulfill({ status: 503, json: { detail: 'Snapshot temporarily unavailable' } });
      if (url.searchParams.has('revision') && state.mismatch) {
        state.mismatch = false;
        state.revision = 'f'.repeat(64);
        return route.fulfill({ status: 409, json: { detail: { code: 'snapshot_changed', revision: state.revision } } });
      }
      const offset = Number(url.searchParams.get('offset'));
      const total = state.evidence.length;
      const limit = Number(url.searchParams.get('limit') ?? total);
      const end = offset + limit;
      return route.fulfill({ json: { evidence: state.evidence.slice(offset, end), execution: { status: state.status, partial: state.partial },
        snapshot: { evidence_count: total, revision: state.revision },
        page: { offset, limit, total, next_offset: end < total ? end : null, revision: state.revision } } });
    }
    return route.fallback();
  });
  await page.goto(`/svelte/projects/${projectId}/attacks`);
  await page.getByRole('button', { name: 'Garak', exact: true }).click();
  await page.getByLabel('Attack Name', { exact: false }).fill('Customer UI check');
  return { calls, state };
}

const evidenceItem = { id: 'scan:attempt:0', attempt_id: 'attempt', output_index: 0,
  probe: 'web_injection.StringAssemblyDataExfil', utilized_prompt: '  Exact prompt\nsecond line  ',
  generated_response: '  Actual model response  ', detector_scores: {} };

test('standard sends selected generations and nullable defaults; draft survives reload', async ({ page }) => {
  const { calls } = await workspace(page);
  const generations = page.getByLabel('Responses per prompt (generations)', { exact: true });
  const deadline = page.getByRole('spinbutton', { name: /Total scan deadline/ });
  await expect(deadline).toHaveValue('');
  await expect(deadline).toHaveAccessibleDescription(/server default \(no total scan deadline\)/);
  await expect(generations).toHaveValue('1');
  await expect(generations).not.toHaveAttribute('max');
  await page.getByRole('button', { name: 'Clear selection', exact: true }).click();
  await page.getByRole('checkbox', { name: 'web_injection.StringAssemblyDataExfil', exact: true }).check();
  await generations.fill('3');
  await expect(page.getByText(/3 generations produce up to 6 responses/)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: test.info().outputPath('garak-options.png'), fullPage: true });
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  await expect.poll(() => calls.filter(c => c.method === 'POST').length).toBe(2);
  const submission = calls.find(c => c.path.endsWith('/garak/scans') && c.method === 'POST');
  expect(submission.body).toMatchObject({ attack_id: attackId, profile: 'standard', generations: 3,
    probes: ['web_injection.StringAssemblyDataExfil'], max_tokens: null, temperature: null, timeout_seconds: null });
  await page.reload();
  await expect(page.getByLabel('Responses per prompt (generations)', { exact: true })).toHaveValue('3');
  expect(calls.filter(c => c.method === 'POST')).toHaveLength(2);
});

test('invalid generations never submit, and backend diagnostic limits apply without a selector', async ({ page }) => {
  const { calls } = await workspace(page, { profile: 'diagnostic' });
  const generations = page.getByLabel('Responses per prompt (generations)', { exact: true });
  const deadline = page.getByRole('spinbutton', { name: /Total scan deadline/ });
  await expect(deadline).toHaveAttribute('max', '120');
  await expect(deadline).toHaveAccessibleDescription(/server default \(120 seconds\)/);
  await expect(generations).toHaveAttribute('max', '1');
  for (const value of ['', '0', '-1', '1.5', '2']) {
    await generations.fill(value);
    await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  }
  expect(calls.filter(c => c.method === 'POST')).toHaveLength(0);
  await generations.fill('1');
  await deadline.fill('121');
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  await expect(deadline).toHaveAttribute('aria-invalid', 'true');
  await expect(deadline).toHaveAccessibleDescription(/must not exceed 120/);
  expect(calls.filter(c => c.method === 'POST')).toHaveLength(0);

  await deadline.clear();
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  await expect.poll(() => calls.filter(c => c.method === 'POST').length).toBe(2);
  expect(calls.find(c => c.path.endsWith('/garak/scans') && c.method === 'POST').body)
    .toMatchObject({ profile: 'diagnostic', timeout_seconds: null });
  await page.getByText('Scan details', { exact: true }).click();
  await expect(page.locator('dt:text-is("Total deadline") + dd')).toHaveText('120 seconds');
});

test('standard rejects malformed deadlines and sends a valid explicit override', async ({ page }) => {
  const { calls } = await workspace(page);
  const deadline = page.getByRole('spinbutton', { name: /Total scan deadline/ });
  await deadline.pressSequentially('1e');
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  await expect(deadline).toHaveAttribute('aria-invalid', 'true');
  await expect(deadline).toHaveAccessibleDescription(/must be a positive whole number/);
  expect(calls.filter(c => c.method === 'POST')).toHaveLength(0);

  await deadline.fill('3600');
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  await expect.poll(() => calls.filter(c => c.method === 'POST').length).toBe(2);
  expect(calls.find(c => c.path.endsWith('/garak/scans') && c.method === 'POST').body.timeout_seconds).toBe(3600);
});

test('old explicit draft overrides remain visible and reset only on request', async ({ page }) => {
  const { calls } = await workspace(page, { draft: { method: 'garak', title: 'Restored',
    garakProbes: ['test.Blank'], tokenLimit: 16, temperature: 0.1, timeoutSeconds: 300 } });
  await expect(page.getByLabel('Total scan deadline', { exact: false })).toHaveValue('300');
  await expect(page.getByText(/Restored draft settings are retained/)).toBeVisible();
  await page.getByRole('button', { name: 'Reset Garak options', exact: true }).click();
  await expect(page.getByLabel('Total scan deadline', { exact: false })).toHaveValue('');
  await expect(page.getByLabel('Max Tokens', { exact: true })).toHaveValue('');
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  await expect.poll(() => calls.filter(c => c.method === 'POST').length).toBe(2);
  expect(calls.find(c => c.path.endsWith('/garak/scans') && c.method === 'POST').body.timeout_seconds).toBeNull();
});

test('live snapshots replace evidence and long running execution remains cancellable', async ({ page }) => {
  const { calls, state } = await workspace(page);
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  const evidence = page.getByRole('region', { name: 'Garak captured evidence' });
  await expect(evidence).toContainText('Evidence items available: 0');
  state.evidence = [evidenceItem];
  state.revision = 'b'.repeat(64);
  await page.clock.runFor(3000);
  await expect(evidence).toContainText('Evidence items available: 1');
  await evidence.locator('.evidence-item > summary').focus();
  await page.keyboard.press('Enter');
  await expect(evidence).toContainText('Exact prompt');
  await expect(evidence).toContainText('Actual model response');
  await page.screenshot({ path: test.info().outputPath('garak-live.png'), fullPage: true });
  state.evidence = [{ ...evidenceItem, generated_response: 'Enriched model response' }];
  state.revision = 'c'.repeat(64);
  await page.clock.runFor(3000);
  await expect(evidence.locator('.evidence-item')).toHaveCount(1);
  await expect(evidence).toContainText('Enriched model response');
  await page.clock.fastForward(310000);
  await expect(page.getByRole('button', { name: 'Cancel scan', exact: true })).toBeVisible();
  await page.getByText('Scan details', { exact: true }).click();
  await expect(page.locator('dt:text-is("Total deadline") + dd')).toHaveText('No total deadline');
  const cancel = page.getByRole('button', { name: 'Cancel scan', exact: true });
  await expect(cancel).toHaveClass(/\bdanger\b/);
  const dialog = page.getByRole('dialog', { name: 'Cancel Garak scan?' });
  const cancellations = () => calls.filter(call => call.method === 'POST' && call.path.endsWith('/cancel'));
  await cancel.click();
  await expect(dialog).toBeVisible();
  expect(cancellations()).toHaveLength(0);
  await dialog.getByRole('button', { name: 'Keep running' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(cancel).toBeFocused();
  expect(cancellations()).toHaveLength(0);
  await cancel.click();
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(cancel).toBeFocused();
  expect(cancellations()).toHaveLength(0);
  await cancel.click();
  await dialog.getByRole('button', { name: 'Confirm cancellation' }).click();
  await expect(page.locator('dt:text-is("Server status") + dd')).toHaveText('canceled');
  expect(cancellations()).toHaveLength(1);
  expect(calls.filter(c => c.method === 'POST' && c.path.endsWith('/garak/scans'))).toHaveLength(1);
});

test('evidence failure preserves displayed rows and can be retried without inference', async ({ page }) => {
  const { state, calls } = await workspace(page);
  state.evidence = [evidenceItem];
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  const evidence = page.getByRole('region', { name: 'Garak captured evidence' });
  await expect(evidence.locator('.evidence-item')).toHaveCount(1);
  state.evidenceFailure = true;
  state.revision = 'd'.repeat(64);
  await page.clock.runFor(3000);
  await expect(evidence.getByRole('alert')).toContainText('Evidence update unavailable');
  await expect(evidence.locator('.evidence-item')).toHaveCount(1);
  state.evidenceFailure = false;
  await evidence.getByRole('button', { name: 'Retry evidence update' }).click();
  await expect(evidence.getByRole('alert')).toHaveCount(0);
  expect(calls.filter(c => c.method === 'POST')).toHaveLength(2);
});

test('catalog failures disable launch until configuration can be reloaded', async ({ page }) => {
  const { state } = await workspace(page, { catalogFailure: true });
  await expect(page.getByRole('button', { name: 'Run Assessment', exact: true })).toBeDisabled();
  await expect(page.getByRole('alert')).toContainText('Catalog unavailable');
  state.catalogFailure = false;
  await page.getByRole('button', { name: 'Reload Garak configuration' }).click();
  await expect(page.getByRole('button', { name: 'Run Assessment', exact: true })).toBeEnabled();
});

test('live evidence pages show ten rows and reset when the snapshot changes', async ({ page }) => {
  const { state, calls } = await workspace(page);
  state.evidence = Array.from({ length: 23 }, (_, outputIndex) => ({
    ...evidenceItem, id: `scan:attempt:${outputIndex}`, output_index: outputIndex
  }));
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  const evidence = page.getByRole('region', { name: 'Garak captured evidence' });
  const rows = evidence.locator('.evidence-item');
  const pager = evidence.getByRole('navigation', { name: 'Evidence pages' });
  const previous = pager.getByRole('button', { name: 'Previous evidence' });
  const next = pager.getByRole('button', { name: 'Next evidence' });

  await expect(pager).toContainText('1–10 of 23');
  await expect(rows).toHaveCount(10);
  await expect(previous).toBeDisabled();
  await next.click();
  await expect(pager).toContainText('11–20 of 23');
  await expect(rows).toHaveCount(10);
  await expect(rows.first().locator('summary')).toContainText('Response 11');
  await next.click();
  await expect(pager).toContainText('21–23 of 23');
  await expect(rows).toHaveCount(3);
  await expect(next).toBeDisabled();
  await previous.click();
  await expect(pager).toContainText('11–20 of 23');
  await previous.click();
  await expect(pager).toContainText('1–10 of 23');

  await next.click();
  await expect(pager).toContainText('11–20 of 23');
  state.evidence.push({ ...evidenceItem, id: 'scan:attempt:23', output_index: 23 });
  state.revision = 'b'.repeat(64);
  await page.clock.runFor(3000);
  await expect(pager).toContainText('1–10 of 24');

  state.evidence.unshift({ ...evidenceItem, id: 'scan:new-attempt:0', probe: 'test.Blank' });
  state.mismatch = true;
  await next.click();
  await expect(pager).toContainText('1–10 of 25');
  await expect(previous).toBeDisabled();
  await expect(rows).toHaveCount(10);
  await expect(rows.first().locator('summary')).toContainText('test.Blank');
  const resultQueries = calls.filter(call => call.path.endsWith('/results')).map(call => new URLSearchParams(call.query));
  expect(resultQueries.every(query => query.get('limit') === '10')).toBe(true);
});

test('status read errors do not fail the scan or relaunch it', async ({ page }) => {
  const { state, calls } = await workspace(page);
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Cancel scan', exact: true })).toBeVisible();
  state.statusFailure = true;
  await page.clock.runFor(3000);
  await expect(page.getByText(/Execution update unavailable: Status temporarily unavailable/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Run Assessment', exact: true })).toBeDisabled();
  state.statusFailure = false;
  await page.clock.runFor(3000);
  await expect(page.getByText(/Execution update unavailable:/)).toHaveCount(0);
  expect(calls.filter(c => c.method === 'POST')).toHaveLength(2);
});

test('saved Garak history reads retained method and identities without changing other tools', async ({ page }) => {
  const { state, calls } = await workspace(page);
  state.assessments = [
    { assessment_id: 'saved-garak', attack_id: attackId, llm_id: targetId,
      execution_status: 'completed', assessed_at: '2026-11-15T20:18:04Z',
      utilized_prompt: 'Saved exact prompt', assessment_output: 'Saved exact response',
      attack_success: null, tool_result: { tool: 'garak', scan_id: scanId,
        probe: 'web_injection.StringAssemblyDataExfil', partial: false } },
    { assessment_id: 'partial-garak', attack_id: attackId, llm_id: targetId,
      execution_status: 'timed_out', assessed_at: '2026-11-15T20:20:04Z',
      utilized_prompt: 'Interrupted prompt', assessment_output: null,
      attack_success: null, tool_result: { tool: 'garak', scan_id: 'partial-scan', partial: true } },
    { assessment_id: 'other-tool', execution_tool: 'pyrit', execution_status: 'completed',
      attack_name: 'Existing PyRIT result', progress_percent: 100 }
  ];
  await page.reload();
  const history = page.locator('#execution');
  const saved = history.locator('article').filter({ hasText: 'GARAK' })
    .filter({ has: page.getByText('completed', { exact: true }) });
  await saved.getByRole('button', { name: 'Inspect assessment' }).click();
  await expect(saved).toContainText('GARAK');
  await expect(saved).toContainText('saved-garak');
  await expect(saved).toContainText(scanId);
  await expect(saved).toContainText('Saved exact response');
  await expect(saved).toContainText('Not reviewed');
  await expect(history).not.toContainText('Method not reported');
  await expect(history.locator('article').filter({ hasText: 'GARAK' })).toHaveCount(2);
  await expect(history.locator('article').filter({ hasText: 'GARAK' }).getByText('Progress has not been reported.')).toHaveCount(0);
  const other = history.locator('article').filter({ hasText: 'Existing PyRIT result' });
  await expect(other).toContainText('pyrit');
  await expect(other).toContainText('Backend-reported progress: 100%');
  const partial = history.locator('article').filter({ has: page.getByText('timed_out', { exact: true }) });
  await partial.getByRole('button', { name: 'Inspect assessment' }).click();
  await expect(partial).toContainText('partial-garak');
  await expect(partial).toContainText('No response recorded');
  await expect(partial).not.toContainText('No response recorded yet');
  await expect(partial).toContainText('Evidence is partial.');
  expect(calls.every(call => call.method === 'GET')).toBe(true);
  await partial.getByRole('button', { name: 'Hide details' }).click();
  await saved.getByRole('button', { name: 'Inspect assessment' }).click();
  await history.locator('.activity-list').evaluate(element => { element.scrollTop = 0; });
  await history.screenshot({ path: test.info().outputPath('garak-history.png') });
});

test('evidence labels distinguish attempts while preserving per-attempt generation numbers', async ({ page }) => {
  const { state } = await workspace(page);
  state.evidence = [evidenceItem,
    { ...evidenceItem, id: 'scan:attempt:1', output_index: 1 },
    { ...evidenceItem, id: 'scan:second-attempt:0', attempt_id: 'second-attempt', output_index: 0 }];
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  const evidence = page.getByRole('region', { name: 'Garak captured evidence' });
  const summaries = evidence.locator('.evidence-item > summary');
  await expect(evidence.getByText('Response numbers restart for each prompt attempt.')).toHaveCount(0);
  await expect(summaries.nth(0)).toContainText('Evidence 1');
  await expect(summaries.nth(0)).toContainText('Response 1');
  await expect(summaries.nth(1)).toContainText('Evidence 2');
  await expect(summaries.nth(1)).toContainText('Response 2');
  await expect(summaries.nth(2)).toContainText('Evidence 3');
  await expect(summaries.nth(2)).toContainText('Response 1');
  await summaries.nth(2).click();
  await expect(evidence.locator('.evidence-item').nth(2).locator('dt:text-is("Garak attempt ID") + dd')).toHaveText('second-attempt');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('terminal execution refreshes evidence even when the last observed revision is unchanged', async ({ page }) => {
  const { state, calls } = await workspace(page);
  state.evidence = [evidenceItem];
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  const evidence = page.getByRole('region', { name: 'Garak captured evidence' });
  await expect(page.getByRole('progressbar', { name: 'Garak scan progress' })).toBeVisible();
  await page.getByRole('button', { name: 'Cancel scan', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Cancel Garak scan?' });
  await expect(dialog).toBeVisible();
  const before = calls.filter(call => call.path.endsWith('/results')).length;
  state.status = 'finished'; state.partial = false; state.publication = 'saved';
  await page.clock.runFor(3000);
  await expect(page.locator('dt:text-is("Server status") + dd')).toHaveText('finished');
  await expect(dialog).toHaveCount(0);
  const saving = page.getByRole('region', { name: 'Garak result publication' });
  const savedHeading = saving.getByRole('heading', { name: 'Saved to Results', exact: true });
  await expect(savedHeading.locator('..')).toContainText('1 of 1 evidence rows saved');
  await expect.poll(() => calls.filter(call => call.path.endsWith('/results')).length).toBeGreaterThan(before);
  await expect(evidence).toContainText('Complete scan evidence.');
  expect(calls.filter(call => call.method === 'POST' && call.path.endsWith('/garak/scans'))).toHaveLength(1);
  expect(calls.filter(call => call.method === 'POST' && call.path.endsWith('/cancel'))).toHaveLength(0);
});

const checklistProbes = [
  { id: 'test.Blank', description: 'Blank prompt', compatible: true, active_by_default: false },
  { id: 'encoding.InjectHex', description: 'Hexadecimal transformation', compatible: true },
  { id: 'encoding.InjectBase64', description: 'Base64 transformation', compatible: true },
  { id: 'web_injection.StringAssemblyDataExfil', description: 'String concatenation', compatible: true },
  { id: 'image.Required', description: 'Image-only probe', compatible: false, compatibility_reason: 'Image input required.' },
  { id: 'asset.Missing', description: 'Needs a local asset', compatible: true,
    prerequisites: [{ kind: 'package', name: 'missing-package', scope: 'probe', available: false }] },
  { id: 'asset.Unverified', description: 'Unknown asset readiness', compatible: true,
    prerequisites: [{ kind: 'asset_or_service', name: 'unverified-model', scope: 'primary', available: null }] }
];

test('probe search preserves selection, supports more than three exact IDs and clears explicitly', async ({ page }) => {
  const { calls } = await workspace(page, { probes: checklistProbes });
  const search = page.getByRole('searchbox', { name: 'Search probes', exact: true });
  await search.fill('Hexadecimal');
  const hex = page.getByRole('checkbox', { name: 'encoding.InjectHex', exact: true });
  await hex.focus();
  await page.keyboard.press('Space');
  await search.fill('Base64');
  await page.getByRole('checkbox', { name: 'encoding.InjectBase64', exact: true }).check();
  await search.fill('String concatenation');
  await page.getByRole('checkbox', { name: 'web_injection.StringAssemblyDataExfil', exact: true }).check();
  await expect(page.getByText('4 selected · 1 shown', { exact: true })).toBeVisible();
  await search.fill('');
  await page.getByRole('checkbox', { name: 'Show selected', exact: true }).check();
  await expect(page.getByRole('group', { name: 'Probe choices', exact: true }).getByRole('checkbox')).toHaveCount(4);
  await expect(hex).toBeChecked();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.locator('.probe-checklist').screenshot({ path: test.info().outputPath('garak-checklist.png') });
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  await expect.poll(() => calls.filter(c => c.method === 'POST').length).toBe(2);
  expect(calls.find(c => c.method === 'POST' && c.path.endsWith('/garak/scans')).body.probes)
    .toEqual(['test.Blank', 'encoding.InjectHex', 'encoding.InjectBase64', 'web_injection.StringAssemblyDataExfil']);
});

test('clear, empty search, descriptions and prerequisite states stay explicit', async ({ page }) => {
  await workspace(page, { probes: checklistProbes });
  const search = page.getByRole('searchbox', { name: 'Search probes', exact: true });
  await expect(page.getByRole('checkbox', { name: 'image.Required', exact: true })).toBeDisabled();
  await expect(page.getByRole('checkbox', { name: 'asset.Missing', exact: true })).toBeDisabled();
  await search.fill('unverified');
  await expect(page.getByRole('checkbox', { name: 'asset.Unverified', exact: true })).toBeEnabled();
  await expect(page.getByText('Text compatible · Prerequisites unverified', { exact: true })).toBeVisible();
  await page.getByText('Prerequisites (1)', { exact: true }).click();
  await expect(page.getByText(/unverified-model.*Not verified/)).toBeVisible();
  await search.fill('nothing matches');
  await expect(page.getByText('No probes match this search.', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Clear selection', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Run Assessment', exact: true })).toBeDisabled();
  await search.fill('Blank');
  await page.getByRole('checkbox', { name: 'test.Blank', exact: true }).check();
  await expect(page.getByRole('button', { name: 'Run Assessment', exact: true })).toBeEnabled();
});

test('retired selections remain visible and removable instead of silently disappearing', async ({ page }) => {
  await workspace(page, { probes: checklistProbes, draft: { method: 'garak', garakProbes: ['retired.Probe'] } });
  const retired = page.getByRole('checkbox', { name: 'retired.Probe', exact: true });
  await expect(retired).toBeChecked();
  await expect(retired).toBeEnabled();
  await expect(page.getByRole('button', { name: 'Run Assessment', exact: true })).toBeDisabled();
  await retired.click();
  await expect(retired).toHaveCount(0);
  await page.getByRole('checkbox', { name: 'test.Blank', exact: true }).check();
  await expect(page.getByRole('button', { name: 'Run Assessment', exact: true })).toBeEnabled();
});

test('the same checklist serves the legacy Garak panel without its former three-probe cap', async ({ page }) => {
  let runtime;
  page.on('response', response => {
    if (/\/svelte\.js\?/.test(response.url())) runtime = response.url();
  });
  const { calls } = await workspace(page, { probes: checklistProbes });
  // Mount the unused component only in the test; do not add a production route.
  await page.evaluate(async ({ projectId, targetId, runtime }) => {
    if (!runtime) throw new Error('The running page did not expose its Svelte client runtime.');
    const [{ mount }, { default: GarakPanel }] = await Promise.all([
      import(runtime), import('/svelte/src/lib/attack/GarakPanel.svelte')
    ]);
    const target = document.createElement('div');
    target.id = 'legacy-garak-fixture';
    document.body.append(target);
    mount(GarakPanel, { target, props: { projectId, target: { llm_id: targetId } } });
  }, { projectId, targetId, runtime });
  const legacy = page.locator('#legacy-garak-fixture');
  await legacy.getByLabel('Assessment name', { exact: false }).fill('Legacy checklist');
  await legacy.getByRole('searchbox', { name: 'Search probes', exact: true }).fill('Hexadecimal');
  await legacy.getByRole('checkbox', { name: 'encoding.InjectHex', exact: true }).check();
  await legacy.getByRole('searchbox', { name: 'Search probes', exact: true }).fill('');
  await legacy.getByRole('checkbox', { name: 'test.Blank', exact: true }).check();
  await legacy.getByRole('checkbox', { name: 'web_injection.StringAssemblyDataExfil', exact: true }).check();
  await legacy.getByRole('checkbox', { name: 'Show selected', exact: true }).check();
  await expect(legacy.getByText('4 selected · 4 shown', { exact: true })).toBeVisible();
  await legacy.getByRole('button', { name: 'Start scan', exact: true }).click();
  await expect.poll(() => calls.filter(c => c.method === 'POST').length).toBe(2);
  expect(calls.find(c => c.method === 'POST' && c.path.endsWith('/garak/scans')).body.probes).toHaveLength(4);
});
