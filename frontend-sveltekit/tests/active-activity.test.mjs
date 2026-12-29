import test from 'node:test';
import assert from 'node:assert/strict';
import { readProjectActivity, cancelActivity } from '../src/lib/api/activeActivity.js';

const project = '9007199254740993';
const caps = { attackRead: true, paths: {
  '/api/projects/{project_id}/garak/scans': { get: {} },
  '/api/projects/{project_id}/garak/scans/{scan_id}/cancel': { post: {} }
} };
const saved = [{ attack_id: 'a', attack_name: 'Stored definition' }];
const scan = (id, status, extra = {}) => ({ project_id: project, attack_id: 'a', scan_id: id, status, ...extra });
function mock(t, items) {
  return t.mock.method(globalThis, 'fetch', async (path, options) => {
    if (path.endsWith('/attacks')) return Response.json(saved);
    if (path.endsWith('/garak/scans?limit=100')) return Response.json({ items });
    if (path.endsWith('/cancel') && options.method === 'POST') return Response.json({ cancel_requested: true });
    throw new Error(`Unexpected request: ${path}`);
  });
}
test('live scans use execution snapshots, not saved attack progress or terminal records', async t => {
  mock(t, [scan('q', 'queued'), scan('r', 'running', { progress: { percent: 25 } }), scan('f', 'finished'), scan('x', 'canceled')]);
  const result = await readProjectActivity(project, caps);
  assert.deepEqual(result.definitions, saved);
  assert.deepEqual(result.runs.map(x => [x.scan_id, x.status, x.progress_percent, x.attack_name]), [
    ['q', 'queued', null, 'Stored definition'], ['r', 'running', 25, 'Stored definition']
  ]);
});
test('does not call unregistered activity endpoints', async t => {
  const fetch = mock(t, []);
  const result = await readProjectActivity(project, { attackRead: true, paths: {} });
  assert.equal(fetch.mock.callCount(), 1);
  assert.deepEqual(result.runs, []);
});
test('rejects a scan belonging to a different project', async t => {
  mock(t, [scan('q', 'queued', { project_id: '123' })]);
  await assert.rejects(readProjectActivity(project, caps), /selected project/);
});
test('reports bounded history rather than claiming complete coverage', async t => {
  mock(t, Array.from({ length: 100 }, (_, i) => scan(String(i), 'finished')));
  assert.equal((await readProjectActivity(project, caps)).limited, true);
});
test('cancel is scoped to a known active scan and sends only one supported request', async t => {
  const fetch = mock(t, []);
  await assert.rejects(cancelActivity(project, scan('q', 'running', { project_id: '123' }), caps));
  await assert.rejects(cancelActivity(project, scan('q', 'finished'), caps));
  await assert.rejects(cancelActivity(project, scan('q', 'running', { cancel_requested: true }), caps));
  await assert.rejects(cancelActivity(project, scan('q', 'running'), { paths: {} }));
  assert.equal(fetch.mock.callCount(), 0);
  await cancelActivity(project, scan('q', 'running'), caps);
  assert.equal(fetch.mock.callCount(), 1);
  assert.equal(fetch.mock.calls[0].arguments[0], `/api/projects/${project}/garak/scans/q/cancel`);
  assert.equal(fetch.mock.calls[0].arguments[1].method, 'POST');
});
test('rejects malformed scan history rather than presenting a false empty list', async t => {
  t.mock.method(globalThis, 'fetch', async path => path.endsWith('/attacks') ? Response.json(saved) : Response.json({ error: 'unavailable' }));
  await assert.rejects(readProjectActivity(project, caps), /Invalid Garak activity response/);
});
test('deduplicates scan identities and never displays an invented percentage', async t => {
  mock(t, [scan('r', 'running', { progress: { percent: 0 } }), scan('r', 'running'), scan('q', 'queued', { progress: { percent: 999 } })]);
  const result = await readProjectActivity(project, caps);
  assert.deepEqual(result.runs.map(x => [x.scan_id, x.progress_percent]), [['r', 0], ['q', null]]);
});
