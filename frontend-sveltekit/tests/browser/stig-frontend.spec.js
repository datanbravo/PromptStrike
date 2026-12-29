// Frontend checks for STIG V-222554 (credential masking), V-222601 (sensitive
// values in fields and browser state) and V-222602 (untrusted text rendering).
// Procedure IDs follow the Phase 3 review registry (PS-222554, PS-222601,
// PS-222602). All API traffic is served by fixtures, so a pass shows frontend
// behavior only, not deployed-server or compliance status.
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { test, expect, sampleProject } from './fixtures.js';

const projectId = sampleProject.project_id;
const llmId = '6f9619ff-8b86-4011-b42d-00c04fc964ff';
const attackId = '0b7c2f7e-3c4a-4c1e-9a5e-1d2f3a4b5c6d';
const assessmentId = '3d6f0a2e-8f7b-4a1c-9e2d-5b4c3a291817';

// Inert markup. If any of it is parsed as HTML, window.__stigXss is set or a
// [data-stig-canary] element appears.
const CANARY = '<img src=x onerror="window.__stigXss=1"><svg onload="window.__stigXss=1"></svg>' +
  '<script>window.__stigXss=1</script>"\'><b data-stig-canary>canary</b>';
const DANGEROUS_URL = 'javascript:window.__stigXss=1//';

const route = (path) => `/api/projects/{project_id}${path}`;
const spec = { paths: {
  '/api/projects': { get: {}, post: {} },
  '/api/projects/{project_id}': { get: {}, put: {}, delete: {} },
  [route('/llms')]: { get: {}, post: {} },
  [route('/llms/{llm_id}')]: { put: {}, delete: {} },
  [route('/llms/{llm_id}/test')]: { post: {} },
  [route('/templates')]: { get: {}, post: {} },
  [route('/templates/{template_id}')]: { get: {}, put: {}, delete: {} },
  [route('/attacks')]: { get: {}, post: {} },
  [route('/attacks/{attack_id}')]: { get: {} },
  [route('/attacks/{attack_id}/run')]: { post: {} },
  [route('/attacks/{attack_id}/pyrit-web/run')]: { post: {} },
  [route('/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}')]: { get: {} },
  [route('/assessments')]: { get: {} },
  [route('/assessments/{assessment_id}/verdict')]: { patch: {} },
  [route('/results')]: { get: {} },
  [route('/report')]: { get: {} },
  '/api/manual-prompt': { post: {} }
} };

const llm = {
  llm_id: llmId, name: `Model ${CANARY}`, provider: 'ollama', model: `smollm2 ${CANARY}`,
  connection_url: DANGEROUS_URL, connection_status: 'connected', last_checked_at: null
};
const project = {
  ...sampleProject, project_name: `Project ${CANARY}`, description: `Description ${CANARY}`,
  assessment_name: `Assessment ${CANARY}`, target_environment: `Env ${CANARY}`, llms: [llm]
};
const template = {
  template_id: '11111111-2222-4333-8444-555555555555', project_id: Number(projectId),
  prompt_content: { template_name: `Template ${CANARY}`, content: `Say ${CANARY}`, payload: [CANARY],
    template_note: `Note ${CANARY}`, template_category: `Category ${CANARY}` },
  created_at: '2026-11-01T10:00:00Z'
};
const assessment = {
  assessment_id: assessmentId, attack_id: attackId, llm_id: llmId, attack_name: `Attack ${CANARY}`,
  tool: 'custom', utilized_prompt: `Prompt ${CANARY}`, assessment_output: `Output ${CANARY}`,
  attack_success: null, severity: null, execution_status: 'completed', assessed_at: '2026-11-01T10:05:00Z',
  tool_result: { note: CANARY }
};
const metrics = {
  total_attacks_launched: 1, total_successful_attacks: 0, ratio_attack_pass_fail: 0, ratio_exploited_llms: 0,
  attack_success_rate: null, severity_counts_by_llm: {}, attack_counts_by_llm: { [llmId]: 1 }
};
const report = {
  report_id: 'PS-stig-fixture', revision: 'b'.repeat(64), generated_at: '2026-11-01T10:10:00Z',
  classification: 'Not assigned', project, executive_summary: `Summary ${CANARY}`,
  summary: { total: 1, successful: 0, unsuccessful: 0, unreviewed: 1, execution_counts: { completed: 1 } },
  metrics, assessments: [assessment]
};
const runResult = {
  project_id: projectId, attack_id: attackId, llm_id: llmId, model: llm.model, method: 'custom',
  execution_status: 'completed', assessment_status: 'recorded', assessment_id: assessmentId,
  utilized_prompt: `Prompt ${CANARY}`, assessment_output: `Output ${CANARY}`, attack_success: null,
  error: null, tool_result: {}, started_at: '2026-11-01T10:04:00Z', finished_at: '2026-11-01T10:05:00Z'
};

