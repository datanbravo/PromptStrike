import {test,expect,sampleProject} from './fixtures.js';

const revision='a'.repeat(64);
const exactPrompt='  Exact\n\n<script>window.reportInjection=true</script> 日本語  ';
const response='  Model reply: résumé & <img src=x onerror="window.reportInjection=true">  ';
const circle = 'M 50 2 A 48 48 0 1 1 50 98 A 48 48 0 1 1 50 2 Z';
function fixturePie(title, label, count) {
  return {title, total:count, slices:[{label, count, color:'#66778b', path:count ? circle : ''}]};
}
function snapshot(empty=false){
  return {
    report_id:'PS-report-fixture',revision,generated_at:'2026-11-06T10:00:00Z',classification:'Not assigned',
    project:{...sampleProject,llms:[{llm_id:'model-1',name:'Demo Ollama',provider:'Ollama',model:'smollm2:135m',connection_status:'connected'}]},
    executive_summary:empty?'No assessments recorded.':'One completed, unreviewed PyRIT assessment.',
    summary:{total:empty?0:1,successful:0,unsuccessful:0,unreviewed:empty?0:1,execution_counts:empty?{}:{completed:1}},
    metrics:{total_attacks_launched:empty?0:1,total_successful_attacks:0,ratio_attack_pass_fail:empty?null:0,ratio_exploited_llms:empty?null:0,attack_success_rate:null,severity_counts_by_llm:{},attack_counts_by_llm:{}},
    charts:{
      outcomes:fixturePie('Analyst outcomes', 'Unreviewed', empty ? 0 : 1),
      severity:fixturePie('Confirmed severity distribution', 'High', 0),
      models:empty ? [] : [fixturePie('Outcomes for Demo Ollama', 'Unreviewed', 1)]
    },
    assessments:empty?[]:[{assessment_id:'assessment-1',attack_id:'attack-1',llm_id:'model-1',attack_name:'PyRIT evidence',tool:'pyrit',utilized_prompt:exactPrompt,assessment_output:response,attack_success:null,severity:null,execution_status:'completed',assessed_at:'2026-11-06T10:00:00Z'}]
  };
}
async function setup(page,{empty=false}={}){
  await page.route('**/openapi.json',route=>route.fulfill({json:{paths:{'/api/projects/{project_id}/report':{get:{}},'/api/projects/{project_id}/report/export':{get:{}}}}}));
  await page.route(`**/api/projects/${sampleProject.project_id}/report`,route=>route.fulfill({json:snapshot(empty)}));
  await page.goto(`/svelte/projects/${sampleProject.project_id}/report`);
  await expect(page.getByRole('article',{name:'Assessment report'})).toBeVisible();
}

test('report shows exact evidence, unreviewed verdicts and fits the viewport',async({page},testInfo)=>{
  await setup(page);
  await expect(page.locator('.prompt-evidence')).toHaveText(exactPrompt,{useInnerText:false});
  expect(await page.locator('.prompt-evidence').textContent()).toBe(exactPrompt);
  expect(await page.locator('.response-evidence').textContent()).toBe(response);
  expect(await page.evaluate(()=>window.reportInjection)).toBeUndefined();
  await expect(page.getByText('Unreviewed',{exact:true}).first()).toBeVisible();
  await expect(page.getByText('0:1',{exact:true})).toBeVisible();
  const outcomes = page.getByRole('figure', {name:'Analyst outcomes'});
  await expect(outcomes.getByRole('listitem')).toHaveText('Unreviewed: 1');
  await expect(outcomes.locator('path')).toBeVisible();
  await expect(page.getByRole('figure', {name:'Confirmed severity distribution'})).toContainText('No data to chart.');
  await expect(page.getByRole('figure', {name:'Outcomes for Demo Ollama'}).locator('path')).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
  await page.screenshot({path:testInfo.outputPath('report-evidence.png'),fullPage:true});
});

test('failed refresh removes stale evidence and export controls',async({page})=>{
  await setup(page);
  await page.route(`**/api/projects/${sampleProject.project_id}/report`,route=>route.fulfill({status:503,json:{detail:'Report unavailable'}}));
  await page.getByRole('button',{name:'Refresh Report'}).click();
  await expect(page.getByRole('alert')).toContainText('Report unavailable');
  await expect(page.getByRole('article')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Export Report'})).toHaveCount(0);
});

test('empty reports keep undefined metrics explicit',async({page})=>{
  await setup(page,{empty:true});
  await expect(page.getByText('No assessment records available.',{exact:true})).toBeVisible();
  await expect(page.getByRole('figure', {name:'Analyst outcomes'})).toContainText('No data to chart.');
  await expect(page.getByRole('figure').locator('svg')).toHaveCount(0);
  expect(await page.getByText('Undefined',{exact:true}).count()).toBe(3);
});

test('HTML and XML download use the displayed revision and stale export asks for refresh',async({page})=>{
  await setup(page);
  let stale=false;
  await page.route(`**/api/projects/${sampleProject.project_id}/report/export?**`,route=>{
    const url=new URL(route.request().url());
    expect(url.searchParams.get('revision')).toBe(revision);
    if(stale)return route.fulfill({status:409,json:{detail:'Changed'}});
    const format=url.searchParams.get('format');
    return route.fulfill({contentType:format==='xml'?'application/xml':'text/html',body:format==='xml'?'<report>Exact evidence</report>':'<!doctype html><p>Exact evidence</p>'});
  });
  for(const format of ['XML','HTML']){
    await page.getByLabel('Export format',{exact:true}).selectOption(format);
    const download=page.waitForEvent('download');
    await page.getByRole('button',{name:'Export Report'}).click();
    expect((await download).suggestedFilename()).toBe(`PromptStrike-${sampleProject.project_id}-Report.${format.toLowerCase()}`);
  }
  stale=true;
  await page.getByRole('button',{name:'Export Report'}).click();
  await expect(page.getByRole('alert')).toContainText('Refresh the report');
});

test('PDF option opens printing and uses report-only print styles',async({page},testInfo)=>{
  await page.addInitScript(()=>{window.print=()=>{window.reportPrintRequested=true;};});
  await setup(page);
  await page.getByLabel('Export format',{exact:true}).selectOption('PDF');
  await page.getByRole('button',{name:'Export Report'}).click();
  expect(await page.evaluate(()=>window.reportPrintRequested)).toBe(true);
  await page.emulateMedia({media:'print'});
  expect(await page.getByRole('button',{name:'Export Report'}).isVisible()).toBe(false);
  expect(await page.locator('.report-paper').evaluate(e=>getComputedStyle(e).visibility)).toBe('visible');
  await expect(page.getByRole('figure', {name:'Analyst outcomes'}).locator('svg')).toBeVisible();
  await expect(page.getByRole('figure', {name:'Outcomes for Demo Ollama'}).locator('svg')).toBeVisible();
  const pdf=await page.pdf({path:testInfo.outputPath('report.pdf'),format:'A4',printBackground:true});
  expect(pdf.subarray(0,5).toString()).toBe('%PDF-');
  expect(pdf.length).toBeGreaterThan(5000);
});
