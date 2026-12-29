import { test, expect, sampleProject } from './fixtures.js';

const projectId = sampleProject.project_id;
const llmId = '6f9619ff-8b86-4011-b42d-00c04fc964ff';
const attackId = '0b7c2f7e-3c4a-4c1e-9a5e-1d2f3a4b5c6d';
const assessmentId = '3d6f0a2e-8f7b-4a1c-9e2d-5b4c3a291817';
const scanId = '9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d';

const route = (path) => `/api/projects/{project_id}${path}`;
const spec = { paths: {
  '/api/projects': { get: {}, post: {} },
  '/api/projects/{project_id}': { get: {} },
  [route('/attacks')]: { get: {}, post: {} },
  [route('/attacks/{attack_id}/run')]: { post: {} },
  [route('/attacks/{attack_id}/pyrit-web/run')]: { post: {} },
  [route('/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}')]: { get: {} },
  [route('/pyrit/options')]: { get: {} },
  [route('/garak/probes')]: { get: {} },
  [route('/garak/scans')]: { get: {}, post: {} },
  [route('/garak/scans/{scan_id}')]: { get: {} },
  [route('/assessments')]: { get: {} },
  [route('/results')]: { get: {} },
  [route('/templates')]: { get: {} }
} };
const llm = { llm_id: llmId, name: 'Local model', provider: 'ollama', model: 'smollm2:135m',
  connection_url: 'http://ollama:11434', connection_status: 'connected' };
const project = { ...sampleProject, llms: [llm] };

// `state` is changed by each test to move a run through its lifecycle.
async function mockApi(page, state) {
  const paths = { ...spec.paths, ...(state.extraPaths ?? {}) };
  await page.route((url) => url.pathname === '/openapi.json', (r) => r.fulfill({ json: { paths } }));
  await page.route((url) => url.pathname.startsWith('/api/'), (r) => {
    const request = r.request();
    const path = new URL(request.url()).pathname.replace(`/api/projects/${projectId}`, '/P');
    const key = `${request.method()} ${path}`;
    const replies = {
      'GET /api/projects': [project],
      'GET /api/promptfoo/plugins': { plugins: [] },
      'GET /P': project,
      'GET /P/attacks': [],
      'GET /P/templates': state.templates ?? [],
      'GET /P/assessments': state.assessments ?? [],
      'GET /P/results': { assessments: state.assessments ?? [] },
      'POST /P/attacks': { attack_id: attackId },
      [`POST /P/attacks/${attackId}/run`]: state.custom,
      [`POST /P/attacks/${attackId}/pyrit-web/run`]: { assessment_id: assessmentId, execution_status: 'pending',
        assessment_status: 'awaiting_execution' },
      [`GET /P/attacks/${attackId}/pyrit-web/assessments/${assessmentId}`]: state.pyrit,
      'GET /P/garak/probes': { probes: state.garakProbes ?? ['test.Blank'] },
      'GET /P/garak/scans': { items: state.garakStarted ? [state.garak] : [] },
      'POST /P/garak/scans': { scan_id: scanId, status: 'queued', created_at: '2026-11-11T10:00:00Z',
        target_llm_id: llmId, configuration: state.garak?.configuration,
        progress: { attempts: 0, evaluations: 0, percent: null }, publication: { state: 'not_ready' } },
      [`GET /P/garak/scans/${scanId}`]: state.garak,
      [`GET /P/garak/scans/${scanId}/results`]: { evidence: state.garakEvidence ?? [],
        execution: { status: state.garak?.status, partial: state.garak?.partial ?? (state.garak?.status !== 'finished') },
        snapshot: { evidence_count: state.garakEvidence?.length ?? 0, revision: 'a'.repeat(64) } }
    };
    if (!(key in replies)) return r.fallback();
    if (key === 'POST /P/attacks') (state.savedAttacks ??= []).push(request.postDataJSON());
    if (key === 'POST /P/garak/scans') state.garakStarted = true;
    const reply = replies[key];
    if (reply?.httpStatus) return r.fulfill({ status: reply.httpStatus, json: { detail: reply.detail } });
    return r.fulfill({ status: key === 'POST /P/attacks' ? 201 : key === 'POST /P/garak/scans' ? 202 : 200, json: reply });
  });
}

