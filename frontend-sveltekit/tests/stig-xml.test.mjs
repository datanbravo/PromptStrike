import { test } from 'node:test';
import assert from 'node:assert/strict';
import { importProjectXml } from '../src/lib/api/projectXml.js';

test('[V-222608][PS-222608] importer displays server validation errors and can retry with a valid file', async () => {
  const original = globalThis.fetch;
  let valid = false;
  try {
    globalThis.fetch = async () => valid
      ? Response.json({project_id: '123'}, {status: 201})
      : Response.json({detail: 'Unsupported XML instruction or entity'}, {status: 400});
    const file = new File(['test fixture'], 'project.xml');
    await assert.rejects(importProjectXml(file), /Unsupported XML instruction or entity/);
    valid = true;
    assert.equal((await importProjectXml(file)).project_id, '123');
  } finally { globalThis.fetch = original; }
});

test('[V-222608][PS-222608] oversized project files are rejected before upload', async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = () => assert.fail('unexpected upload');
    await assert.rejects(importProjectXml({size: 16 * 1024 * 1024 + 1}), /16 MiB limit/);
  } finally { globalThis.fetch = original; }
});
