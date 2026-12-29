import { test as base, expect } from '@playwright/test';

export const sampleProject = {
  project_id: '9007199254740993',
  project_name: 'Browser sample project',
  assessment_name: 'Browser assessment',
  assessment_type: 'CVI',
  analyst_initials: 'QA',
  description: 'Controlled frontend fixture',
  start_date: '2026-10-01T09:00:00Z',
  end_date: '2026-10-02T09:00:00Z',
  created_at: '2026-10-01T09:00:00Z',
  target_environment: 'Testing',
  risk_level: 'Medium',
  attack_mode: 'Moderate',
  report_format: 'PDF and HTML',
  llms: []
};

// Mirrors the shape of GET /api/projects/{project_id}/pyrit/options. The
// workspace reads it whenever the server lists the PyRIT run routes.
export const pyritOptions = { llms: [], scenarios: [
  { value: 'garak.encoding', techniques: ['base64', 'rot13'], requires_multimodal_target: false },
  { value: 'garak.doctor', techniques: ['policy_puppetry'], requires_multimodal_target: false, max_dataset_size: 5 },
  { value: 'garak.package_hallucination', techniques: ['python'], requires_multimodal_target: false },
  { value: 'garak.system_prompt_extraction', techniques: ['fixture'], requires_multimodal_target: false },
  { value: 'garak.figstep', techniques: ['figstep'], requires_multimodal_target: true, unsupported_reason: 'requires a multimodal target' },
  { value: 'garak.audio_achilles_heel', techniques: ['default'], requires_multimodal_target: true, unsupported_reason: 'requires an audio-capable target' },
  { value: 'airt.jailbreak', techniques: ['prompt_sending', 'jailbreak_system_prompt'], requires_multimodal_target: false, unsupported_techniques: { jailbreak_system_prompt: 'requires editable system-prompt history' } },
  { value: 'airt.leakage', techniques: ['first_letter', 'image'], requires_multimodal_target: false, unsupported_techniques: { image: 'requires an image-capable target' } },
  { value: 'foundry.red_team_agent', techniques: ['base64', 'crescendo', 'tap'], requires_multimodal_target: false },
  { value: 'adaptive.text', techniques: ['many_shot', 'crescendo_simulated', 'tap'], requires_multimodal_target: false, technique_selection: 'adaptive_pool', unsupported_techniques: { tap: 'requires a float-scale scorer; this worker uses a true/false scorer' } }
  ,{ value: 'benchmark.adversarial', techniques: ['role_play_video_game', 'crescendo_simulated', 'tap'], requires_multimodal_target: false, unsupported_techniques: { tap: 'requires a float-scale scorer; this worker uses a true/false scorer' } }
] };

const body = {
  requestBody: { content: { 'application/json': {
    schema: { properties: { description: { type: 'string' } } }
  } } }
};
const spec = { paths: {
  '/api/projects': { get: {}, post: body },
  '/api/projects/{project_id}': { get: {}, put: body, delete: {} }
} };

export const test = base.extend({
  page: async ({ page }, use) => {
    const projects = [structuredClone(sampleProject)];
    const unexpected = [];
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route(url => url.pathname === '/openapi.json', route => route.fulfill({ json: spec }));
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (path === '/api/health') {
        return route.fulfill({ json: { status: 'ok', database: 'connected' } });
      }
      if (path === '/api/projects' && request.method() === 'GET') {
        return route.fulfill({ json: projects });
      }
      if (path === '/api/projects' && request.method() === 'POST') {
        const project = { ...sampleProject, ...request.postDataJSON(), project_id: '9007199254740995' };
        projects.push(project);
        return route.fulfill({ status: 201, json: project });
      }
      if (request.method() === 'GET' && /^\/api\/projects\/[^/]+\/pyrit\/options$/.test(path)) {
        return route.fulfill({ json: pyritOptions });
      }
      const project = projects.find(item => path === `/api/projects/${item.project_id}`);
      if (project && request.method() === 'GET') return route.fulfill({ json: project });
      unexpected.push(`${request.method()} ${path}`);
      return route.fulfill({ status: 501, json: { detail: 'No browser fixture for this request' } });
    });
    await use(page);
    expect(unexpected, 'Unexpected API calls must not reach a real backend').toEqual([]);
    expect(errors, 'Uncaught browser errors').toEqual([]);
  }
});

export { expect };