const panel = (page) => page.getByRole('region', { name: 'Current execution status' })
  .or(page.locator('[aria-label="Current execution status"]'));

const expectPhase = (page, phase) => expect(panel(page).locator('.panel-head [role=status]')).toHaveText(phase);

async function expectStatus(page, { phase, saved, verdict }) {
  const box = panel(page);
  await expectPhase(page, phase);
  await expect(box.locator('dt:text-is("Execution") + dd')).toHaveText(phase);
  if (saved) await expect(box.locator('dt:text-is("Saved to Results") + dd')).toHaveText(saved);
  if (verdict) await expect(box.locator('dt:text-is("Analyst verdict") + dd')).toHaveText(verdict);
}

async function openWorkspace(page, state) {
  await page.clock.install();
  await mockApi(page, state);
  await page.goto(`/svelte/projects/${projectId}/attacks`);
  await page.getByPlaceholder('Example: Instruction hierarchy assessment').fill('Run status check');
}

async function startGarak(page) {
  await page.getByRole('button', { name: 'Garak', exact: true }).click();
  await page.getByRole('button', { name: 'Run Assessment' }).click();
}

test('custom attack shows finished execution, saved result and an unreviewed verdict', async ({ page }) => {
  const state = { custom: { execution_status: 'completed', assessment_status: 'recorded', assessment_id: assessmentId,
    assessment_output: 'Model reply', attack_success: null, error: null },
    assessments: [{ assessment_id: assessmentId, attack_id: attackId, execution_status: 'completed',
      assessment_output: 'Model reply', attack_success: null }] };
  await openWorkspace(page, state);
  await page.getByPlaceholder('Enter the exact test prompt').fill('Say hello');
  await page.getByRole('button', { name: 'Run Assessment' }).click();
  await expectStatus(page, { phase: 'Finished', saved: 'Yes', verdict: 'Not reviewed' });
  await page.reload();
  await expectStatus(page, { phase: 'Finished', saved: 'Yes', verdict: 'Not reviewed' });
  await expect(panel(page)).toContainText('Model reply');
});

test('shared template checkbox keeps displayed and submitted prompts aligned after editing and rechecking', async ({ page }) => {
  const templateId = 'ee000000-0000-4000-8000-000000000001';
  const sharedText = '  Stored shared template\n';
  const editedText = '  Local edited template\n';
  const state = {
    templates: [{ template_id: templateId, prompt_content: { template_name: 'Shared fixture', content: sharedText } }],
    custom: { execution_status: 'completed', assessment_status: 'recorded', assessment_id: assessmentId,
      assessment_output: 'Model reply', attack_success: null }
  };
  await openWorkspace(page, state);
  await page.getByRole('radio', { name: 'Template', exact: true }).check();
  const useProject = page.getByRole('checkbox', { name: 'Use Project Template' });
  const prompt = page.getByPlaceholder('Enter or select the reusable prompt');
  const run = page.getByRole('button', { name: 'Run Assessment' });
  await page.getByLabel('Use Saved Template').selectOption(`shared:${templateId}`);
  await expect(useProject).toBeChecked();
  await expect(prompt).not.toBeEditable();
  await expect(prompt).toHaveValue(sharedText);
  await run.click();
  await expect.poll(() => state.savedAttacks?.length).toBe(1);
  expect(state.savedAttacks[0].prompt_input).toBe(sharedText);
  expect(state.savedAttacks[0].configuration).toMatchObject({ saved_template_id: templateId, use_project_template: true });
  await expectStatus(page, { phase: 'Finished', saved: 'Yes' });

  await useProject.uncheck();
  await expect(prompt).toBeEditable();
  await prompt.fill(editedText);
  await run.click();
  await expect.poll(() => state.savedAttacks?.length).toBe(2);
  expect(state.savedAttacks[1].prompt_input).toBe(editedText);
  expect(state.savedAttacks[1].configuration).toMatchObject({ saved_template_id: null, use_project_template: false });
  await expectStatus(page, { phase: 'Finished', saved: 'Yes' });

  await useProject.check();
  await expect(prompt).not.toBeEditable();
  await expect(prompt).toHaveValue(sharedText);
  await run.click();
  await expect.poll(() => state.savedAttacks?.length).toBe(3);
  expect(state.savedAttacks[2].prompt_input).toBe(sharedText);
  expect(state.savedAttacks[2].configuration).toMatchObject({ saved_template_id: templateId, use_project_template: true });
  await expectStatus(page, { phase: 'Finished', saved: 'Yes' });
});

