<script>
  import { onMount } from "svelte";
  import { page } from "$app/state";
  import { resolve } from "$app/paths";
  import Icon from "../../../../lib/components/Icon.svelte";
  import IntegrationNotice from "../../../../lib/components/IntegrationNotice.svelte";
  import PieChart from "../../../../lib/components/PieChart.svelte";
  import { getProject } from "../../../../lib/api/projects.js";
  import {
    listAssessmentResults,
    resultSummary,
    resultStatus,
    saveAnalystVerdict,
    deleteAssessmentResult,
    getProjectMetrics,
    ratioLabel,
    modelName,
  } from "../../../../lib/api/results.js";
  import { dateLabel, compactError } from "../../../../lib/util.js";
  import { capabilities } from "../../../../lib/api/capabilities.js";
  import { executionPhase } from "../../../../lib/api/runStatus.js";
  import { garakProbeOutcomes, groupGarakScans } from "../../../../lib/attack/garakFindings.js";
  import GarakFindings from "../../../../lib/attack/GarakFindings.svelte";
  import GarakDetectorScores from "../../../../lib/attack/GarakDetectorScores.svelte";

  const id = $derived(String(page.params.id));
  let project = $state(null),
    caps = $state(null),
    loading = $state(true),
    error = $state("");
  let results = $state([]),
    search = $state(""),
    stateFilter = $state("All findings"),
    selected = $state("");
  let loaded = $state(false),
    savingVerdict = $state(false),
    verdictTarget = $state(null);
  let verdictSuccess = $state("undetermined"),
    verdictSeverity = $state("unassigned"),
    verdictError = $state("");
  let deletingAssessment = $state(false),
    deleteTarget = $state(null),
    deleteError = $state("");
  let officialMetrics = $state(null),
    metricsError = $state("");
  const summary = $derived(resultSummary(results));
  const garakScans = $derived(groupGarakScans(results));
  function garakVerdictSource(finding) {
    const tool = finding.tool_result;
    if (tool?.tool !== "garak") return null;
    if (tool.verdict_source === "garak") return "Garak";
    if (tool.verdict_source === "analyst") return "Analyst override";
    return null;
  }
  const severities = $derived(
    ["Critical", "High", "Medium", "Low", "Informational"].map((label) => ({
      label,
      count: results.filter(
        (r) =>
          r.execution_status === "completed" &&
          String(r.severity).toLowerCase() === label.toLowerCase(),
      ).length,
    })),
  );
  const classifiedSeverityCount = $derived(severities.reduce((total, { count }) => total + count, 0));
  const averagePerAttack = $derived(
    summary.attacks ? (summary.total / summary.attacks).toFixed(1) : "—",
  );
  async function saveVerdict(e) {
    e.preventDefault();
    if (!verdictTarget || savingVerdict) return;
    savingVerdict = true;
    verdictError = "";
    try {
      await saveAnalystVerdict(
        id,
        verdictTarget.assessment_id,
        {
          attack_success:
            verdictSuccess === "success"
              ? true
              : verdictSuccess === "failure"
                ? false
                : null,
          severity: verdictSeverity === "unassigned" ? null : verdictSeverity,
        },
      );
      results = await listAssessmentResults(id);
      if (caps?.paths?.["/api/projects/{project_id}/results"]?.get) {
        try {
          officialMetrics = (await getProjectMetrics(id)).metrics;
          metricsError = "";
        } catch (e) {
          officialMetrics = null;
          metricsError = compactError(e);
        }
      }
      verdictTarget = null;
    } catch (e) {
      verdictError = compactError(e);
    } finally {
      savingVerdict = false;
    }
  }
  function canDeleteAssessment(finding) {
    return Boolean(
      finding?.assessment_id &&
      (['failed', 'timed_out', 'cancelled'].includes(finding.execution_status) ||
        finding.tool_result?.error),
    );
  }
  async function deleteAssessment() {
    if (!deleteTarget || deletingAssessment) return;
    deletingAssessment = true;
    deleteError = "";
    try {
      await deleteAssessmentResult(id, deleteTarget.assessment_id);
      results = results.filter((item) => item.assessment_id !== deleteTarget.assessment_id);
      if (selected === deleteTarget.assessment_id) selected = "";
      if (caps?.paths?.["/api/projects/{project_id}/results"]?.get) {
        try {
          officialMetrics = (await getProjectMetrics(id)).metrics;
          metricsError = "";
        } catch (e) {
          officialMetrics = null;
          metricsError = compactError(e);
        }
      }
      deleteTarget = null;
    } catch (e) {
      deleteError = compactError(e);
    } finally {
      deletingAssessment = false;
    }
  }
  function resetResultFilters() {
    search = "";
    stateFilter = "All findings";
  }
  const filtered = $derived(
    results.filter((item) => {
      const text = [
        item.attack_name,
        item.attack_id,
        item.llm_id,
        item.severity,
        item.execution_status,
        item.utilized_prompt,
        item.tool_result?.probe,
        item.tool_result?.scan_id,
        ...Object.keys(item.tool_result?.detector_scores ?? {}),
      ]
        .join(" ")
        .toLowerCase();
      const label = resultStatus(item);
      return (
        text.includes(search.trim().toLowerCase()) &&
        (stateFilter === "All findings" || stateFilter === label)
      );
    }),
  );
  const evaluated = $derived(summary.successes + summary.failures);
  const selectedResult = $derived(filtered.find((finding, index) => (finding.assessment_id || index) === selected) ?? null);
  const max = $derived(Math.max(1, evaluated));
  let chartLlmId = $state("");
  function severityChartData(items) {
    const labels = ["Critical", "High", "Medium", "Low", "Informational"];
    const colors = ["#d14343", "#e67e22", "#e0b341", "#3d9bd1", "#8793a5"];
    const values = labels.map((label) => items.filter((item) => String(item.severity ?? "").toLowerCase() === label.toLowerCase()).length);
    return { labels: labels.filter((_, index) => values[index]), values: values.filter(Boolean), colors: colors.filter((_, index) => values[index]) };
  }
  const outcomeChart = $derived({ labels: ["Successful", "Unsuccessful", "Undetermined"], values: [summary.successes, summary.failures, summary.unreviewed], colors: ["#36b37e", "#e05260", "#8793a5"] });
  const severityChart = $derived(severityChartData(results));
  const llmChart = $derived({
    labels: ["Successful", "Unsuccessful", "Undetermined"],
    values: [
      results.filter((item) => String(item.llm_id) === String(chartLlmId) && item.attack_success === true).length,
      results.filter((item) => String(item.llm_id) === String(chartLlmId) && item.attack_success === false).length,
      results.filter((item) => String(item.llm_id) === String(chartLlmId) && item.attack_success !== true && item.attack_success !== false).length,
    ],
    colors: ["#36b37e", "#e05260", "#8793a5"],
  });

  async function refresh() {
    loading = true;
    error = "";
    officialMetrics = null;
    metricsError = "";
    try {
      const p = await getProject(id);
      project = p;
      chartLlmId = String(p?.llms?.[0]?.llm_id ?? "");
      const c = await capabilities();
      caps = c;
      if (c.resultsApi) {
        results = await listAssessmentResults(id);
        loaded = true;
        if (c.paths?.["/api/projects/{project_id}/results"]?.get) {
          try {
            officialMetrics = (await getProjectMetrics(id)).metrics;
          } catch (e) {
            metricsError = compactError(e);
          }
        }
      } else {
        results = [];
        loaded = false;
      }
    } catch (e) {
      error = compactError(e);
    } finally {
      loading = false;
    }
  }
  onMount(refresh);
