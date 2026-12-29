import test from 'node:test';
import assert from 'node:assert/strict';
import { testConnection } from '../src/lib/api/integration.js';
import { clearCapabilitiesCache } from '../src/lib/api/capabilities.js';

test('connection checks send temporary keys only in the selected test request body', async () => {
  const original = globalThis.fetch;
  const calls = [];
  let rejected = false;
  const json = (data, status = 200) => new Response(JSON.stringify(data), { status });
  try {
    globalThis.fetch = async (url, options) => {
      calls.push({ url, options });
      if (url === '/openapi.json') return json({ paths: {
        '/api/projects/{project_id}/llms/{llm_id}/test': { post: {} }
      } });
      return rejected ? json({ detail: 'Authentication failed.' }, 401)
        : json({ status: 'connected', message: 'Connection verified.' });
    };
    clearCapabilitiesCache();
    await testConnection('9007199254740993', 'hosted-model', '  fixture-key  ');
    assert.equal(calls[1].url, '/api/projects/9007199254740993/llms/hosted-model/test');
    assert.equal(calls[1].options.method, 'POST');
    assert.deepEqual(JSON.parse(calls[1].options.body), { api_key: 'fixture-key' });
    assert.equal(calls[1].options.headers['Content-Type'], 'application/json');
    assert.ok(!JSON.stringify(calls[1].options.headers).includes('fixture-key'));

    await testConnection('9007199254740993', 'local-model');
    assert.equal(calls[2].url, '/api/projects/9007199254740993/llms/local-model/test');
    assert.equal(calls[2].options.body, undefined);
    await testConnection('9007199254740993', 'local-model', '   ');
    assert.equal(calls[3].options.body, undefined);

    rejected = true;
    await assert.rejects(() => testConnection(1, 'hosted-model', 'invalid-fixture-key'),
      error => error.status === 401 && !error.message.includes('invalid-fixture-key'));
    rejected = false;
    await testConnection(1, 'local-model');
    assert.equal(calls.at(-1).options.body, undefined);
    assert.ok(calls.every(call => !call.url.includes('fixture-key')));
  } finally {
    globalThis.fetch = original;
    clearCapabilitiesCache();
  }
});


test("Groq is selectable and connection diagnoses distinguish success and forbidden access", async () => {
  const { PROVIDERS, diagnoseConnection } = await import("../src/lib/policy.js");
  assert.ok(PROVIDERS.includes("Groq"));
  assert.match(diagnoseConnection({status: "connected", message: "Connection verified."}), /established/);
  assert.match(diagnoseConnection({status: "error", message: "Access denied (HTTP 403). Check provider permissions."}), /Access denied/);
  assert.match(diagnoseConnection({}, 403), /Access denied/);
});
