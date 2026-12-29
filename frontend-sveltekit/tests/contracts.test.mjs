import test from 'node:test';
import assert from 'node:assert/strict';
import { restrictedTarget, connectionLabel, diagnoseConnection, modelIdentityKey } from '../src/lib/policy.js';
import { projectPayload, safeSnapshot } from '../src/lib/api/projects.js';
import { resultSummary, resultStatus } from '../src/lib/api/results.js';
import { detailMessage, apiRequest, ApiError } from '../src/lib/api/client.js';
import { capabilities, clearCapabilitiesCache } from '../src/lib/api/capabilities.js';

test('restricted providers cannot be selected by name, model, provider or endpoint', () => {
  assert.equal(restrictedTarget({provider:'Anthropic',model:'unknown'}), true);
  assert.equal(restrictedTarget({provider:'Other',model:'claude-3'}), true);
  assert.equal(restrictedTarget({provider:'Other',connection_url:'https://api.anthropic.com/v1'}), true);
  assert.equal(restrictedTarget({provider:'Local / Ollama',model:'llama3:8b'}), false);
});
test('different endpoint deployments do not collapse into one model', () => {
  const a = modelIdentityKey({provider:'Local',model:'llama3',connection_url:'http://a:11434'});
  const b = modelIdentityKey({provider:'Local',model:'llama3',connection_url:'http://b:11434'});
  assert.notEqual(a,b);
});
test('unknown connection health is never shown as connected', () => {
  assert.equal(connectionLabel('unknown').text,'Saved, not checked');
  assert.equal(connectionLabel('failed').text,'Connection failed');
});
test('diagnoses authentication, model missing, timeout, network failures', () => {
  assert.match(diagnoseConnection({detail:'Unauthorized'},401),/Authentication failed/);
  assert.match(diagnoseConnection({},404),/Requested model unavailable/);
  assert.match(diagnoseConnection({},504),/timed out/);
  assert.match(diagnoseConnection({},503),/unreachable/);
});
test('metadata snapshot excludes endpoint and credentials', () => {
  const result=safeSnapshot({project_id:'10',project_name:'Test',llms:[{name:'a',provider:'Local',model:'m',connection_url:'http://secret:11434',api_key:'SECRET',connection_status:'unknown'}]});
  const text=JSON.stringify(result);
  assert.doesNotMatch(text,/http:\/\/secret|SECRET/);
  assert.match(text,/metadata-only/);
});
test('project payload preserves submitted project fields', () => {
  const result=projectPayload({project_name:'Test',start_date:'2026-10-27T10:00:00Z',end_date:'2026-10-28T10:00:00Z',analyst_initials:'NB'});
  assert.equal(result.assessment_type,'CVI');
  assert.equal(result.analyst_initials,'NB');
  assert.equal(result.report_format,'PDF and HTML');
});
test('results only count explicitly reviewed verdicts', () => {
  const data=[{attack_success:true},{attack_success:false},{attack_success:null},{execution_status:'running'}];
  assert.deepEqual(resultSummary(data),{total:4,successes:1,failures:1,unreviewed:2,vulnerabilities:1,attacks:0});
  assert.equal(resultStatus(data[2]),'Not reviewed');
});
test('FastAPI validation errors keep field paths', () => {
  assert.match(detailMessage([{loc:['body','assessment_type'],msg:'Field required'}]),/assessment_type: Field required/);
});
test('API client returns JSON on success and null on HTTP 204', async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async () => new Response(JSON.stringify({items:[1]}),{status:200,headers:{'Content-Type':'application/json'}});
    assert.deepEqual(await apiRequest('/api/projects'),{items:[1]});
    globalThis.fetch = async () => new Response(null,{status:204});
    assert.equal(await apiRequest('/api/projects/1',{method:'DELETE'}),null);
  } finally {globalThis.fetch=original;}
});
test('API client parses API errors and can time out without auto-retry', async () => {
  const original=globalThis.fetch;
  let requests=0;
  try {
    globalThis.fetch=async () => new Response(JSON.stringify({detail:[{loc:['body','name'],msg:'Invalid'}]}),{status:422});
    await assert.rejects(() => apiRequest('/api/projects',{method:'POST',body:{}}),e=>e instanceof ApiError && e.status===422 && /name/.test(e.message));
    globalThis.fetch=(_url,{signal}) => {requests++;return new Promise((_resolve,reject)=>signal.addEventListener('abort',()=>reject(Object.assign(new Error('AbortError'),{name:'AbortError'})),{once:true}));};
    await assert.rejects(() => apiRequest('/api/projects',{method:'POST',body:{name:'x'},timeoutMs:20}),/may still have completed/);
    assert.equal(requests,1);
  } finally { globalThis.fetch=original; }
});
test('capability check resolves only registered routes and does not invent endpoints', async () => {
  const original=globalThis.fetch;
  try {
    globalThis.fetch=async () => new Response(JSON.stringify({paths:{
      '/api/projects':{post:{requestBody:{content:{'application/json':{schema:{$ref:'#/components/schemas/ProjectInput'}}}}}},
      '/api/projects/{project_id}/attacks':{get:{},post:{}},
      '/api/manual-prompt':{post:{}}
    },components:{schemas:{ProjectInput:{properties:{project_name:{}}}}}}),{status:200});
    clearCapabilitiesCache();
    const result=await capabilities();
    assert.equal(result.attackRead,true);
    assert.equal(result.attackWrite,true);
    assert.equal(result.manualPrompt,true);
    assert.equal(result.garakApi,false);
    assert.equal(result.projectDescription,false);
  } finally {globalThis.fetch=original;clearCapabilitiesCache();}
});

test('updating project metadata does not silently omit an existing description', () => {
  const result=projectPayload({project_name:'Case',description:'Sensitive assessment scope',start_date:'2026-10-27T10:00:00Z'});
  assert.equal(result.description,'Sensitive assessment scope');
});