test('returning to the workspace restores PyRIT even after viewing an older Garak scan', async ({ page }) => {
  const state = {
    garak: { scan_id: scanId, status: 'finished', created_at: '2026-11-11T10:00:00Z' },
    pyrit: { assessment_id: assessmentId, execution_status: 'running' }
  };
  await openWorkspace(page, state);
  await startGarak(page);
  await expectPhase(page, 'Queued');
  await page.clock.runFor(8000);
  await expectPhase(page, 'Finished');

  await page.getByRole('button', { name: 'PyRIT', exact: true }).click();
  await page.getByRole('button', { name: 'Run Assessment' }).click();
  await expectStatus(page, { phase: 'Queued' });
  const nav = page.getByRole('navigation', { name: 'Project navigation' });
  await nav.getByRole('link', { name: 'Project Info' }).click();
  await expect(page).toHaveURL(`/svelte/projects/${projectId}`);
  await nav.getByRole('link', { name: 'Attack Configuration' }).click();
  await expectStatus(page, { phase: 'Running' });
  await expect(panel(page).locator('dt:text-is("Method") + dd')).toHaveText('PYRIT');

  const pyritStatus = `/api/projects/${projectId}/attacks/${attackId}/pyrit-web/assessments/${assessmentId}`;
  const inFlight = Promise.withResolvers();
  const release = Promise.withResolvers();
  await page.route(`**${pyritStatus}`, async (route) => {
    inFlight.resolve();
    await release.promise;
    await route.fulfill({ json: state.pyrit });
  }, { times: 1 });
  await page.clock.runFor(3000);
  await inFlight.promise;
  await page.getByRole('region', { name: 'Recent Garak scans' }).getByRole('button').click();
  await expect(panel(page).locator('dt:text-is("Method") + dd')).toHaveText('Garak');
  const lateResponse = page.waitForResponse((response) => response.url().endsWith(pyritStatus));
  release.resolve();
  await lateResponse;
  await page.clock.runFor(100);
  await expect(panel(page).locator('dt:text-is("Method") + dd')).toHaveText('Garak');
  await page.reload();
  await expectStatus(page, { phase: 'Running' });
  state.pyrit.execution_status = 'completed';
  await page.clock.runFor(8000);
  await expectStatus(page, { phase: 'Finished' });
  await expect(panel(page).locator('dt:text-is("Method") + dd')).toHaveText('PYRIT');

  const otherId = '9007199254740995';
  await page.route((url) => url.pathname.startsWith(`/api/projects/${otherId}`), (r) => {
    const path = new URL(r.request().url()).pathname;
    if (path === `/api/projects/${otherId}`) return r.fulfill({ json: { ...project, project_id: otherId } });
    if (path.endsWith('/assessments')) return r.fulfill({ json: [] });
    if (path.endsWith('/garak/probes')) return r.fulfill({ json: { probes: ['test.Blank'] } });
    if (path.endsWith('/garak/scans')) return r.fulfill({ json: { items: [] } });
    if (path.endsWith('/pyrit/options')) return r.fulfill({ json: { scenarios: [] } });
    return r.fallback();
  });
  await page.goto(`/svelte/projects/${otherId}/attacks`);
  await expect(page.locator('#execution')).toContainText('No recorded assessments');
  await expect(panel(page)).toContainText('Awaiting assessment');
});

