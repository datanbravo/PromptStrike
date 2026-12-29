import test from 'node:test';
import assert from 'node:assert/strict';
import { toolAvailability, toolContract, TOOL_OWNERS, startToolRun } from '../src/lib/api/toolRuns.js';
import { canReadReport, canExportReport } from '../src/lib/api/report.js';

const empty = { paths: {} };
test('Garak, Promptfoo and PyRIT execution is gated by real lifecycle routes', () => {
  for (const tool of ['garak','promptfoo','pyrit']) {
    assert.equal(toolAvailability(empty, tool), false);
    assert.match(toolContract(tool).create, /(?:POST \/api\/projects\/|Project-scoped)/);
    assert.ok(toolContract(tool).status);
    assert.ok(TOOL_OWNERS[tool]);
  }
});
test('Garak requires saved Attack creation, scan submission, and status operations', () => {
  const caps={ paths: {
    '/api/projects/{project_id}/garak/scans': { post:{} }
  }};
  assert.equal(toolAvailability(caps,'garak'),false);
  caps.paths['/api/projects/{project_id}/garak/scans/{scan_id}']={get:{}};
  assert.equal(toolAvailability(caps,'garak'),false);
  caps.paths['/api/projects/{project_id}/attacks']={post:{}};
  assert.equal(toolAvailability(caps,'garak'),true);
  assert.equal(toolAvailability(caps,'promptfoo'),false);
});
test('Tool execution cannot call an API without a registered contract', async () => {
  await assert.rejects(() => startToolRun('5','promptfoo',{},empty),/Promptfoo execution is currently unavailable/);
  await assert.rejects(() => startToolRun('5','pyrit',{},empty),/PyRIT execution is currently unavailable/);
});
test('A document report needs registered read and export endpoints', () => {
  assert.equal(canReadReport(empty),false);
  assert.equal(canExportReport(empty),false);
  const caps={ paths: {
    '/api/projects/{project_id}/reports/latest':{get:{}},
    '/api/projects/{project_id}/reports/export':{get:{}}
  }};
  assert.equal(canReadReport(caps),true);
  assert.equal(canExportReport(caps),true);
});

test('Garak saves the selected target in an Attack before submitting an asynchronous scan', async () => {
  const original=globalThis.fetch;
  const caps={paths:{'/api/projects/{project_id}/attacks':{post:{}},'/api/projects/{project_id}/garak/scans':{post:{}},'/api/projects/{project_id}/garak/scans/{scan_id}':{get:{}}}};
  const calls=[];
  try {
    globalThis.fetch=async (path,options)=>{
      calls.push({path,body:JSON.parse(options.body)});
      return path.endsWith('/attacks')
        ? new Response(JSON.stringify({attack_id:'attack-one'}),{status:201})
        : new Response(JSON.stringify({scan_id:'scan-one',status:'queued'}),{status:202});
    };
    const result=await startToolRun(42,'garak',{attack_name:'Hex demo',target_id:'llm-1',probes:['encoding.InjectHex'],generations:1,max_tokens:16,temperature:0.1,timeout_seconds:60},caps);
    assert.equal(result.status,'queued');
    assert.deepEqual(calls.map(call=>call.path),['/api/projects/42/attacks','/api/projects/42/garak/scans']);
    assert.deepEqual(calls[0].body,{attack_name:'Hex demo',prompt_input:'',configuration:{method:'garak',target_llm_id:'llm-1',max_tokens:16}});
    assert.equal(calls[1].body.attack_id,'attack-one');
    assert.equal(calls[1].body.target_id,undefined);
    assert.deepEqual(calls[1].body.probes,['encoding.InjectHex']);
    assert.equal(calls[1].body.timeout_seconds,60);
  } finally {globalThis.fetch=original;}
});