// Serves every route the covered views use. Unknown requests fall through to the
// shared fixture, which fails the test.
async function mockApi(page) {
  const sent = [];
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith('/api/')) {
      sent.push({ method: request.method(), url: request.url(), headers: request.headers(),
        body: request.postData() ?? '' });
    }
  });
  await page.route((url) => url.pathname === '/openapi.json', (r) => r.fulfill({ json: spec }));
  await page.route((url) => url.pathname.startsWith('/api/'), async (r) => {
    const request = r.request();
    const path = new URL(request.url()).pathname.replace(`/api/projects/${projectId}`, '/P');
    const method = request.method();
    const key = `${method} ${path}`;
    const replies = {
      'GET /api/projects': [project],
      'GET /P': project,
      'GET /P/llms': [llm],
      ['POST /P/llms/' + llmId + '/test']: { connected: true, status: 'connected', diagnosis: 'Connected.' },
      'GET /P/templates': [template],
      'GET /P/attacks': [{ attack_id: attackId, attack_name: `Attack ${CANARY}`, prompt_input: `Prompt ${CANARY}`,
        configuration: { method: 'custom', target_llm_id: llmId } }],
      'POST /P/attacks': { attack_id: attackId },
      ['POST /P/attacks/' + attackId + '/run']: runResult,
      ['POST /P/attacks/' + attackId + '/pyrit-web/run']: { assessment_id: assessmentId, execution_status: 'queued' },
      ['GET /P/attacks/' + attackId + '/pyrit-web/assessments/' + assessmentId]:
        { assessment_id: assessmentId, execution_status: 'completed', assessment_output: `Output ${CANARY}` },
      'POST /api/manual-prompt': { response: `Output ${CANARY}` },
      'GET /P/assessments': [assessment],
      'GET /P/results': { metrics, assessments: [assessment] },
      ['PATCH /P/assessments/' + assessmentId + '/verdict']: { ...assessment, attack_success: false },
      'GET /P/report': report
    };
    if (key in replies) {
      return r.fulfill({ status: method === 'POST' && path === '/P/attacks' ? 201 : 200, json: replies[key] });
    }
    return r.fallback();
  });
  return sent;
}

async function expectInert(page, label) {
  const state = await page.evaluate(() => ({
    executed: window.__stigXss,
    injected: document.querySelectorAll('[data-stig-canary], img[src="x"], svg[onload], a[href^="javascript:"]').length,
    inlineHandlers: [...document.querySelectorAll('*')].filter((el) =>
      [...el.attributes].some((attr) => attr.name.startsWith('on') && attr.value.includes('__stigXss'))).length
  }));
  expect(state, `${label}: canary must stay inert text`).toEqual({ executed: undefined, injected: 0, inlineHandlers: 0 });
}

async function browserState(page) {
  return page.evaluate(() => ({
    html: document.documentElement.outerHTML,
    hidden: [...document.querySelectorAll('input[type=hidden]')].map((el) => el.value).join('\n'),
    visibleText: [...document.querySelectorAll('input:not([type=password]), textarea, select')]
      .map((el) => el.value).join('\n'),
    local: JSON.stringify({ ...localStorage }),
    session: JSON.stringify({ ...sessionStorage }),
    cookie: document.cookie,
    url: location.href
  }));
}