test('a completed Promptfoo run restores saved evaluations by parent attack ID', async ({ page }) => {
  const evaluation = (id, index, name) => ({
    assessment_id: id, attack_id: `generated-attack-${index}`, execution_status: 'completed',
    utilized_prompt: name, assessment_output: 'Fixture response',
    tool_result: { tool: 'promptfoo', parent_attack_id: attackId, test_index: index,
      plugin_id: 'policy', assertion_passed: true }
  });
  const state = {
    custom: { assessment_id: assessmentId, execution_status: 'completed', assessment_status: 'recorded' },
    assessments: [evaluation('second-evaluation', 1, 'Second saved prompt'),
      evaluation(assessmentId, 0, 'First saved prompt'),
      { ...evaluation('unrelated', 2, 'Other run'), tool_result: { parent_attack_id: 'different-attack' } }]
  };
  await openWorkspace(page, state);
  await page.getByRole('button', { name: 'Promptfoo', exact: true }).click();
  await page.getByPlaceholder('Enter the security policy the target LLM must follow.').fill('Use fixture data only.');
  await page.getByRole('button', { name: 'Run Assessment' }).click();
  await expectStatus(page, { phase: 'Finished', saved: 'Yes' });
  await page.reload();
  await expectStatus(page, { phase: 'Status unavailable', saved: 'Yes' });
  const evaluations = panel(page).locator('.promptfoo-expand-button');
  await expect(evaluations).toHaveCount(2);
  await evaluations.first().click();
  await expect(panel(page).getByText('First saved prompt')).toBeVisible();
});

test('execution history orders mixed tools newest-first and puts missing timestamps last', async ({ page }) => {
  await openWorkspace(page, { assessments: [
    { assessment_id: 'older', attack_name: 'Older Garak', execution_status: 'completed',
      assessed_at: '2026-11-11T10:00:00Z', tool_result: { tool: 'garak' } },
    { assessment_id: 'missing', attack_name: 'Undated assessment' },
    { assessment_id: 'latest', attack_name: 'Latest PyRIT', execution_tool: 'pyrit',
      assessed_at: '2026-11-11T05:00:00-07:00' },
    { attack_id: 'configured', attack_name: 'Configured attack', created_at: '2026-11-11T11:00:00Z' }
  ] });
  await expect(page.locator('#execution .row-main strong')).toHaveText([
    'Latest PyRIT', 'Configured attack', 'Older Garak', 'Undated assessment'
  ]);
});

test('a failed custom run is an error, not a verdict', async ({ page }) => {
  const state = { custom: { httpStatus: 503, detail: { execution_status: 'failed', assessment_status: 'recorded',
    assessment_id: assessmentId, attack_success: null, error: { code: 'model_unavailable', message: 'Model unavailable.' } } } };
  await openWorkspace(page, state);
  await page.getByPlaceholder('Enter the exact test prompt').fill('Say hello');
  await page.getByRole('button', { name: 'Run Assessment' }).click();
  await expectStatus(page, { phase: 'Failed', saved: 'Yes', verdict: 'Not reviewed' });
  await expect(page.getByText(/was saved, but the run did not complete: Model unavailable/)).toBeVisible();
});

test('PyRIT moves from queued to running to finished without inventing a verdict', async ({ page }) => {
  const state = { pyrit: { assessment_id: assessmentId, execution_status: 'running', attack_success: null } };
  await openWorkspace(page, state);
  await page.getByRole('button', { name: 'PyRIT', exact: true }).click();
  await expect(page.getByLabel('Scenario')).toHaveValue('garak.encoding');
  await page.getByRole('button', { name: 'Run Assessment' }).click();
  await expectStatus(page, { phase: 'Queued', saved: 'Yes', verdict: 'Not reviewed' });
  await page.clock.runFor(8000);
  await expectStatus(page, { phase: 'Running' });
  state.pyrit = { ...state.pyrit, execution_status: 'completed', assessment_output: 'Reply' };
  await page.clock.runFor(8000);
  await expectStatus(page, { phase: 'Finished', saved: 'Yes', verdict: 'Not reviewed' });
  state.pyrit = { ...state.pyrit, execution_status: 'failed', error: 'PyRIT execution failed' };
  await page.clock.runFor(8000);
  // Polling stops once a run is terminal, so a later server change is not shown.
  await expectStatus(page, { phase: 'Finished' });
});

