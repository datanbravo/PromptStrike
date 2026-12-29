import test from 'node:test';
import assert from 'node:assert/strict';
import { updateTemplate } from '../src/lib/api/integration.js';
import { clearCapabilitiesCache } from '../src/lib/api/capabilities.js';

test('template update uses the project and UUID with the complete PUT body', async () => {
  const original = globalThis.fetch;
  const sent = [];
  const body = { prompt_content: { template_name: null, content: ' exact {{entrypoint}} prompt ',
    payload: ['first\nsecond'], template_note: ' note ', template_category: 'Custom' } };
  try {
    clearCapabilitiesCache();
    globalThis.fetch = async (url, options) => {
      if (url === '/openapi.json') return Response.json({ paths: {
        '/api/projects/{project_id}/templates/{template_id}': { put: {} }
      } });
      sent.push({ url, method: options.method, body: JSON.parse(options.body) });
      return Response.json({ template_id: '11111111-2222-4333-8444-555555555555' });
    };
    await updateTemplate('9007199254740993', '11111111-2222-4333-8444-555555555555', body);
    assert.deepEqual(sent, [{ url: '/api/projects/9007199254740993/templates/11111111-2222-4333-8444-555555555555', method: 'PUT', body }]);
  } finally { globalThis.fetch = original; clearCapabilitiesCache(); }
});

test('template update refuses unavailable PUT and propagates server failures', async () => {
  const original = globalThis.fetch;
  let available = false;
  let updates = 0;
  try {
    globalThis.fetch = async (url) => {
      if (url === '/openapi.json') return Response.json({ paths: {
        '/api/projects/{project_id}/templates/{template_id}': available ? { put: {} } : { delete: {} }
      } });
      updates++;
      return Response.json({ detail: 'Template not found' }, { status: 404 });
    };
    clearCapabilitiesCache();
    await assert.rejects(updateTemplate('1', 'missing', {}), /unavailable/);
    assert.equal(updates, 0);
    available = true;
    clearCapabilitiesCache();
    await assert.rejects(updateTemplate('1', 'missing', {}), /Template not found/);
    assert.equal(updates, 1);
  } finally { globalThis.fetch = original; clearCapabilitiesCache(); }
});