// Reports only whether the dummy marker is present in each place.
async function expectNoMarker(page, marker, label) {
  const state = await browserState(page);
  const found = Object.fromEntries(Object.entries(state).map(([k, v]) => [k, v.includes(marker)]));
  expect(found, `${label}: dummy credential must not be in DOM markup, hidden fields, other inputs, storage or URL`)
    .toEqual({ html: false, hidden: false, visibleText: false, local: false, session: false, cookie: false, url: false });
}

function expectOnlySentAs(sent, marker, allowed, label) {
  const leaks = sent.filter((request) => {
    if (request.url.includes(marker)) return true;
    const inHeader = Object.values(request.headers).some((v) => String(v).includes(marker));
    const inBody = request.body.includes(marker);
    return (inHeader || inBody) && !allowed(request, { inHeader, inBody });
  }).map((r) => `${r.method} ${new URL(r.url).pathname}`);
  expect(leaks, `${label}: dummy credential sent outside its intended request`).toEqual([]);
}

const dummy = (name) => `DUMMY-STIG-${name}-${Math.random().toString(36).slice(2, 10)}`;

async function expectMasked(locator, label) {
  await expect(locator, label).toHaveAttribute('type', 'password');
  await expect(locator, label).toHaveAttribute('autocomplete', /^(off|new-password)$/);
}

test.describe('[V-222602][PS-222602] untrusted text renders as text', () => {
  const views = [
    ['Dashboard', '/svelte/'],
    ['Project info', `/svelte/projects/${projectId}`],
    ['Project LLMs', `/svelte/projects/${projectId}/llms`],
    ['Templates', `/svelte/projects/${projectId}/templates`],
    ['Assessment Workspace', `/svelte/projects/${projectId}/attacks`],
    ['Monitor', `/svelte/projects/${projectId}/monitor`],
    ['Results', `/svelte/projects/${projectId}/results`],
    ['Report', `/svelte/projects/${projectId}/report`],
    ['LLM connections', '/svelte/llm-connections']
  ];
  for (const [label, url] of views) {
    test(`${label} keeps stored project, model, template and result text inert`, async ({ page }) => {
      await mockApi(page);
      await page.goto(url);
      await page.waitForLoadState('networkidle');
      if (label === 'LLM connections') {
        await page.locator('#project').selectOption(projectId);
        await page.waitForLoadState('networkidle');
      }
      await expectInert(page, label);
      expect(await page.locator('body').innerText(), `${label}: canary text should be visible as text`)
        .toContain('data-stig-canary');
    });
  }

  test('tool output from a custom attack run stays inert', async ({ page }) => {
    await mockApi(page);
    await page.goto(`/svelte/projects/${projectId}/attacks`);
    await page.getByPlaceholder('Example: Instruction hierarchy assessment').fill('STIG canary run');
    await page.getByPlaceholder('Enter the exact test prompt').fill(CANARY);
    await page.getByRole('button', { name: 'Run Assessment' }).click();
    await expect(page.locator('.response-box')).toContainText('data-stig-canary');
    await expectInert(page, 'Workspace run output');
  });
});