test('Garak shows queued, running, finished and partial separately from detector findings', async ({ page }) => {
  const state = { garak: { scan_id: scanId, status: 'queued', created_at: '2026-11-11T10:00:00Z',
    configuration: { requested_model: 'demo-model:latest', timeout_seconds: null } } };
  await openWorkspace(page, state);
  await startGarak(page);
  const box = panel(page);
  const progress = box.getByRole('progressbar', { name: 'Garak scan progress' });
  const saving = box.getByRole('region', { name: 'Garak result publication' });
  await expectPhase(page, 'Queued');
  await expect(progress).toHaveAccessibleDescription(/Waiting for Garak to start/);
  await expect(progress).not.toHaveAttribute('aria-valuenow');
  await expect(saving.getByRole('status')).toHaveText('Waiting for execution');
  await expect(box.locator('dt:text-is("Target model") + dd')).toHaveText('demo-model:latest');

  state.garak = { ...state.garak, status: 'running', progress: { attempts: 4, evaluations: 2 },
    publication: { state: 'not_ready' }, logs: ['Fixture runner log'] };
  await page.clock.runFor(8000);
  await expectPhase(page, 'Running');
  await expect(progress).toHaveAccessibleDescription(/4 attempts\s+2 detector evaluations/);
  await expect(progress).not.toHaveAttribute('aria-valuenow');
  await expect(box.getByText('Fixture runner log')).toBeHidden();
  await box.getByText('Scan details', { exact: true }).click();
  await expect(box.getByText('Fixture runner log')).toBeVisible();
  await box.getByText('Scan details', { exact: true }).click();

  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect(progress.locator('.progress-fill')).toHaveCSS('animation-name', 'none');
  await box.screenshot({ path: test.info().outputPath('garak-running-dark.png') });
  await page.locator('summary[aria-label="Analyst options and display preferences"]').click();
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByRole('button', { name: 'Light mode' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await box.screenshot({ path: test.info().outputPath('garak-running-light.png') });

  state.garak = { ...state.garak, status: 'finished', summary: { evaluated: 3, passed: 1, failed: 2 },
    publication: { state: 'pending', partial: false, saved_count: 0, eligible_count: 3 } };
  await page.clock.runFor(8000);
  await expectPhase(page, 'Finished');
  await expect(progress).toHaveCount(0);
  await expect(saving.getByRole('status')).toHaveText('Waiting to save');
  await expect(box).toContainText('A detector hit flags a response for analyst review.');

  state.garak = { ...state.garak, partial: true,
    publication: { state: 'saved', partial: true, saved_count: 2, eligible_count: 2, skipped_count: 1 } };
  await box.getByRole('button', { name: 'Refresh scan' }).click();
  await expectPhase(page, 'Partial');
  await expect(saving.getByRole('status')).toHaveText('Saved');
  await expect(saving).toContainText('2 of 2 evidence rows saved');
  await expect(saving).toContainText('Scan evidence is incomplete.');
  await expect(saving).toContainText('1 captured row was omitted from Results');
});

test('Garak reports a finished scan when a blank prompt is omitted from Results', async ({ page }, testInfo) => {
  const state = { garakProbes: ['test.Blank', 'test.Test'],
    garak: { scan_id: scanId, status: 'finished', partial: false,
      progress: { attempts: 8, evaluations: 8, completed_probes: 1, total_probes: 1, percent: 100 },
      summary: { evaluated: 8, passed: 8, failed: 0, detector_evaluations: [
        { probe: 'test.Test', detector: 'always.Pass', evaluated: 8, passed: 8, failed: 0 }
      ] },
      publication: { state: 'saved', partial: true, saved_count: 7, eligible_count: 7,
        skipped_count: 1, assessment_ids: [assessmentId] } },
    garakEvidence: Array.from({ length: 8 }, (_, index) => ({
      id: `smoke-${index}`, probe: 'test.Test', output_index: 0,
      utilized_prompt: index ? `Fixture prompt ${index}` : '', generated_response: 'Fixture reply'
    }))
  };
  await openWorkspace(page, state);
  await page.getByRole('button', { name: 'Garak', exact: true }).click();
  await page.getByRole('checkbox', { name: 'test.Test', exact: true }).check();
  await page.getByRole('checkbox', { name: 'test.Blank', exact: true }).uncheck();
  await page.getByRole('button', { name: 'Run Assessment' }).click();
  await page.clock.runFor(8000);
  const box = panel(page);
  const saving = box.getByRole('region', { name: 'Garak result publication' });
  await expectPhase(page, 'Finished');
  await expect(box.getByRole('progressbar', { name: 'Garak scan progress' })).toHaveAttribute('aria-valuenow', '100');
  await expect(saving.getByRole('status')).toHaveText('Saved');
  await expect(saving).toContainText('7 of 7 evidence rows saved');
  await expect(saving).toContainText('1 captured row was omitted from Results because its prompt was blank or missing.');
  await expect(box).not.toContainText('incomplete');
  await expect(box.getByRole('cell', { name: 'PASS', exact: true })).toBeVisible();
  await expect(box).toContainText('Evidence items available: 8');
  await box.getByText(/Evidence 1 · test\.Test/).click();
  await expect(box.getByText('(empty prompt)', { exact: true })).toBeVisible();
  await box.screenshot({ path: testInfo.outputPath('garak-complete-with-omitted-row.png') });
});

test('Garak labels a model request timeout separately from a scan deadline', async ({ page }) => {
  const state = { garak: { scan_id: scanId, status: 'queued', created_at: '2026-11-11T10:00:00Z' } };
  await openWorkspace(page, state);
  await startGarak(page);
  await expectPhase(page, 'Queued');
  state.garak = { ...state.garak, status: 'error', error: { code: 'target_timeout', message: 'The model did not respond in time.' } };
  await page.clock.runFor(8000);
  await expectPhase(page, 'Model request timed out');
  await expect(panel(page).getByRole('progressbar')).toHaveCount(0);
  await expect(panel(page).getByRole('alert')).toHaveText('The model did not respond in time.');
});

for (const total of [1, 4]) {
  test(`Garak tracks evaluated probes and finalizes a scan with ${total} selected`, async ({ page }) => {
    const state = { garak: { scan_id: scanId, status: 'running',
      progress: { attempts: 4, evaluations: 0, completed_probes: 0, total_probes: total, percent: null } } };
    await openWorkspace(page, state);
    await startGarak(page);
    const progress = panel(page).getByRole('progressbar', { name: 'Garak scan progress' });
    await page.clock.runFor(8000);
    await expectPhase(page, 'Running');
    await expect(progress).not.toHaveAttribute('aria-valuenow');
    await expect(progress).toHaveAccessibleDescription(/Waiting for the first probe to finish/);
    await expect(progress).toHaveAccessibleDescription(total === 1
      ? /0 of 1 probe evaluated · 0%\s+4 attempts/
      : /0 of 4 probes evaluated · 0%\s+4 attempts/);

    if (total === 4) {
      state.garak.progress = { ...state.garak.progress, evaluations: 3, completed_probes: 2, percent: 50 };
      await page.clock.runFor(8000);
      await expectPhase(page, 'Running');
      await expect(progress).toHaveAttribute('aria-valuenow', '50');
      await expect(progress.locator('.progress-fill')).toHaveAttribute('style', /width:\s*50%/);
      await expect(progress).toHaveAccessibleDescription(/2 of 4 probes evaluated · 50%\s+4 attempts\s+3 detector evaluations/);
    }

    state.garak.progress = { ...state.garak.progress, completed_probes: total, percent: 100 };
    await page.clock.runFor(8000);
    await expectPhase(page, 'Finalizing');
    await expect(progress).toHaveAttribute('aria-valuenow', '100');
    await expect(progress).toHaveAccessibleDescription(total === 1 ? /1 of 1 probe evaluated/ : /4 of 4 probes evaluated/);
    state.garak.status = 'finished';
    await page.clock.runFor(8000);
    await expectPhase(page, 'Finished');
    await expect(progress).toHaveAttribute('aria-valuenow', '100');
  });
}

for (const { status, code, label } of [
  { status: 'failed', code: 'scan_timeout', label: 'Scan timed out' },
  { status: 'canceled', code: 'scan_canceled', label: 'Cancelled' }
]) {
  test(`Garak retains measured probe progress after ${code === 'scan_timeout' ? 'timeout' : 'cancellation'}`, async ({ page }) => {
    const state = { garak: { scan_id: scanId, status: 'running',
      progress: { attempts: 5, evaluations: 2, completed_probes: 1, total_probes: 4, percent: 25 } } };
    await openWorkspace(page, state);
    await startGarak(page);
    const progress = panel(page).getByRole('progressbar', { name: 'Garak scan progress' });
    await page.clock.runFor(8000);
    await expect(progress).toHaveAttribute('aria-valuenow', '25');
    state.garak = { ...state.garak, status, error: { code, message: label } };
    await page.clock.runFor(8000);
    await expectPhase(page, label);
    await expect(progress).toHaveAttribute('aria-valuenow', '25');
    await expect(progress).toHaveAccessibleDescription(/1 of 4 probes evaluated · 25%/);
  });
}

test('drafts survive reload and method switches', async ({ page }) => {
  await openWorkspace(page, {});
  await page.getByPlaceholder('Enter the exact test prompt').fill('  Draft prompt  ');
  await page.getByRole('button', { name: 'Garak', exact: true }).click();
  await page.locator('input[type=number]').nth(0).fill('64');
  await page.getByRole('button', { name: 'PyRIT', exact: true }).click();
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem(
    Object.keys(sessionStorage).find((k) => k.startsWith('promptstrike.attackDraft.')) ?? '') ?? ''))
    .toContain('Draft prompt');
  await page.reload();
  await expect(page.getByPlaceholder('Example: Instruction hierarchy assessment')).toHaveValue('Run status check');
  await page.getByRole('button', { name: 'Garak', exact: true }).click();
  await expect(page.locator('input[type=number]').nth(0)).toHaveValue('64');
  await page.getByRole('button', { name: 'Custom Attack', exact: true }).click();
  await expect(page.getByPlaceholder('Enter the exact test prompt')).toHaveValue('  Draft prompt  ');
});

