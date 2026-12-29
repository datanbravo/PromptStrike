import test from 'node:test';
import assert from 'node:assert/strict';
import {getOfficialReport, exportOfficialReport} from '../src/lib/api/report.js';
const caps = {paths:{'/api/projects/{project_id}/report':{get:{}},'/api/projects/{project_id}/report/export':{get:{}}}};
const report = {report_id:'PS-test',revision:'a'.repeat(64),project:{project_id:'9007199254740993',llms:[]},assessments:[],summary:{},metrics:{}};

test('report preserves bigint identity and rejects incomplete or wrong-project snapshots', async()=>{
  const original=globalThis.fetch;
  try {
    let payload=report;
    globalThis.fetch=async url=>{
      assert.equal(url,'/api/projects/9007199254740993/report');
      return new Response(JSON.stringify(payload),{status:200});
    };
    assert.equal((await getOfficialReport('9007199254740993',caps)).project.project_id,'9007199254740993');
    payload={...report,project:{...report.project,project_id:'1'}};
    await assert.rejects(()=>getOfficialReport('9007199254740993',caps),/incomplete report/);
    payload={...report,summary:null};
    await assert.rejects(()=>getOfficialReport('9007199254740993',caps),/incomplete report/);
  } finally {globalThis.fetch=original;}
});

test('exports reject stale revisions, error files, and pretend PDF downloads',async()=>{
  const original=globalThis.fetch;
  try {
    globalThis.fetch=async url=>{
      assert.equal(url,`/api/projects/12/report/export?format=xml&revision=${report.revision}`);
      return new Response('{}',{status:409,headers:{'Content-Type':'application/json'}});
    };
    await assert.rejects(()=>exportOfficialReport(12,'XML',caps,report.revision),/Refresh the report/);
    globalThis.fetch=async()=>new Response('{}',{status:200,headers:{'Content-Type':'application/json'}});
    await assert.rejects(()=>exportOfficialReport(12,'HTML',caps,report.revision),/unexpected file type/);
    await assert.rejects(()=>exportOfficialReport(12,'PDF',caps,report.revision),/Print \/ Save as PDF/);
  } finally {globalThis.fetch=original;}
});

test('valid XML and HTML exports create and clean up download links',async()=>{
  const original={fetch:globalThis.fetch,document:globalThis.document,create:URL.createObjectURL,revoke:URL.revokeObjectURL,setTimeout:globalThis.setTimeout};
  const downloads=[],revoked=[];
  let removed=0;
  try {
    globalThis.document={body:{appendChild(){}},createElement(){
      return {href:'',download:'',click(){downloads.push(this.download);},remove(){removed++;}};
    }};
    URL.createObjectURL=()=> 'blob:report-test';
    URL.revokeObjectURL=url=>revoked.push(url);
    globalThis.setTimeout=(fn,ms)=>ms===5000 ? (fn(),0) : original.setTimeout(fn,ms);
    for(const format of ['XML','HTML']){
      globalThis.fetch=async()=>new Response(format==='XML'?'<report/>':'<!doctype html><p>Report</p>',{
        headers:{'content-type':format==='XML'?'application/xml':'text/html'}
      });
      await exportOfficialReport(12,format,caps,report.revision);
    }
    assert.deepEqual(downloads,['PromptStrike-12-Report.xml','PromptStrike-12-Report.html']);
    assert.equal(removed,2);
    assert.deepEqual(revoked,['blob:report-test','blob:report-test']);
  } finally {
    globalThis.fetch=original.fetch;
    if(original.document===undefined)delete globalThis.document;else globalThis.document=original.document;
    URL.createObjectURL=original.create;URL.revokeObjectURL=original.revoke;globalThis.setTimeout=original.setTimeout;
  }
});
