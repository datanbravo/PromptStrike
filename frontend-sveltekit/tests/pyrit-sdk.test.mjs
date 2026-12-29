import test from 'node:test';
import assert from 'node:assert/strict';
import { startToolRun, getToolRun, toolAvailability } from '../src/lib/api/toolRuns.js';

const caps = { paths: {
  '/api/projects/{project_id}/attacks/{attack_id}/pyrit-web/run': { post: {} },
  '/api/projects/{project_id}/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}': { get: {} },
  '/api/projects/{project_id}/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}/cancel': { post: {} }
} };

test('PyRIT submits a saved attack and polls the same assessment without operator headers', async () => {
  const original = globalThis.fetch;
  const calls = [];
  try {
    globalThis.fetch = async (url, options) => {
      calls.push({ url, options });
      return new Response(JSON.stringify(calls.length === 1
        ? { assessment_id: 'assessment-one', execution_status: 'pending' }
        : { assessment_id: 'assessment-one', execution_status: 'completed', assessment_output: ' reply ' }),
        { status: calls.length === 1 ? 202 : 200, headers: { 'Content-Type': 'application/json' } });
    };
    const run = await startToolRun(7, 'pyrit', { attack_id: 'attack-one', operatorToken: 'test-token' }, caps);
    const completed = await getToolRun(7, 'pyrit', run.assessment_id, caps, 'attack-one', 'test-token');
    assert.equal(completed.assessment_output, ' reply ');
    assert.equal(calls[0].url, '/api/projects/7/attacks/attack-one/pyrit-web/run');
    assert.equal(calls[0].options.method, 'POST');
    assert.equal(calls[1].url, '/api/projects/7/attacks/attack-one/pyrit-web/assessments/assessment-one');
    for (const call of calls) assert.ok(!JSON.stringify(call.options.headers ?? {}).includes('Operator-Token'));
  } finally { globalThis.fetch = original; }
});

test('PyRIT requires the SDK operations and a saved attack before sending a request', async () => {
  assert.equal(toolAvailability({ paths: {} }, 'pyrit'), false);
  assert.equal(toolAvailability(caps, 'pyrit'), true);
  await assert.rejects(() => startToolRun(7, 'pyrit', {}, caps), /existing PyRIT attack ID/);
  await assert.rejects(() => getToolRun(7, 'pyrit', 'assessment-one', caps), /attack ID/);
});