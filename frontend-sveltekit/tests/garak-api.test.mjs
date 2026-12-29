import test from 'node:test';
import assert from 'node:assert/strict';
import { cancelGarakScan, getGarakScan, listGarakScans } from '../src/lib/api/garak.js';
import { startToolRun } from '../src/lib/api/toolRuns.js';

const caps = { paths: {
  '/api/projects/{project_id}/attacks': { post: {} },
  '/api/projects/{project_id}/garak/scans': { post: {} },
  '/api/projects/{project_id}/garak/scans/{scan_id}': { get: {} }
} };

test('scan status, history and cancellation stay scoped to the selected project', async () => {
  const original = globalThis.fetch;
  const calls = [];
  try {
    globalThis.fetch = async (path, options) => {
      calls.push([path, options.method]);
      return new Response(JSON.stringify({ status: 'running', items: [] }), { status: 200 });
    };
    await getGarakScan('9007199254740993', 'scan-a');
    await listGarakScans('9007199254740993');
    await cancelGarakScan('9007199254740993', 'scan-a');
    assert.deepEqual(calls, [
      ['/api/projects/9007199254740993/garak/scans/scan-a', 'GET'],
      ['/api/projects/9007199254740993/garak/scans', 'GET'],
      ['/api/projects/9007199254740993/garak/scans/scan-a/cancel', 'POST']
    ]);
  } finally { globalThis.fetch = original; }
});

test('a rejected scan reports its saved Attack and does not submit twice', async () => {
  const original = globalThis.fetch;
  const calls = [];
  try {
    globalThis.fetch = async (path) => {
      calls.push(path);
      return path.endsWith('/attacks')
        ? new Response(JSON.stringify({ attack_id: 'saved-attack' }), { status: 201 })
        : new Response(JSON.stringify({ detail: { code: 'model_unavailable', message: 'Model missing' } }), { status: 409 });
    };
    await assert.rejects(() => startToolRun(12, 'garak', {
      attack_name: 'Demo', target_id: 'target-a', probes: ['test.Blank'],
      generations: 1, max_tokens: 16, temperature: 0.1, timeout_seconds: 120
    }, caps), /saved-attack.*Model missing/);
    assert.deepEqual(calls, ['/api/projects/12/attacks', '/api/projects/12/garak/scans']);
  } finally { globalThis.fetch = original; }
});
