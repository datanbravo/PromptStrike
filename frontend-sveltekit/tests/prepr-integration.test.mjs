import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { capabilities, clearCapabilitiesCache } from '../src/lib/api/capabilities.js';
import { getProjectMetrics, ratioLabel, modelName, saveAnalystVerdict } from '../src/lib/api/results.js';

const source = (file) => readFileSync(join(import.meta.dirname, '../src', file), 'utf8');

test('description edit is enabled only if BOTH project create and update accept it', async () => {
  const original = globalThis.fetch;
  let writable = true;
  try {
    const requestBody = (schema) => ({ content: { 'application/json': { schema } } });
    globalThis.fetch = async () => new Response(JSON.stringify({
      paths: {
        '/api/projects': { post: { requestBody: requestBody({ $ref: '#/components/schemas/ProjectCreate' }) } },
        '/api/projects/{project_id}': { put: { requestBody: requestBody({ allOf: [{ $ref: '#/components/schemas/ProjectEdit' }] }) } }
      },
      components: { schemas: {
        ProjectCreate: { properties: { description: { type: 'string' } } },
        ProjectEdit: { properties: writable ? { description: { type: 'string' } } : { project_name: { type: 'string' } } }
      } }
    }), { status: 200, headers: {'Content-Type': 'application/json'} });
    clearCapabilitiesCache();
    assert.equal((await capabilities()).projectDescription, true);
    writable = false; clearCapabilitiesCache();
    assert.equal((await capabilities()).projectDescription, false);
  } finally { globalThis.fetch = original; clearCapabilitiesCache(); }
});

test('official project metrics retain null as unavailable and name known models', async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async (url) => {
      if (url === '/openapi.json') return new Response(JSON.stringify({ paths: { '/api/projects/{project_id}/results': {get:{}} } }), {status:200});
      assert.equal(url,'/api/projects/12/results');
      return new Response(JSON.stringify({ project_id: 12, metrics: {
        total_attacks_launched: 5, total_successful_attacks: 1,
        ratio_attack_pass_fail: .25, ratio_exploited_llms: 1,
        attack_success_rate: .5,
        severity_counts_by_llm: {}, attack_counts_by_llm: {}
      }, assessments: [] }), {status:200});
    };
    clearCapabilitiesCache();
    const data = await getProjectMetrics(12);
    assert.equal(data.metrics.total_attacks_launched,5);
    assert.equal(ratioLabel(data.metrics.ratio_attack_pass_fail), '25.0%');
    assert.equal(ratioLabel(data.metrics.ratio_exploited_llms), '100.0%');
    assert.equal(ratioLabel(null), '—');
    assert.equal(modelName({llms:[{llm_id:'model-uuid',name:'Analysis Model'}]}, 'model-uuid'), 'Analysis Model');
  } finally { globalThis.fetch = original; clearCapabilitiesCache(); }
});

test('analyst-facing notices do not expose team responsibilities or endpoint paths', () => {
  const notice = source('lib/components/IntegrationNotice.svelte');
  assert.doesNotMatch(notice, /\{team\}:|\{endpoint\}/);
  const form = source('lib/components/ProjectForm.svelte');
  assert.match(form, /disabled=\{allowDescription !== true\}/);
  assert.match(form, /Description is saved with the project/);
  assert.doesNotMatch(form, /Your running API|Team 14/);
  const results = source('routes/projects/[id]/results/+page.svelte');
  assert.match(results, /verdictSuccess\s*===\s*["']success["']\s*\?\s*true\s*:\s*verdictSuccess\s*===\s*["']failure["']\s*\?\s*false\s*:\s*null/);
  assert.match(results, /value="critical"/);
  assert.match(results, /value="undetermined"/);
  assert.match(results, /getProjectMetrics/);
});

test('verdict update sends one PATCH with the verdict body', async () => {
  const original=globalThis.fetch;
  const requests=[];
  try {
    globalThis.fetch=async (url, options={}) => {
      requests.push({url,options});
      if(url==='/openapi.json') return new Response(JSON.stringify({ paths:{
        '/api/projects/{project_id}/assessments/{assessment_id}/verdict': {patch:{}}
      }}),{status:200});
      return new Response(JSON.stringify({assessment_id:'11111111-1111-4111-8111-111111111111', attack_success:null, severity:'critical'}),{status:200});
    };
    clearCapabilitiesCache();
    await saveAnalystVerdict(12,'11111111-1111-4111-8111-111111111111',{attack_success:null,severity:'critical'});
    assert.equal(requests.length,2);
    assert.equal(requests[1].options.method,'PATCH');
    assert.equal(JSON.parse(requests[1].options.body).attack_success,null);
  } finally { globalThis.fetch=original; clearCapabilitiesCache(); }
});
