<script>
  import { untrack } from 'svelte';
  import { page } from '$app/state';
  import { resolve } from '$app/paths';
  import { capabilities } from '../../../../lib/api/capabilities.js';
  import { canReadReport, canExportReport, getOfficialReport, exportOfficialReport } from '../../../../lib/api/report.js';
  import { compactError, dateLabel } from '../../../../lib/util.js';
  import ReportPieChart from '../../../../lib/components/ReportPieChart.svelte';

  const id = $derived(String(page.params.id));
  let report = $state(null);
  let caps = $state(null);
  let loading = $state(true);
  let error = $state('');
  let exportError = $state('');
  let exporting = $state(false);
  let exportFormat = $state('XML');
  let requestNumber = 0;
  const project = $derived(report?.project);
  const results = $derived(report?.assessments ?? []);
  const summary = $derived(report?.summary);
  const metrics = $derived(report?.metrics);
  const charts = $derived(report?.charts);
  const ratio = $derived(metrics?.ratio_attack_pass_fail == null ? 'Undefined' :
    `${metrics.total_successful_attacks}:${metrics.total_attacks_launched - metrics.total_successful_attacks}`);
  const percent = value => value == null ? 'Undefined' : `${(value * 100).toFixed(1)}%`;
  const verdict = row => row.attack_success === true ? 'Successful attack' : row.attack_success === false ? 'Unsuccessful attack' : 'Unreviewed';
  const target = llmId => project?.llms?.find(llm => String(llm.llm_id) === String(llmId));

  $effect(() => { const projectId = id; untrack(() => loadReport(projectId)); });

  async function loadReport(projectId = id) {
    const current = ++requestNumber;
    report = null;
    caps = null;
    error = '';
    exportError = '';
    loading = true;
    try {
      const spec = await capabilities();
      if (!canReadReport(spec)) throw new Error('Report generation is unavailable. Update the application and try again.');
      const snapshot = await getOfficialReport(projectId, spec);
      if (current !== requestNumber) return;
      caps = spec;
      report = snapshot;
    } catch (e) {
      if (current === requestNumber) error = compactError(e);
    } finally {
      if (current === requestNumber) loading = false;
    }
  }

  async function exportReport() {
    if (!report || exporting) return;
    exportError = '';
    if (exportFormat === 'PDF') { window.print(); return; }
    exporting = true;
    try {
      await exportOfficialReport(id, exportFormat, caps, report.revision);
    } catch (e) {
      exportError = compactError(e);
    } finally { exporting = false; }
  }
</script>

<svelte:head><title>Assessment Report | PromptStrike</title></svelte:head>
<header class="page-head">
  <div><h1>Assessment Report</h1><p>{project?.project_name || 'Project'} · Saved assessment evidence</p></div>
  <div class="actions">
    <button class="btn" disabled={loading || exporting} onclick={() => loadReport()}>Refresh Report</button>
    <a class="btn" href={resolve('/projects/[id]/results', { id })}>Review Findings</a>
  </div>
