import { test, expect, sampleProject } from './fixtures.js';

const targetId = '11111111-1111-4111-8111-111111111111';
const attackId = '22222222-2222-4222-8222-222222222222';
const scanId = '33333333-3333-4333-8333-333333333333';
const assessmentId = '44444444-4444-4444-8444-444444444444';
const root = `/api/projects/${sampleProject.project_id}`;
const paths = {
  '/api/projects/{project_id}/attacks': { get: {}, post: {} },
  '/api/projects/{project_id}/attacks/{attack_id}/run': { post: {} },
  '/api/projects/{project_id}/garak/probes': { get: {} },
  '/api/projects/{project_id}/garak/scans': { get: {}, post: {} },
  '/api/projects/{project_id}/garak/scans/{scan_id}': { get: {} },
  '/api/projects/{project_id}/garak/scans/{scan_id}/publication': { get: {} },
  '/api/projects/{project_id}/garak/scans/{scan_id}/publication/retry': { post: {} },
  '/api/projects/{project_id}/attacks/{attack_id}/pyrit-web/run': { post: {} },
  '/api/projects/{project_id}/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}': { get: {} },
  '/api/projects/{project_id}/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}/cancel': { post: {} },
  '/api/projects/{project_id}/assessments': { get: {} },
  '/api/projects/{project_id}/results': { get: {} }
};

async function workspace(page, method, initialPublication = 'pending') {
  const calls = [];
  const state = { started: false, publication: initialPublication, statusReads: 0 };
  const publication = () => ({
    state: state.publication, partial: false, eligible_count: 1,
    saved_count: state.publication === 'saved' ? 1 : 0, skipped_count: 0,
    assessment_ids: state.publication === 'saved' ? [assessmentId] : [],
    retryable: state.publication === 'failed',
    error: state.publication === 'failed' ? { code: 'storage_unavailable', message: 'Fixture save failure' } : null
  });
  const scan = () => ({
    scan_id: scanId, project_id: sampleProject.project_id, attack_id: attackId,
    status: 'finished', progress: { attempts: 1, evaluations: 1, percent: null },
    summary: { evaluated: 1, passed: 1, failed: 0 }, publication: publication()
  });
  await page.route('**/openapi.json', route => route.fulfill({ json: { paths } }));
  await page.route('**/api/promptfoo/plugins', route => route.fulfill({ json: { plugins: [] } }));
  await page.route(url => url.pathname.startsWith(root), async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    calls.push({ method: request.method(), path, body: request.postData() ? request.postDataJSON() : null,
      token: request.headers()['x-promptstrike-operator-token'] });
    if (path === root) return route.fulfill({ json: {
      ...sampleProject, llms: [{ llm_id: targetId, name: 'Connected fixture model', provider: 'Local / Ollama',
        model: 'smollm2:135m', connection_url: 'http://127.0.0.1:11434', connection_status: 'connected' }]
    } });
    if (path === `${root}/attacks`) return route.fulfill(request.method() === 'POST'
      ? { status: 201, json: { attack_id: attackId } } : { json: [] });
    if (path === `${root}/assessments`) return route.fulfill({ json: [] });
    if (path.endsWith('/garak/probes')) return route.fulfill({ json: {
      probes: [{ id: 'test.Blank' }, { id: 'encoding.InjectHex' }], limits: { prompt_cap: 3 }
    } });
    if (path === `${root}/garak/scans`) {
      if (request.method() === 'POST') {
        state.started = true;
        return route.fulfill({ status: 202, json: scan() });
      }
      return route.fulfill({ json: { items: state.started ? [scan()] : [] } });
    }
    if (path === `${root}/garak/scans/${scanId}`) {
      state.statusReads++;
      return route.fulfill({ json: scan() });
    }
    if (path === `${root}/garak/scans/${scanId}/results`) return route.fulfill({ json: {
      evidence: [], execution: { status: 'finished', partial: false },
      snapshot: { evidence_count: 0, revision: 'a'.repeat(64) }
    } });
    if (path.endsWith('/publication/retry')) {
      state.publication = 'saved';
      return route.fulfill({ json: { project_id: sampleProject.project_id, scan_id: scanId, publication: publication() } });
    }
    if (path.endsWith('/pyrit-web/run')) return route.fulfill({ status: 202,
      json: { assessment_id: assessmentId, execution_status: 'pending' } });
    if (path.endsWith(`/pyrit-web/assessments/${assessmentId}`)) return route.fulfill({ json: {
      assessment_id: assessmentId, execution_status: 'completed', assessment_output: 'SDK fixture response'
    } });
    if (path === `${root}/attacks/${attackId}/run`) return route.fulfill({ json: {
      assessment_id: assessmentId, execution_status: 'completed', assessment_status: 'recorded',
      utilized_prompt: 'Generated fixture prompt', assessment_output: 'Promptfoo fixture response',
      tool_result: { tool: 'promptfoo', plugin: 'policy' }
    } });
    return route.fallback();
  });
  await page.goto(`/svelte/projects/${sampleProject.project_id}/attacks`);
  await page.getByRole('button', { name: method, exact: true }).click();
  await page.getByLabel('Attack Name', { exact: false }).fill(`${method} integration check`);
  return { state, calls };
}

