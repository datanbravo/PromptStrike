import test from 'node:test';
import assert from 'node:assert/strict';
import { garakProfile, garakScanSettings, validateGarakOptions } from '../src/lib/attack/garakOptions.js';
import { getGarakResults } from '../src/lib/api/garak.js';

const profiles = {
  standard: { defaults: { generations: 5, max_tokens: 150, timeout_seconds: null },
    limits: { generations_max: null, max_tokens_max: null, timeout_seconds_max: null } },
  diagnostic: { defaults: { generations: 1, max_tokens: 16, timeout_seconds: 120 },
    limits: { generations_max: 1, max_tokens_max: 16, timeout_seconds_max: 120 } }
};
const catalog = { default_profile: 'standard', profiles };
const values = { generations: 1, maxTokens: '', temperature: '', timeoutSeconds: '' };

test('UI preserves one response while blank options inherit server defaults', () => {
  assert.deepEqual(garakScanSettings(values, catalog), { profile: 'standard', generations: 1,
    max_tokens: null, temperature: null, timeout_seconds: null });
  assert.deepEqual(validateGarakOptions(values, catalog), {});
  assert.equal(garakProfile(catalog).defaults.max_tokens, 150);
});

test('generations requires a representable positive whole number', () => {
  for (const generations of ['', null, undefined, 0, -1, 1.5, 'NaN', Infinity, 2 ** 53]) {
    assert.match(validateGarakOptions({ ...values, generations }, catalog).generations, /positive whole number/);
  }
  assert.equal(validateGarakOptions({ ...values, generations: '3' }, catalog).generations, undefined);
});

test('standard does not reuse obsolete UI ceilings and explicit zero temperature survives', () => {
  const selected = { generations: 6, maxTokens: 4096, temperature: 0, timeoutSeconds: 3600 };
  assert.deepEqual(validateGarakOptions(selected, catalog), {});
  assert.deepEqual(garakScanSettings(selected, catalog), { profile: 'standard', generations: 6,
    max_tokens: 4096, temperature: 0, timeout_seconds: 3600 });
});

test('validation uses the effective backend profile limits without a selector', () => {
  const diagnostic = { ...catalog, default_profile: 'diagnostic' };
  assert.deepEqual(validateGarakOptions(values, diagnostic), {});
  const errors = validateGarakOptions({ generations: 3, maxTokens: 17, timeoutSeconds: 121 }, diagnostic);
  assert.match(errors.generations, /not exceed 1/);
  assert.match(errors.tokens, /not exceed 16/);
  assert.match(errors.timeout, /not exceed 120/);
  assert.equal(garakScanSettings(values, diagnostic).profile, 'diagnostic');
});

test('invalid optional overrides cannot silently become null or zero', () => {
  for (const value of [0, -2, 0.5, NaN, Infinity]) {
    const errors = validateGarakOptions({ ...values, maxTokens: value, timeoutSeconds: value }, catalog);
    assert.ok(errors.tokens);
    assert.ok(errors.timeout);
  }
  for (const temperature of [-1, 'invalid', Infinity]) {
    assert.ok(validateGarakOptions({ ...values, temperature }, catalog).temperature);
  }
});

test('live evidence reads use project-scoped snapshot pagination and no writes', async () => {
  const original = globalThis.fetch;
  const calls = [];
  try {
    globalThis.fetch = async (path, options) => {
      calls.push({ path, options });
      return new Response(JSON.stringify({ evidence: [] }));
    };
    await getGarakResults('9007199254740993', 'scan-a', { offset: 10, revision: 'a'.repeat(64) });
    assert.equal(calls[0].path, `/api/projects/9007199254740993/garak/scans/scan-a/results?limit=10&offset=10&revision=${'a'.repeat(64)}`);
    assert.equal(calls[0].options.method, 'GET');
    assert.equal(calls[0].options.body, undefined);
  } finally { globalThis.fetch = original; }
});