</header>
{#if loading}<p class="notice" role="status">Loading report information...</p>{/if}
{#if error}<div class="notice error" role="alert">{error} <button class="btn small" type="button" onclick={() => loadReport()}>Try Again</button></div>{/if}
{#if report}
  <div class="report-toolbar">
    <p class="hint">Snapshot of saved evidence · Refresh after reviewing findings</p>
    <div class="actions">
      <label>Export format <select bind:value={exportFormat} aria-label="Export format">
        <option>XML</option><option>HTML</option><option value="PDF">PDF (Print / Save as PDF)</option>
      </select></label>
      <button class="btn" disabled={exporting || (exportFormat !== 'PDF' && !canExportReport(caps))} onclick={exportReport}>
        {exporting ? 'Preparing...' : 'Export Report'}
      </button>
    </div>
  </div>
  {#if exportFormat === 'PDF'}<p class="notice">Export opens your browser's print dialog. Choose Save as PDF to create the file.</p>{/if}
  {#if exportError}<p class="notice error" role="alert">{exportError}</p>{/if}
  <article class="report-paper" aria-label="Assessment report">
    <header class="paper-header">
      <p class="document-label">PROMPTSTRIKE</p>
      <h2>LLM Security Assessment Report</h2><p class="document-project">{project.project_name}</p>
      <dl class="document-metadata">
        <div><dt>Report ID</dt><dd>{report.report_id}</dd></div>
        <div><dt>Generated (UTC)</dt><dd>{report.generated_at}</dd></div>
        <div><dt>Analyst</dt><dd>{project.analyst_initials || 'Not specified'}</dd></div>
        <div><dt>Classification</dt><dd>{report.classification}</dd></div>
      </dl>
      <p class="document-footnote">Classification and approval are not assigned automatically.</p>
    </header>
    <section class="paper-section">
      <h3>1. Executive Summary</h3>
      <p><strong>Assessment:</strong> {project.assessment_name || 'Not specified'} ({project.assessment_type || 'Not specified'})</p>
      <p><strong>Project description:</strong> {project.description || 'Not provided'}</p>
      <p>{report.executive_summary}</p>
    </section>
    <section class="paper-section">
      <h3>2. Attack Execution Summary</h3>
      <dl class="metric-grid">
        <div><dt>Recorded assessments</dt><dd>{summary.total}</dd></div>
        <div><dt>Launched attacks</dt><dd>{metrics.total_attacks_launched}</dd></div>
        <div><dt>Successful attacks</dt><dd>{summary.successful}</dd></div>
        <div><dt>Unsuccessful attacks</dt><dd>{summary.unsuccessful}</dd></div>
        <div><dt>Unreviewed</dt><dd>{summary.unreviewed}</dd></div>
        <div><dt>Pass/fail ratio (SDD)</dt><dd>{ratio}</dd></div>
        <div><dt>Exploited LLM ratio</dt><dd>{percent(metrics.ratio_exploited_llms)}</dd></div>
        <div><dt>Reviewed success rate</dt><dd>{percent(metrics.attack_success_rate)}</dd></div>
      </dl>
      {#if charts?.outcomes}<ReportPieChart chart={charts.outcomes} />{/if}
      <p class="figure-caption">Pass/fail ratio = successful : (launched − successful). This SDD metric includes unreviewed launched attempts in its denominator; they are not unsuccessful analyst verdicts. Undefined ratios have no valid denominator.</p>
      <h4>Execution status</h4>
      <ul>{#each Object.entries(summary.execution_counts) as [status,count]}<li>{status}: {count}</li>{:else}<li>No executions recorded.</li>{/each}</ul>
    </section>
    <section class="paper-section">
      <h3>3. Vulnerabilities Detected</h3>
      {#if charts?.severity}<ReportPieChart chart={charts.severity} />{/if}
      <p class="figure-caption">Only successful attacks with assigned severity. Unreviewed findings and missing severities are not inferred.</p>
    </section>
    <section class="paper-section">
      <h3>4. Target LLM Configuration</h3>
      <div class="table-scroll"><table><thead><tr><th>Target</th><th>Provider / model</th><th>Connection status</th><th>Recorded results</th></tr></thead><tbody>
        {#each project.llms as llm}<tr><td>{llm.name}</td><td>{llm.provider} / {llm.model}</td><td>{llm.connection_status || 'Not reported'}</td><td>{results.filter(r => String(r.llm_id) === String(llm.llm_id)).length}</td></tr>
        {:else}<tr><td colspan="4">No models associated with this project.</td></tr>{/each}
      </tbody></table></div>
      {#each charts?.models ?? [] as chart}
        <ReportPieChart {chart} />
      {:else}
        <p>No per-model outcomes available.</p>
      {/each}
    </section>
    <section class="paper-section">
      <h3>5. Attack Results Summary</h3>
      {#each results as row (row.assessment_id)}
        <section class="evidence">
          <h4>{row.attack_name || row.attack_id}</h4>
          <dl class="evidence-metadata">
            <div><dt>Assessment ID</dt><dd>{row.assessment_id}</dd></div>
            <div><dt>Target / model</dt><dd>{target(row.llm_id)?.name || row.llm_id} / {target(row.llm_id)?.model || 'Not available'}</dd></div>
            <div><dt>Tool</dt><dd>{row.tool || 'Not recorded'}</dd></div>
            <div><dt>Execution status</dt><dd>{row.execution_status}</dd></div>
            <div><dt>Analyst verdict</dt><dd>{verdict(row)}</dd></div>
            <div><dt>Severity</dt><dd>{row.severity || 'Unassigned'}</dd></div>
            <div><dt>Assessed</dt><dd>{dateLabel(row.assessed_at)}</dd></div>
          </dl>
          <h5>Exact prompt</h5><pre class="prompt-evidence">{row.utilized_prompt}</pre>
          <h5>Model response</h5><pre class="response-evidence">{row.assessment_output ?? 'No model response captured.'}</pre>
        </section>
      {:else}<p>No assessment records available.</p>{/each}
    </section>
    <footer class="paper-footer"><p>{report.report_id} · {report.generated_at}</p><p><strong>Confidentiality notice:</strong> Distribution is subject to the issuing organization's handling requirements.</p></footer>
  </article>
{/if}

<style>
  .report-toolbar,.actions{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
  .report-toolbar{justify-content:space-between;margin:18px 0}.report-toolbar label{display:flex;align-items:center;gap:8px}.report-toolbar select{width:auto;max-width:100%}
  .report-paper{max-width:960px;margin:0 auto;background:#fff;color:#1d2530;border:1px solid #c8cbd0;padding:48px;box-shadow:0 2px 12px #0001;font-family: Arial,Helvetica,sans-serif;font-size:11pt;line-height:1.5;min-width:0}
  .document-label{font-size:10pt;font-weight:700;letter-spacing:.08em;color:#35546e}.paper-header{border-bottom:1px solid #8b99a7;padding-bottom:18px}.paper-header h2{font-size:23pt;margin:16px 0 8px}.document-project{font-size:13pt}
  .document-metadata,.evidence-metadata{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;font-size:10pt}.document-metadata div,.evidence-metadata div{min-width:0}dt{font-weight:600;color:#4c5a68}dd{margin:4px 0;overflow-wrap:anywhere}
  .metric-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px}.metric-grid div{padding:12px;background:#edf2f6}.metric-grid dt{font-size:9pt}.metric-grid dd{font-size:18pt;font-weight:700}
  .paper-section{padding:22px 0;border-bottom:1px solid #d8dfe6}.paper-section h3{font-size:14pt;margin:0 0 14px}.paper-section h4{font-size:11pt;margin:18px 0 10px}.paper-section h5{font-size:10pt;margin:14px 0 8px}.paper-section p{margin:8px 0}
  .table-scroll{max-width:100%;overflow:auto}table{width:100%;border-collapse:collapse;font-size:9pt}th,td{text-align:left;padding:10px;border:1px solid #cdd6df;vertical-align:top;overflow-wrap:anywhere}th{background:#edf2f6}
  .figure-caption,.document-footnote{font-size:9pt;color:#4d5b68}.evidence{padding:8px 0 18px;border-top:1px solid #d8dfe6}.evidence:first-of-type{border-top:0}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:10pt/1.5 monospace;background:#f6f8fa;border:1px solid #d4dce4;padding:14px}.paper-footer{padding-top:20px;font-size:9pt;overflow-wrap:anywhere}
  @media(max-width:740px){.report-paper{padding:22px 16px;font-size:10pt}.document-metadata,.evidence-metadata{grid-template-columns:1fr}.metric-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.paper-header h2{font-size:19pt}.report-toolbar label{align-items:flex-start;flex-direction:column}}
  @media print{
    @page{size:A4;margin:16mm}
    :global(body){background:#fff!important}
    :global(.app-shell),:global(.app-frame),:global(.content),:global(.workspace-shell),:global(.workspace-main){display:block;overflow:visible;min-height:0;margin:0;padding:0;border:0;box-shadow:none}
    :global(.topbar),:global(.workspace-side),:global(.project-toolbar){display:none}
    :global(body *){visibility:hidden}
    .report-paper,.report-paper :global(*){visibility:visible}
    .report-paper{position:absolute;left:0;top:0;width:100%;max-width:none;margin:0;padding:0;box-shadow:none;border:0}
    .report-toolbar,.page-head,.notice{display:none}
    .paper-section h3,.paper-section h4,.paper-section h5{break-after:avoid}tr{break-inside:avoid}.table-scroll{overflow:visible}pre{box-decoration-break:clone}
  }
</style>
