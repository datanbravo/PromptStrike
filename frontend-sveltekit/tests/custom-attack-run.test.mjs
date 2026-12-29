import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { runCustomAttack, canRunSavedAttacks, CUSTOM_RUN_TIMEOUT_MS } from '../src/lib/api/attacks.js';
import { clearCapabilitiesCache } from '../src/lib/api/capabilities.js';

const json = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
const spec = { paths: {
  '/api/projects/{project_id}/attacks': { get: {}, post: {} },
  '/api/projects/{project_id}/attacks/{attack_id}/run': { post: {} },
  '/api/manual-prompt': { post: {} },
} };
const target = { llm_id: '550e8400-e29b-41d4-a716-446655440000', model: 'smollm2:135m' };
const recorded = { execution_status: 'completed', assessment_status: 'recorded', assessment_id: 'as1',
  assessment_output: 'hi', attack_success: null, error: null };

async function withFetch(handler, run) {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, opts) => { calls.push({ url, opts }); return handler(url, opts); };
  clearCapabilitiesCache();
  try { return await run(calls); } finally { globalThis.fetch = original; clearCapabilitiesCache(); }
}

test('saves the attack with the exact prompt, then runs that saved attack', async () => {
  await withFetch((url) => url === '/openapi.json' ? json(spec)
      : url.endsWith('/attacks') ? json({ attack_id: 'a1' }, 201)
      : json(recorded),
    async (calls) => {
      const prompt = '  First line\n\nSecond line.  ';
      const out = await runCustomAttack(12, target, { attack_name: 'Exact', prompt, source: 'manual', max_tokens: 64 });
      assert.deepEqual(calls.map((c) => c.url), ['/openapi.json', '/api/projects/12/attacks', '/api/projects/12/attacks/a1/run']);
      assert.deepEqual(JSON.parse(calls[1].opts.body), { attack_name: 'Exact', prompt_input: prompt,
        configuration: { method: 'custom', target_llm_id: target.llm_id, max_tokens: 64, prompt_template: null, saved_template_id: null, use_project_template: false } });
      assert.equal(calls[2].opts.method, 'POST');
      assert.equal(calls[2].opts.body, undefined);
      assert.deepEqual(out, { attack: { attack_id: 'a1' }, result: recorded });
    });
});

test('never falls back to the model-name-only manual prompt route', async () => {
  await withFetch((url) => url === '/openapi.json' ? json({ paths: { ...spec.paths, '/api/projects/{project_id}/attacks/{attack_id}/run': undefined } })
      : json({}),
    async (calls) => {
      await assert.rejects(() => runCustomAttack(12, target, { attack_name: 'X', prompt: 'p' }), /unavailable on this server/);
      assert.deepEqual(calls.map((c) => c.url), ['/openapi.json']);
    });
});

test('a shared template is saved with its ID so the server resolves it', async () => {
  await withFetch((url) => url === '/openapi.json' ? json(spec)
      : url.endsWith('/attacks') ? json({ attack_id: 'a2' }, 201)
      : json(recorded),
    async (calls) => {
      await runCustomAttack(12, target, { attack_name: 'T', prompt: 'Say {{x}}', source: 'template', template_id: '7' });
      const configuration = JSON.parse(calls[1].opts.body).configuration;
      assert.equal(configuration.prompt_template, 'Say {{x}}');
      assert.equal(configuration.saved_template_id, '7');
      assert.equal(configuration.use_project_template, true);
    });
});

test('a failed save runs nothing', async () => {
  await withFetch((url) => url === '/openapi.json' ? json(spec) : json({ detail: 'Target LLM is not associated with this project' }, 400),
    async (calls) => {
      await assert.rejects(() => runCustomAttack(12, target, { attack_name: 'X', prompt: 'p' }), /not associated/);
      assert.equal(calls.some((c) => c.url.endsWith('/run')), false);
    });
});

test('a failed run reports the saved attack and keeps the server execution record', async () => {
  const failed = { execution_status: 'failed', assessment_status: 'recorded', assessment_id: 'as9', attack_success: null,
    error: { code: 'model_unavailable', message: 'The selected model is not available.' } };
  await withFetch((url) => url === '/openapi.json' ? json(spec)
      : url.endsWith('/attacks') ? json({ attack_id: 'a3' }, 201)
      : json({ detail: failed }, 409),
    async () => {
      await assert.rejects(() => runCustomAttack(12, target, { attack_name: 'X', prompt: 'p' }), (error) => {
        assert.match(error.message, /Attack a3 was saved, but the run did not complete: The selected model is not available/);
        assert.equal(error.status, 409);
        assert.deepEqual(error.details, { attack: { attack_id: 'a3' }, result: failed });
        return true;
      });
    });
});

test('a blank prompt or missing target sends nothing', async () => {
  await withFetch(() => json(spec), async (calls) => {
    await assert.rejects(() => runCustomAttack(12, target, { attack_name: 'X', prompt: '   ' }), /nonempty exact prompt/);
    await assert.rejects(() => runCustomAttack(12, null, { attack_name: 'X', prompt: 'p' }), /registered target/);
    assert.deepEqual(calls.map((c) => c.url), ['/openapi.json']);
  });
});

test('run availability needs both attack save and run routes', () => {
  assert.equal(canRunSavedAttacks(spec), true);
  assert.equal(canRunSavedAttacks({ paths: { '/api/manual-prompt': { post: {} } } }), false);
  assert.equal(canRunSavedAttacks(null), false);
});

test('UI timeout covers the backend connection check and generation time', () => {
  assert.ok(CUSTOM_RUN_TIMEOUT_MS >= 65000);
});

test('the workspace keeps tool status separate from the analyst verdict and makes no fallback claims', () => {
  const page = readFileSync(join(import.meta.dirname, '../src/routes/projects/[id]/attacks/+page.svelte'), 'utf8');
  assert.match(page, /runCustomAttack/);
  assert.match(page, /Saved to Results/);
  assert.match(page, /Analyst verdict/);
  assert.match(page, /analystVerdict\(runTool, run\)/);
  assert.doesNotMatch(page, /server's configured Ollama|runAttackViaServerOllama|executeTargetPrompt|llms\/\{llm_id\}\/prompt/);
});

test('the /attacks page only chooses a project and has no second attack form', () => {
  const page = readFileSync(join(import.meta.dirname, '../src/routes/attacks/+page.svelte'), 'utf8');
  assert.match(page, /searchParams\.get\("project"\)/);
  assert.match(page, /resolve\("\/projects\/\[id\]\/attacks"/);
  assert.doesNotMatch(page, /AttackForm|GarakPanel|manual-prompt|attack\.css/);
});
