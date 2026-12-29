import { test } from 'node:test';
import assert from 'node:assert/strict';
import { importProjectXml } from '../src/lib/api/projectXml.js';

test('project import sends XML unchanged and preserves the new project’s bigint ID', async () => {
  const original = globalThis.fetch;
  const bytes = new File(['<promptstrike-project version="2.0" scope="project"/>'], 'project.xml');
  try {
    globalThis.fetch = async (path, options) => {
      assert.equal(path, '/api/projects/import-xml');
      assert.equal(options.method, 'POST');
      assert.equal(options.headers['Content-Type'], 'application/xml');
      assert.equal(options.body, bytes);
      return Response.json({project_id: '9007199254740993'}, {status: 201});
    };
    assert.equal((await importProjectXml(bytes)).project_id, '9007199254740993');
  } finally { globalThis.fetch = original; }
});