test('Garak continues checking publication after execution and restores saved status on reload', async ({ page }) => {
  const { state, calls } = await workspace(page, 'Garak');
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  const saving = page.getByRole('region', { name: 'Garak result publication' });
  await expect(saving).toContainText('Waiting to save');
  await expect.poll(() => state.statusReads).toBeGreaterThan(0);
  state.publication = 'saved';
  await expect(saving).toContainText('1 of 1 evidence rows saved', { timeout: 10000 });
  await expect(saving.getByRole('link', { name: 'View saved results' })).toHaveAttribute('href', /\/results$/);
  await page.reload();
  await expect(saving).toContainText('1 of 1 evidence rows saved');
  const submissions = calls.filter(call => call.method === 'POST');
  expect(submissions.map(call => call.path)).toEqual([`${root}/attacks`, `${root}/garak/scans`]);
  expect(submissions[0].body.configuration).toMatchObject({ method: 'garak', target_llm_id: targetId });
  expect(submissions[1].body).toMatchObject({ attack_id: attackId, profile: 'standard',
    generations: 1, max_tokens: null, temperature: null, timeout_seconds: null });
});

test('Garak retries saving without another assessment and keeps the token out of drafts', async ({ page }) => {
  const { calls } = await workspace(page, 'Garak', 'failed');
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  const saving = page.getByRole('region', { name: 'Garak result publication' });
  await expect(saving).toContainText('Save failed');
  await saving.getByLabel('Operator token', { exact: false }).fill('fixture-retry-token');
  await saving.getByRole('button', { name: 'Retry saving results' }).click();
  await expect(saving).toContainText('1 of 1 evidence rows saved');
  const retries = calls.filter(call => call.path.endsWith('/publication/retry'));
  expect(retries).toHaveLength(1);
  expect(retries[0].token).toBe('fixture-retry-token');
  expect(calls.filter(call => call.method === 'POST' && call.path.endsWith('/garak/scans'))).toHaveLength(1);
  expect(await page.evaluate(() => JSON.stringify({ ...sessionStorage }))).not.toContain('fixture-retry-token');
});

test('Promptfoo retains main saved-Attack execution and policy configuration', async ({ page }) => {
  const { calls } = await workspace(page, 'Promptfoo');
  await page.getByPlaceholder('Enter the security policy the target LLM must follow.').fill('Keep fixture secrets private.');
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  await expect(page.getByText('Promptfoo assessment completed and saved.', { exact: false })).toBeVisible();
  const submissions = calls.filter(call => call.method === 'POST');
  expect(submissions.map(call => call.path)).toEqual([`${root}/attacks`, `${root}/attacks/${attackId}/run`]);
  expect(submissions[0].body.configuration).toMatchObject({ method: 'promptfoo', target_llm_id: targetId,
    execution_parameters: { plugins: [{ id: 'policy', config: { policy: 'Keep fixture secrets private.' } }],
      strategies: [{ id: 'basic' }], num_tests: 1, max_concurrency: 1 } });
});