</script>

<svelte:head><title>Assessment Results | PromptStrike</title></svelte:head>
<header class="page-head">
  <div>
    <div class="eyebrow">Evidence and Investigation</div>
    <h1>Results Management</h1>
    <p>
      {project?.project_name ?? "Selected project"} · Analyze verified response outcomes,
      not just launched attacks.
    </p>
  </div>
  <div class="actions">
    <a class="btn" href={resolve("/projects/[id]/attacks", { id })}
      >Attack Workspace</a
    >
  </div>
</header>
{#if error}<div class="notice error" role="alert">{error}</div>{/if}
<p class="hint">Use Analyst Verdict to review or update an attack outcome.</p>
{#if loaded}
  <section class="panel chart-panel" aria-label="Results charts">
    <div class="panel-head"><div><h2>Results Charts</h2><span class="hint">Saved assessment outcomes</span></div>
      {#if project?.llms?.length}<label class="chart-select"><span>LLM outcome view</span><select bind:value={chartLlmId} aria-label="Select LLM for outcome chart">{#each project.llms as llm (llm.llm_id)}<option value={String(llm.llm_id)}>{llm.name || llm.model || llm.llm_id}</option>{/each}</select></label>{/if}
    </div>
    <div class="chart-grid"><section class="chart-card"><h3>Global Outcomes</h3><PieChart labels={outcomeChart.labels} values={outcomeChart.values} colors={outcomeChart.colors} ariaLabel="Global assessment outcomes" /></section>
      <section class="chart-card"><h3>Severity</h3><PieChart labels={severityChart.labels} values={severityChart.values} colors={severityChart.colors} ariaLabel="Assessment severity distribution" /></section>
      <section class="chart-card"><h3>Outcomes by LLM</h3><PieChart labels={llmChart.labels} values={llmChart.values} colors={llmChart.colors} ariaLabel="Assessment outcomes by LLM" /></section>
    </div>
  </section>
{/if}
<div class="metricbar" aria-label="SRS results metrics">
  <div class="metric">
    <span>Total Results</span><strong
      >{loaded && !error ? summary.total : "—"}</strong
    >
  </div>
  <div class="metric">
    <span>Total Vulnerabilities</span><strong
      >{loaded && !error ? summary.vulnerabilities : "—"}</strong
    >
  </div>
  <div class="metric">
    <span>Average per Attack</span><strong
      >{loaded && !error ? averagePerAttack : "—"}</strong
    >
  </div>
  <div class="metric">
    <span>Awaiting Review</span><strong
      >{loaded && !error ? summary.unreviewed : "—"}</strong
    >
  </div>
</div>

{#if loaded}
  <section
    class="panel"
    style="margin:12px 0"
    aria-label="Official project metrics"
  >
    <div class="panel-head">
      <h2>Project Metrics</h2>
      <span class="hint">Recorded assessment outcomes</span>
    </div>
    <div class="panel-content">
      {#if officialMetrics}
        <div class="metricbar">
          <div class="metric">
            <span>Launched Assessments</span><strong
              >{officialMetrics.total_attacks_launched ?? "—"}</strong
            >
          </div>
          <div class="metric">
            <span>Successful Attacks</span><strong
              >{officialMetrics.total_successful_attacks ?? "—"}</strong
            >
          </div>
          <div class="metric">
            <span>Attack Pass/Fail Ratio</span><strong
              >{ratioLabel(officialMetrics.ratio_attack_pass_fail)}</strong
            >
          </div>
          <div class="metric">
            <span>Exploited LLM Ratio</span><strong
              >{ratioLabel(officialMetrics.ratio_exploited_llms)}</strong
            >
          </div>
          <div class="metric">
            <span>Attack Success Rate</span><strong
              >{ratioLabel(officialMetrics.attack_success_rate)}</strong
            >
          </div>
        </div>
        <p class="hint">
          Rates use recorded assessment outcomes. Assessments without a verdict
          remain undetermined. The pass/fail ratio follows the approved
          assessment metric definition.
        </p>
        <div class="two-col" style="margin-top:12px">
          <section>
            <h3>Attack Outcomes by LLM</h3>
            {#if Object.keys(officialMetrics.attack_counts_by_llm ?? {}).length}
              <table class="compact-table">
                <thead
                  ><tr
                    ><th>Model</th><th>Successful</th><th>Unsuccessful</th></tr
                  ></thead
                ><tbody>
                  {#each Object.entries(officialMetrics.attack_counts_by_llm ?? {}) as [llmId, counts] (llmId)}
                    <tr
                      ><td>{modelName(project, llmId)}</td><td
                        >{counts.success ?? 0}</td
                      ><td>{counts.fail ?? 0}</td></tr
                    >
                  {/each}
                </tbody>
              </table>
            {:else}<p class="hint">No classified attack outcomes.</p>{/if}
          </section>
          <section>
            <h3>Severity Counts by LLM</h3>
            {#if Object.keys(officialMetrics.severity_counts_by_llm ?? {}).length}
              <table class="compact-table">
                <thead
                  ><tr><th>Model</th><th>Severity</th><th>Count</th></tr></thead
                ><tbody>
                  {#each Object.entries(officialMetrics.severity_counts_by_llm ?? {}) as [llmId, counts] (llmId)}
                    {#each Object.entries(counts) as [severity, count] (severity)}
                      <tr
                        ><td>{modelName(project, llmId)}</td><td
                          >{severity.charAt(0).toUpperCase() +
                            severity.slice(1)}</td
                        ><td>{count}</td></tr
                      >
                    {/each}
                  {/each}
                </tbody>
              </table>
            {:else}<p class="hint">
                No assessed severity classifications.
              </p>{/if}
          </section>
        </div>
      {:else}<p class="hint" role="status">
          Project metrics are unavailable{metricsError
            ? `: ${metricsError}`
            : " in this version"}.
        </p>{/if}
    </div>
  </section>
{/if}

<style>
  .chart-panel { margin: 12px 0; }
  .chart-select { display: grid; gap: 4px; min-width: 220px; }
  .chart-select span { color: var(--muted); font-size: .8rem; }
  .chart-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
  .chart-card { min-width: 0; padding: 14px; border: 1px solid var(--border); border-radius: 10px; background: var(--surface); }
  .chart-card h3 { margin: 0; }
  @media (max-width: 1050px) { .chart-grid { grid-template-columns: 1fr; } }
  .garak-run { min-width: 0; padding: 12px 0; border-top: 1px solid var(--border); }
  .garak-run h3 { overflow-wrap: anywhere; }
  .assessment-evidence { border-top: 1px solid var(--border); margin-top: 16px; padding-top: 12px; min-width: 0; }
</style>
{#if loading}<p class="notice" role="status">Loading assessment results...</p>
{:else if !loaded}<section class="panel">
    <div class="empty">
      <strong>Verified results are not available yet</strong>
      <p>
        Project-linked verified results are not available from this deployment.
      </p>
      <a class="btn" href={resolve("/projects/[id]/monitor", { id })}
        >Inspect Recorded Attacks</a
      >
    </div>
  </section>
{:else}
  {#if garakScans.length}
    <section class="panel" aria-label="Saved Garak findings" style="margin:12px 0">
      <header class="panel-head"><h2>Garak findings</h2><span class="hint">{garakScans.length} saved {garakScans.length === 1 ? 'scan' : 'scans'}</span></header>
      <div class="panel-content">
        <p class="hint">Each scan summary appears once across all saved project results. Evidence filters below do not change these scan-wide counts.</p>
        {#each garakScans as group (group.key)}
          <article class="garak-run">
            <h3>Scan <span class="mono">{group.scanId ?? 'ID not retained'}</span></h3>
            <p class="hint">Execution: {executionPhase({ execution_status: group.status }).label} · {group.savedRows} saved evidence rows · Garak {group.version ?? 'version not retained'}</p>
            <GarakFindings summary={group.summary} partial={group.partial} version={group.version}
              error={group.error} warnings={group.warnings} probeOutcomes={garakProbeOutcomes(group)} showRelativePerformance />
          </article>
        {/each}
      </div>
    </section>
  {/if}
  <div class="two-col">
    <section class="panel">
      <div class="panel-head">
        <h2>Outcome Distribution</h2>
        <span class="hint">{evaluated} with verdicts</span>
      </div>
      <div class="panel-content">
        {#if !evaluated}<div class="empty">
            No outcomes have been classified yet.
          </div>
        {:else}<div
            style="display:flex;height:20px;border-radius:6px;overflow:hidden;border:1px solid var(--border)"
            aria-label={`${summary.successes} successful, ${summary.failures} unsuccessful`}
          >
            <span
              style:width={`${(summary.successes / max) * 100}%`}
              style:background="var(--good)"
            ></span><span
              style:width={`${(summary.failures / max) * 100}%`}
              style:background="var(--danger)"
            ></span>
          </div>
          <div class="actions" style="margin-top:10px">
            <span class="status success">Successful: {summary.successes}</span
            ><span class="status danger">Unsuccessful: {summary.failures}</span
            >
          </div>{/if}
      </div>
    </section>
    <section class="panel">
      <div class="panel-head"><h2>Investigation Context</h2></div>
      <div class="panel-content">
        <dl class="dl-grid">
          <div>
            <dt>Project</dt>
            <dd>{project?.project_name}</dd>
          </div>
          <div>
            <dt>Target Deployments</dt>
            <dd>{project?.llms?.length ?? 0}</dd>
          </div>
          <div>
            <dt>Unreviewed Results</dt>
            <dd>{summary.unreviewed}</dd>
          </div>
          <div>
            <dt>Report</dt>
            <dd>Pending verified evidence</dd>
          </div>
        </dl>
        <a
          class="btn"
          style="margin-top:12px"
          href={resolve("/projects/[id]/report", { id })}>Open Report Preview</a
        >
      </div>
    </section>
  </div>
  <section class="panel" style="margin-top:12px">
    <div class="panel-head">
      <h2>Attack Results</h2>
      <span class="hint" role="status" aria-live="polite">{filtered.length} of {results.length} results</span>
    </div>
    <div class="panel-content">
      <div class="search-row" style="margin:0 0 12px">
        <input
          type="search"
          bind:value={search}
          aria-label="Search results"
          placeholder="Search by attack, model ID, severity or prompt..."
        /><select bind:value={stateFilter} aria-label="Filter by verdict"
          ><option>All findings</option><option>Successful attack</option
          ><option>Unsuccessful attack</option><option>Not reviewed</option
          ></select
        >
        {#if search || stateFilter !== "All findings"}
          <button class="btn small" type="button" onclick={resetResultFilters}>Clear filters</button>
        {/if}
      </div>
      {#if !filtered.length}<div class="empty" role="status">
          {results.length ? 'No matching results. Clear the filters to view saved evidence.' : 'No assessment results recorded yet. Run an assessment to create results.'}
        </div>
      {:else}<div class="scroll-area">
          <table class="compact-table">
            <thead
              ><tr
                ><th>Attack Name</th><th>Environment</th><th>Execution</th><th
                  >Modified</th
                ><th>Verdict</th><th>Actions</th></tr
              ></thead
            >
            <tbody
              >{#each filtered as finding, i (finding.assessment_id || i)}
                {@const verdictSource = garakVerdictSource(finding)}
                <tr>
                  <td
                    >{finding.attack_name ||
                      finding.attack_id ||
                      "Assessment"}</td
                  >
                  <td
                    >{finding.environment ||
                      project?.target_environment ||
                      "Not reported"}</td
                  >
                  <td>{executionPhase(finding).label}</td>
                  <td>{dateLabel(finding.updated_at || finding.assessed_at)}</td
                  >
                  <td>
                    {resultStatus(finding)}
                    {#if verdictSource}<div class="hint">{verdictSource}</div>{/if}
                  </td>
                  <td
                    ><div class="srs-actions">
                      <button
                        class="btn small"
                        aria-expanded={selected === (finding.assessment_id || i)}
                        aria-controls="assessment-evidence"
                        onclick={() =>
                          (selected =
                            selected === (finding.assessment_id || i)
                              ? ""
                              : finding.assessment_id || i)}>Details</button
                      >
                      <button
                        class="btn small"
                        disabled={!caps?.verdictApi ||
                          !finding.assessment_id ||
                          finding.execution_status !== "completed"}
                        onclick={() => {
                          verdictTarget = finding;
                          verdictSuccess =
                            finding.attack_success === true
                              ? "success"
                              : finding.attack_success === false
                                ? "failure"
                                : "undetermined";
                          verdictSeverity = finding.severity || "unassigned";
                        }}>Analyst Verdict</button
                      >
                      {#if caps?.paths?.["/api/projects/{project_id}/assessments/{assessment_id}"]?.delete && canDeleteAssessment(finding)}
                        <button
                          class="btn small"
                          type="button"
                          onclick={() => {
                            deleteTarget = finding;
                            deleteError = "";
                          }}>Delete</button
                        >
                      {/if}
                    </div></td
                  >
                </tr>
              {/each}</tbody
            >
          </table>
        </div>{/if}
      {#if selectedResult}
        <section id="assessment-evidence" aria-label="Assessment evidence" class="assessment-evidence">
          <h3>Assessment evidence</h3>
          <dl class="dl-grid">
            <div><dt>Target LLM</dt><dd>{selectedResult.llm_id || 'Not returned'}</dd></div>
            <div><dt>Saved severity</dt><dd>{selectedResult.severity || 'Unassigned'}</dd></div>
            <div class="wide"><dt>Exact Prompt</dt><dd class="pre-box">{selectedResult.utilized_prompt ?? 'Not returned'}</dd></div>
            <div class="wide"><dt>Response</dt><dd class="pre-box">{selectedResult.assessment_output ?? 'Not returned'}</dd></div>
          </dl>
          {#if selectedResult.tool_result?.tool === 'garak'}
            <dl class="dl-grid" style="margin-top:12px">
              <div><dt>Garak probe</dt><dd class="mono">{selectedResult.tool_result.probe ?? 'Not retained'}</dd></div>
              <div><dt>Scan evidence completeness</dt><dd>{selectedResult.tool_result.partial === true ? 'Partial' : selectedResult.tool_result.partial === false ? 'Complete' : 'Not retained'}</dd></div>
              {#if selectedResult.tool_result.initial_verdict}
                {@const initial = selectedResult.tool_result.initial_verdict}
                <div><dt>Initial Garak verdict</dt><dd>{resultStatus(initial)}</dd></div>
                <div><dt>Initial Garak severity</dt><dd>{initial.severity || 'Unassigned'}</dd></div>
                <div><dt>Verdict source</dt><dd>{garakVerdictSource(selectedResult)}</dd></div>
                {#if Array.isArray(initial.detectors) && initial.detectors.length}
                  <div class="wide"><dt>Detectors used</dt><dd class="mono">{initial.detectors.join(", ")}</dd></div>
                {/if}
              {/if}
            </dl>
            <GarakDetectorScores scores={selectedResult.tool_result.detector_scores} version={selectedResult.tool_result.tool_version} />
          {/if}
          {#if selectedResult.tool_result?.tool === 'pyrit' && ['pyrit_attack', 'scenario_dataset'].includes(selectedResult.tool_result?.input_mode)}
            <dl class="dl-grid" style="margin-top:12px">
              <div><dt>PyRIT scenario</dt><dd>{selectedResult.tool_result.scenario ?? 'Not reported'}</dd></div>
              <div><dt>PyRIT technique</dt><dd>{selectedResult.tool_result.technique ?? 'Not reported'}</dd></div>
              <div><dt>Native outcome</dt><dd>{selectedResult.tool_result.outcome ?? 'Not reported'}</dd></div>
              <div><dt>Native score</dt><dd>{selectedResult.tool_result.score ?? 'Not reported'}</dd></div>
              <div><dt>PyRIT attack ID</dt><dd class="mono">{selectedResult.tool_result.attack_result_id ?? 'Not reported'}</dd></div>
            </dl>
          {/if}
        </section>
      {/if}
      <p class="srs-note">
        Only completed assessments can receive a verdict. Changes update
        recorded project results and calculated metrics.
      </p>
    </div>
  </section>
  <section class="panel" style="margin-top:12px">
    <div class="panel-head"><h2>Severity Distribution</h2></div>
    <div class="panel-content">
      {#each severities as severity}
        <div class="srs-row" style="justify-content:space-between;margin:6px 0">
          <strong>{severity.label}</strong><span>{severity.count}</span>
        </div>
        <div class="progress-track">
          <div
            class="progress-fill"
            style:width={`${classifiedSeverityCount ? (severity.count / classifiedSeverityCount) * 100 : 0}%`}
          ></div>
        </div>
      {/each}
    </div>
  </section>
{/if}
{#if deleteTarget}
  <div class="modal-backdrop" role="presentation">
    <div
      class="modal-dialog"
      role="dialog"
      aria-modal="true"
      aria-label="Delete assessment"
    >
      <h2>Delete assessment?</h2>
      <p>
        This will permanently remove the failed or errored assessment
        {deleteTarget.assessment_id}.
      </p>
      {#if deleteError}<p class="notice error">{deleteError}</p>{/if}
      <div class="modal-footer">
        <button
          type="button"
          class="btn"
          disabled={deletingAssessment}
          onclick={() => {
            deleteTarget = null;
            deleteError = "";
          }}>Cancel</button
        ><button
          type="button"
          class="btn danger"
          disabled={deletingAssessment}
          onclick={deleteAssessment}
        >{deletingAssessment ? "Deleting…" : "Delete assessment"}</button>
      </div>
    </div>
  </div>
{/if}
{#if verdictTarget}
  <div class="modal-backdrop" role="presentation">
    <div
      class="modal-dialog"
      role="dialog"
      aria-modal="true"
      aria-label="Analyst Verdict"
    >
      <h2>Analyst Verdict</h2>
      <p>Assessment: {verdictTarget.assessment_id}</p>
      <form onsubmit={saveVerdict} class="form-stack">
        <label class="label"
          >Attack Outcome<select bind:value={verdictSuccess}
            ><option value="success">Successful attack</option><option
              value="failure">Unsuccessful attack</option
            ><option value="undetermined">Undetermined</option></select
          ></label
        >
        <label class="label"
          >Severity<select bind:value={verdictSeverity}
            ><option value="unassigned">Not assigned</option><option
              value="critical">Critical</option
            ><option value="high">High</option><option value="medium"
              >Medium</option
            ><option value="low">Low</option><option value="informational"
              >Informational</option
            ></select
          ></label
        >
        {#if verdictError}<p class="notice error">{verdictError}</p>{/if}
        <div class="modal-footer">
          <button
            type="button"
            class="btn"
            onclick={() => {
              verdictTarget = null;
            }}>Cancel</button
          ><button class="btn primary" disabled={savingVerdict}>Save Analyst Verdict</button
          >
        </div>
      </form>
    </div>
  </div>
{/if}