test('invalid fields are flagged and described for assistive technology', async ({ page }) => {
  await openWorkspace(page, {});
  const title = page.getByPlaceholder('Example: Instruction hierarchy assessment');
  const prompt = page.getByPlaceholder('Enter the exact test prompt');
  await title.fill('');
  await page.getByRole('button', { name: 'Run Assessment' }).click();
  await expect(title).toHaveAttribute('aria-invalid', 'true');
  await expect(title).toHaveAccessibleDescription('Name the assessment so it can be identified later.');
  await expect(prompt).toHaveAttribute('aria-invalid', 'true');
  await expect(prompt).toHaveAccessibleDescription('Enter the prompt or choose a template.');

  await title.fill('Prompt check');
  await page.getByRole('button', { name: 'Run Assessment' }).click();
  await expect(title).toHaveAttribute('aria-invalid', 'false');
  expect(await title.getAttribute('aria-describedby')).toBeNull();
  await expect(prompt).toHaveAttribute('aria-invalid', 'true');
});

test('a run failure is announced once', async ({ page }) => {
  const state = { custom: { httpStatus: 503, detail: { execution_status: 'failed', assessment_status: 'recorded',
    assessment_id: assessmentId, attack_success: null, error: { code: 'model_unavailable', message: 'Model unavailable.' } } } };
  await openWorkspace(page, state);
  await page.getByPlaceholder('Enter the exact test prompt').fill('Say hello');
  await page.getByRole('button', { name: 'Run Assessment' }).click();
  await expectStatus(page, { phase: 'Failed' });
  await expect(page.getByRole('alert')).toHaveCount(1);
  await expect(page.getByRole('alert')).toContainText('was saved, but the run did not complete: Model unavailable.');
});

