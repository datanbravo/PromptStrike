import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { runCustomAttack } from '../src/lib/api/attacks.js';
import { projectPayload } from '../src/lib/api/projects.js';
import { toolAvailability, toolContract, startToolRun } from '../src/lib/api/toolRuns.js';
import { listAssessmentResults } from '../src/lib/api/results.js';
import { clearCapabilitiesCache } from '../src/lib/api/capabilities.js';

const source = file => readFileSync(join(import.meta.dirname, '../src', file), 'utf8');
const project = '{project_id}';

test('SRS top header contains verified status and analyst menu without a global Assessments button', () => {
  const s = source('routes/+layout.svelte');
  assert.match(s, /System Active/);
  assert.match(s, /systemConnected/);
  assert.match(s, /analyst-avatar/);
  assert.match(s, /Light mode/);
  assert.match(s, /Dark mode/);
  assert.doesNotMatch(s, /global-nav|>Assessments<|theme-btn/);
});
test('report has conventional sections and truthful browser PDF wording', () => {
  const r = source('routes/projects/[id]/report/+page.svelte');
  for (const x of ['Executive Summary', 'Attack Execution Summary', 'Vulnerabilities Detected', 'Target LLM Configuration', 'Attack Results Summary', 'Confidentiality notice', 'Export Report']) assert.ok(r.includes(x), x);
  assert.match(r, /Save as PDF/);
  assert.match(r, /font-family: Arial/);
  assert.doesNotMatch(r, /01 \/ Executive Summary|paper-metrics/);
});
test('LLM add and removal preserve metadata and prefer dedicated routes', () => {
  const page = source('routes/projects/[id]/llms/+page.svelte');
  assert.match(page, /canCreateLLMIndependently\(caps\)/);
  assert.match(page, /canRemoveLLMIndependently\(caps\)/);
  assert.match(page, /project\.description && !caps\?\.projectDescription/);
  const payload = projectPayload({project_name: 'Test', description:'Retain  notes\n and context', llms: []}, { llms: [{ name:'Model A' }] });
  assert.equal(payload.description, 'Retain  notes\n and context');
  assert.deepEqual(payload.llms, [{name: 'Model A'}]);
});
test('manual prompt is rejected if only legacy model-name execution is available', async () => {
  const calls=[];
  const original=globalThis.fetch;
  try {
    globalThis.fetch = async (url, opts) => { calls.push({url,opts}); return new Response(JSON.stringify({paths: { '/api/manual-prompt': {post:{}} }}), {status:200,headers:{'Content-Type':'application/json'}}); };
    clearCapabilitiesCache();
    await assert.rejects(() => runCustomAttack(12,{llm_id:'550e8400-e29b-41d4-a716-446655440000'},{prompt:'  Exact\nprompt  '}), /Assessment execution is unavailable/);
    assert.deepEqual(calls.map(x=>x.url),['/openapi.json']);
  } finally { globalThis.fetch=original;clearCapabilitiesCache(); }
});
test('target-bound request saves the target ID and retains exact whitespace', async () => {
  const original=globalThis.fetch;
  const calls=[];
  const targetId='550e8400-e29b-41d4-a716-446655440000';
  try {
    globalThis.fetch = async (url,opts) => {
      calls.push({url,opts});
      if (url === '/openapi.json') return new Response(JSON.stringify({paths: { [`/api/projects/${project}/attacks`]: {post:{}}, [`/api/projects/${project}/attacks/{attack_id}/run`]: {post:{}} }}),{status:200,headers:{'Content-Type':'application/json'}});
      if (url.endsWith('/attacks')) return new Response(JSON.stringify({attack_id:'a1'}),{status:201,headers:{'Content-Type':'application/json'}});
      return new Response(JSON.stringify({assessment_id:'s1',assessment_output:'done',execution_status:'completed'}),{status:200,headers:{'Content-Type':'application/json'}});
    };
    clearCapabilitiesCache();
    const prompt='  First line\n\nSecond line.  ';
    await runCustomAttack(12,{llm_id:targetId},{prompt,attack_name:'Exact'});
    assert.equal(calls.length,3);
    assert.equal(calls[2].url,'/api/projects/12/attacks/a1/run');
    const saved=JSON.parse(calls[1].opts.body);
    assert.equal(saved.prompt_input,prompt);
    assert.equal(saved.configuration.target_llm_id,targetId);
  } finally { globalThis.fetch=original;clearCapabilitiesCache(); }
});
test('Garak client accepts a queued scan without waiting for the inference deadline', async () => {
  const orig=globalThis.fetch;
  const calls=[];
  const caps={paths:{ [`/api/projects/${project}/attacks`]:{post:{}}, [`/api/projects/${project}/garak/scans`]:{post:{}}, [`/api/projects/${project}/garak/scans/{scan_id}`]:{get:{}} }};
  try {
    globalThis.fetch=async (url,opts)=>{
      calls.push({url,opts});
      return url.endsWith('/attacks')
        ? new Response(JSON.stringify({attack_id:'attack-one'}),{status:201})
        : new Response(JSON.stringify({scan_id:'one',status:'queued'}),{status:202});
    };
    assert.equal(toolAvailability(caps,'garak'),true);
    const args={attack_name:'Demo scan',target_id:'11111111-1111-4111-8111-111111111111',probes:['test.Blank'],generations:1,max_tokens:16,temperature:0.1,timeout_seconds:120};
    const result=await startToolRun(12,'garak',args,caps);
    assert.equal(result.status,'queued');
    assert.equal(calls[0].url,'/api/projects/12/attacks');
    assert.equal(calls[1].url,'/api/projects/12/garak/scans');
    assert.equal(JSON.parse(calls[1].opts.body).attack_id,'attack-one');
    assert.equal(JSON.parse(calls[1].opts.body).target_id,undefined);
    assert.match(toolContract('pyrit').create,/attacks\/\{attack_id\}\/pyrit-web\/run/);
  } finally {globalThis.fetch=orig;}
});
test('failed results are unavailable, never silently converted to an empty list', async () => {
  const original=globalThis.fetch;
  try {
    globalThis.fetch = async (url) => url==='/openapi.json'
      ? new Response(JSON.stringify({paths:{ [`/api/projects/${project}/assessments`]:{get:{}} }}),{status:200,headers:{'Content-Type':'application/json'}})
      : new Response(JSON.stringify({detail:'Database is unavailable'}),{status:503,headers:{'Content-Type':'application/json'}});
    clearCapabilitiesCache();
    await assert.rejects(() => listAssessmentResults(12), /Database is unavailable/);
  } finally {globalThis.fetch=original;clearCapabilitiesCache();}
});
