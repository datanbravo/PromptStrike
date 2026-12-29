import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
const src=(name)=>readFileSync(join(import.meta.dirname,'../src',name),'utf8');
test('dashboard includes required Quick Actions selector and labels',()=>{
 const dash=src('routes/+page.svelte');
 for (const label of ['Select Project','Configure LLMs','Monitor All Attacks','Quick Reports Preview','Manual Entry','CSV Import','+ Add LLM','Kill All']) assert.ok(dash.includes(label),label);
});
test('results page renders the three current pie-chart views',()=>{
 const file=src('routes/projects/[id]/results/+page.svelte');
 assert.match(file,/import PieChart from/);
 for(const heading of ['Global Outcomes','Severity','Outcomes by LLM']) assert.match(file,new RegExp(`<h3>${heading}</h3>`));
 for(const data of ['outcomeChart','severityChart','llmChart']) assert.match(file,new RegExp(`PieChart[^>]+${data}`));
});
test('results outcome charts map successful to green and unsuccessful to red',()=>{
 const file=src('routes/projects/[id]/results/+page.svelte');
 assert.ok(file.includes('colors: ["#36b37e", "#e05260", "#8793a5"]'));
 assert.ok(file.includes('style:background="var(--good)"'));
 assert.ok(file.includes('style:background="var(--danger)"'));
 assert.ok(file.includes('<span class="status success">Successful:'));
 assert.ok(file.includes('<span class="status danger">Unsuccessful:'));
});
test('SRS notes, monitoring and verdict interfaces are present',()=>{
 for(const [path,terms] of [
  ['lib/components/ProjectNotes.svelte',['Add New Note','Previous Notes','+ Add Note']],
  ['routes/projects/[id]/monitor/+page.svelte',['All Active Attacks','Live Execution Logs','Kill Attack','Pause']],
  ['routes/projects/[id]/results/+page.svelte',['Total Results','Total Vulnerabilities','Average per Attack','Analyst Verdict','Severity Distribution']],
  ['routes/projects/[id]/attacks/+page.svelte',['Custom Attack','Garak','Promptfoo','PyRIT','Use Saved Template','Use Project Template','Max Tokens']]]) {
  const file=src(path);for(const term of terms) assert.ok(file.replace(/\s+/g, " ").includes(term),`${path}: ${term}`);
 }
});
