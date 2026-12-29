import test from 'node:test';
import assert from 'node:assert/strict';
import { garakNeedsPolling, readGarakRun, retryGarakPublication,
  publicationVersion } from '../src/lib/api/garak.js';

test('polling follows publication after finished, failed and canceled execution', () => {
  for (const status of ['finished', 'failed', 'canceled']) {
    for (const state of ['pending', 'publishing']) {
      assert.equal(garakNeedsPolling({ status, publication: { state } }), true);
    }
    for (const state of ['saved', 'failed', 'no_evidence']) {
      assert.equal(garakNeedsPolling({ status, publication: { state } }), false);
    }
  }
  assert.equal(garakNeedsPolling({ status: 'running' }), true);
});

test('a restarted API recovers terminal publication without relaunching a scan', async () => {
  const original = globalThis.fetch, calls = [];
  try {
    globalThis.fetch = async (path, options) => {
      calls.push([path, options.method]);
      return path.endsWith('/publication')
        ? new Response(JSON.stringify({ publication: { state: 'saved', saved_count: 2 } }))
        : new Response(JSON.stringify({ detail: 'Scan not found' }), { status: 404 });
    };
    const scan = await readGarakRun('9007199254740993', 'scan-a');
    assert.equal(scan.restored, true);
    assert.equal(scan.status, 'unavailable');
    assert.equal(scan.publication.saved_count, 2);
    assert.deepEqual(calls, [
      ['/api/projects/9007199254740993/garak/scans/scan-a', 'GET'],
      ['/api/projects/9007199254740993/garak/scans/scan-a/publication', 'GET']
    ]);
  } finally { globalThis.fetch = original; }
});

test('a failed lookup is not mistaken for restart or silently replaced by a new scan', async () => {
  const original = globalThis.fetch, calls = [];
  try {
    globalThis.fetch = async (path) => {
      calls.push(path);
      return new Response(JSON.stringify({ detail: 'Unavailable' }), { status: 503 });
    };
    await assert.rejects(readGarakRun(12, 'scan-a'), { status: 503 });
    assert.equal(calls.length, 1);
  } finally { globalThis.fetch = original; }
});

test('save retry uses only the operator header and preserves partial save failure details', async () => {
  const original = globalThis.fetch, calls = [];
  const publication = { state: 'failed', saved_count: 100, retryable: true,
    assessment_ids: ['saved-id'] };
  try {
    globalThis.fetch = async (path, options) => {
      calls.push({ path, options });
      return new Response(JSON.stringify({ detail: { code: 'storage_unavailable',
        message: 'Retry saving', publication } }), { status: 503 });
    };
    await assert.rejects(retryGarakPublication(12, 'scan-a', 'private-token'), (error) => {
      assert.deepEqual(error.details.detail.publication, publication);
      return true;
    });
    assert.equal(calls.length, 1);
    assert.equal(calls[0].path, '/api/projects/12/garak/scans/scan-a/publication/retry');
    assert.equal(calls[0].options.headers['X-PromptStrike-Operator-Token'], 'private-token');
    assert.equal(calls[0].options.method, 'POST');
    assert.equal(calls[0].options.body, undefined);
  } finally { globalThis.fetch = original; }
});

test('publication changes refresh results when saved IDs, counts or state change', () => {
  const scan = { scan_id: 'a', publication: { state: 'publishing', saved_count: 0, assessment_ids: [] } };
  const before = publicationVersion(scan);
  assert.equal(before, publicationVersion(structuredClone(scan)));
  for (const change of [{ saved_count: 1 }, { state: 'saved' }, { assessment_ids: ['id'] }]) {
    assert.notEqual(before, publicationVersion({ ...scan, publication: { ...scan.publication, ...change } }));
  }
});