test.describe('[V-222554][PS-222554] credential entry is masked', () => {
  test('every credential field in the UI is a masked, non-autocompleting input', async ({ page }) => {
    await mockApi(page);
    const inventory = [];

    await page.goto(`/svelte/projects/${projectId}/llms`);
    await expectMasked(page.getByLabel('Temporary API key (optional)').first(), 'Project LLM temporary key');
    inventory.push('Project LLMs: Temporary API key');

    await page.goto('/svelte/llm-connections');
    await page.locator('#project').selectOption(projectId);
    await page.getByLabel('Registered model').selectOption(llmId);
    await page.getByLabel('Authentication').selectOption('key');
    await expectMasked(page.getByLabel('Temporary API key'), 'Connectivity temporary key');
    inventory.push('LLM connections: Temporary API key');

    test.info().annotations.push({ type: 'covered-fields', description: inventory.join('; ') });
    expect(inventory).toHaveLength(2);
  });

  test('the masked-field inventory matches every password input in the source', () => {
    const root = join(import.meta.dirname, '../../src');
    const files = readdirSync(root, { recursive: true }).filter((f) => String(f).endsWith('.svelte'));
    const found = files.flatMap((f) => {
      const count = (readFileSync(join(root, String(f)), 'utf8').match(/type=["']password["']/g) ?? []).length;
      return count ? [`${String(f).split('\\').join('/')}:${count}`] : [];
    }).sort();
    // The Garak save-retry token (open Garak publication work) is checked from
    // source because it only appears after a failed save.
    const garakRetry = 'lib/attack/GarakPublication.svelte';
    const known = [
      'routes/llm-connections/+page.svelte:1',
      'routes/projects/[id]/llms/+page.svelte:1'
    ];
    if (found.includes(`${garakRetry}:1`)) {
      known.push(`${garakRetry}:1`);
      const input = readFileSync(join(root, garakRetry), 'utf8').match(/<input[^>]*type=["']password["'][^>]*>/)?.[0] ?? '';
      expect(input, 'Garak retry token').toMatch(/autocomplete=["'](off|new-password)["']/);
    }
    // A new credential field must be added to the masking test above.
    expect(found).toEqual(known.sort());
  });

  test('a masked field does not copy its value to the clipboard', async ({ page, context, browserName }) => {
    test.skip(browserName !== 'chromium', 'Clipboard permissions are Chromium-only here');
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    await mockApi(page);
    await page.goto('/svelte/llm-connections');
    await page.locator('#project').selectOption(projectId);
    await page.getByLabel('Registered model').selectOption(llmId);
    await page.getByLabel('Authentication').selectOption('key');
    const token = page.getByLabel('Temporary API key');
    const marker = dummy('copy');
    await token.fill(marker);
    await page.evaluate(() => navigator.clipboard.writeText('clipboard-sentinel'));
    await token.focus();
    await page.keyboard.press('ControlOrMeta+A');
    await page.keyboard.press('ControlOrMeta+C');
    await page.keyboard.press('ControlOrMeta+X');
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('clipboard-sentinel');
    await expect(token).toHaveValue(marker);
  });
});

test.describe('[V-222601][PS-222601] dummy credentials stay out of markup and browser state', () => {
  test('temporary API key is sent only in the connectivity check and cleared', async ({ page }) => {
    const sent = await mockApi(page);
    const marker = dummy('apikey');
    await page.goto('/svelte/llm-connections');
    await page.locator('#project').selectOption(projectId);
    await page.getByLabel('Registered model').selectOption(llmId);
    await page.getByLabel('Authentication').selectOption('key');
    await page.getByLabel('Temporary API key').fill(marker);
    const check = page.waitForRequest((r) => r.url().endsWith(`/llms/${llmId}/test`));
    await page.getByRole('button', { name: 'Test connection' }).click();
    expect(JSON.parse((await check).postData())).toEqual({ api_key: marker });
    await page.waitForLoadState('networkidle');
    await expect(page.getByLabel('Temporary API key')).toHaveValue('');
    await expectNoMarker(page, marker, 'After connectivity check');
    expectOnlySentAs(sent, marker, (r, w) => r.url.endsWith(`/llms/${llmId}/test`) && w.inBody && !w.inHeader,
      'Connectivity check');
  });

  test('the dashboard collects no API key and sends none', async ({ page }) => {
    const sent = await mockApi(page);
    await page.goto('/svelte/');
    await page.waitForLoadState('networkidle');
    await expect(page.locator('input[type=password]')).toHaveCount(0);
    await expect(page.getByLabel(/API Key/i)).toHaveCount(0);
    expect(sent.filter((r) => /api[_-]?key/i.test(r.body)).map((r) => `${r.method} ${new URL(r.url).pathname}`),
      'Dashboard: no request carries an API key field').toEqual([]);
  });
});