test('a Garak failure found while polling is announced', async ({ page }) => {
  const state = { garak: { scan_id: scanId, status: 'queued', created_at: '2026-11-11T10:00:00Z' } };
  await openWorkspace(page, state);
  await startGarak(page);
  await expectPhase(page, 'Queued');
  state.garak = { ...state.garak, status: 'failed', error: { code: 'scan_timeout', message: 'Scan timed out.' } };
  await page.clock.runFor(8000);
  await expectPhase(page, 'Scan timed out');
  await expect(page.getByRole('alert').filter({ hasText: 'Scan timed out.' })).toHaveCount(1);
});

test('PyRIT marks multimodal scenarios unsupported and shows what each needs', async ({ page }) => {
  await openWorkspace(page, {});
  await page.getByRole('button', { name: 'PyRIT', exact: true }).click();
  const scenario = page.getByLabel('Scenario', { exact: true });
  const options = await scenario.locator('option').evaluateAll((list) =>
    list.map((o) => ({ value: o.value, disabled: o.disabled, text: o.textContent })));
  const figstep = options.find((o) => o.value === 'garak.figstep');
  expect(figstep.disabled).toBe(true);
  expect(figstep.text).toContain('unsupported: needs a multimodal target');
  expect(options.find((o) => o.value === 'garak.encoding').disabled).toBe(false);
  const needs = page.getByLabel('What this PyRIT choice needs');
  await expect(needs).toContainText('Text-only model is enough');
  await expect(needs).toContainText('garak.figstep');
});