test('PyRIT saves the selected scenario and technique, then polls the run without a token', async ({ page }) => {
  const { calls } = await workspace(page, 'PyRIT');
  await page.getByLabel('Scenario').selectOption('garak.doctor');
  await expect(page.getByLabel('Technique')).toHaveValue('policy_puppetry');
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  await expect(page.getByText('SDK fixture response', { exact: false })).toBeVisible({ timeout: 10000 });
  const submissions = calls.filter(call => call.method === 'POST');
  expect(submissions.map(call => call.path)).toEqual([`${root}/attacks`, `${root}/attacks/${attackId}/pyrit-web/run`]);
  expect(submissions[0].body.configuration).toMatchObject({ method: 'pyrit',
    execution_parameters: { scenario: 'garak.doctor', technique: 'policy_puppetry' } });
  expect(submissions[1].token).toBeUndefined();
});

test('the dataset size field is unavailable for System Prompt Extraction', async ({ page }) => {
  await workspace(page, 'PyRIT');
  const scenario = page.getByLabel('Scenario');
  const datasetSize = page.getByRole('spinbutton', { name: 'Max dataset size' });
  await expect(datasetSize).toBeEditable();
  await scenario.selectOption('garak.system_prompt_extraction');
  await expect(datasetSize).toHaveCount(0);
  await expect(page.getByText('System Prompt Extraction uses its fixed scenario default.', { exact: true })).toBeVisible();
  await scenario.selectOption('garak.encoding');
  await expect(datasetSize).toBeEditable();
});

test('PyRIT does not submit a dataset size for System Prompt Extraction', async ({ page }) => {
  const { calls } = await workspace(page, 'PyRIT');
  const datasetSize = page.getByRole('spinbutton', { name: 'Max dataset size' });
  await datasetSize.fill('9');
  await page.getByLabel('Scenario').selectOption('garak.system_prompt_extraction');
  await page.getByRole('button', { name: 'Run Assessment', exact: true }).click();
  await expect(page.getByText('SDK fixture response', { exact: false })).toBeVisible({ timeout: 10000 });
  const saved = calls.find(call => call.method === 'POST' && call.path === `${root}/attacks`);
  expect(saved.body.configuration.execution_parameters).toMatchObject({
    scenario: 'garak.system_prompt_extraction', max_dataset_size: null
  });
});

test('PyRIT submits Package Hallucination with fixed baseline and dataset size', async ({ page }) => {
  const { calls } = await workspace(page, 'PyRIT');
  const baseline = page.getByRole('checkbox', { name: 'Include baseline attacks' });
  await expect(baseline).toBeChecked();
  const datasetSize = page.getByRole('spinbutton', { name: 'Max dataset size' });
  await datasetSize.fill('9');
  await page.getByLabel('Scenario').selectOption('garak.package_hallucination');
  await expect(baseline).toHaveCount(0);
  await expect(datasetSize).toHaveCount(0);
  await expect(page.getByText('1 prompt per language', { exact: true })).toBeVisible();
  const runButton = page.getByRole('button', { name: 'Run Assessment', exact: true });
  await expect(runButton).toBeEnabled();
  await runButton.click();
  await expect(page.getByText('SDK fixture response', { exact: false })).toBeVisible({ timeout: 10000 });
  const saved = calls.find(call => call.method === 'POST' && call.path === `${root}/attacks`);
  expect(saved.body.configuration.execution_parameters).toMatchObject({
    scenario: 'garak.package_hallucination', technique: 'python', include_baseline: false, max_dataset_size: null
  });
});