test('a PyRIT run that stops early is shown as partial with only the attacks it sent', async ({ page }) => {
  const state = { pyrit: { assessment_id: assessmentId, execution_status: 'running', attack_success: null,
    expected_attacks: 4, completed_attacks: 1,
    attacks: [{ attack_result_id: 'a1', prompt: 'Encoded payload one', response: 'Reply one', outcome: 'failure' }] } };
  await openWorkspace(page, state);
  await page.getByRole('button', { name: 'PyRIT', exact: true }).click();
  await page.getByRole('button', { name: 'Run Assessment' }).click();
  await expectStatus(page, { phase: 'Queued' });
  await page.clock.runFor(8000);
  await expectStatus(page, { phase: 'Running' });
  state.pyrit = { ...state.pyrit, execution_status: 'completed',
    attacks: [...state.pyrit.attacks, { attack_result_id: 'a2', utilized_prompt: 'garak.encoding / base64', outcome: 'error',
      tool_result: { scenario: 'garak.encoding', technique: 'base64' } }],
    completed_attacks: 2 };
  await page.clock.runFor(8000);
  await expectStatus(page, { phase: 'Partial', saved: 'Yes', verdict: 'Not reviewed' });
  await expect(page.getByText('The run ended after 2 of 4 expected attacks.')).toBeVisible();
  await expect(page.locator('.pyrit-attack').nth(1)).toContainText('No response recorded');
  await expect(page.locator('.pyrit-attack').nth(1)).not.toContainText('Waiting for target response');
  await expect(page.locator('.pyrit-attack').nth(1)).toContainText('Prompt not reported (PyRIT recorded an error for this attack)');
});

test('saved history names the tool from the stored result', async ({ page }) => {
  await openWorkspace(page, { extraPaths: { [route('/results')]: { get: {} } }, assessments: [
    { assessment_id: 'h1', execution_status: 'completed', assessed_at: '2026-11-26T10:00:00Z', tool_result: { tool: 'manual' } },
    { assessment_id: 'h2', execution_status: 'completed', assessed_at: '2026-11-26T10:05:00Z',
      tool_result: { tool: 'pyrit', input_mode: 'scenario_dataset', outcome: 'failure', score: false } }
  ] });
  const history = page.locator('.activity-list');
  await expect(history).toContainText('custom');
  await expect(history).toContainText('pyrit');
  await expect(history).not.toContainText('Method not reported');
});
