<script>
  import { onMount } from 'svelte';
  import { listAssessmentResults } from '../api/results.js';
  import { listAttacks } from '../api/attacks.js';
  import { capabilities } from '../api/capabilities.js';
  import { compactError, dateLabel } from '../util.js';
  // Saved assessments report their tool in tool_result; manual runs are Custom Attacks.
  const methodLabel = (item) => {
    const configured = item.execution_tool || item.configuration?.method;
    if (configured) return configured;
    const tool = item.tool_result?.tool;
    if (!tool) return 'Method not reported';
    return String(tool).toLowerCase() === 'manual' ? 'custom' : String(tool);
  };
  import IntegrationNotice from './IntegrationNotice.svelte';

  let { projectId, refreshMs = 10000 } = $props();
  let caps = $state(null);
  let loading = $state(true);
  let items = $state([]);
  let error = $state('');
  let selected = $state('');
  let lastUpdate = $state('');
  let pending = false;

  const hasLive = $derived(items.some((item) =>
    ['queued','running','starting','in_progress','paused'].includes(
      String(item.execution_status || item.status || '').toLowerCase()
    )
  ));

  async function load() {
    if (!projectId || !(caps?.resultsApi || caps?.attackRead) || pending) return;
    pending = true;
    try {
      const response = caps?.resultsApi ? await listAssessmentResults(projectId) : await listAttacks(projectId);
      const rows = Array.isArray(response) ? response : response?.attacks ?? [];
      items = rows.map((item) => {
        const timestamp = Date.parse(item.assessed_at || item.created_at || '');
        return { item, timestamp: Number.isFinite(timestamp) ? timestamp : -Infinity };
      }).sort((a, b) => a.timestamp === b.timestamp ? 0 : b.timestamp - a.timestamp)
        .map(({ item }) => item);
      error = '';
      lastUpdate = new Date().toLocaleTimeString();
    } catch (e) { error = compactError(e); }
    finally { pending = false; loading = false; }
  }

  onMount(() => {
    let alive = true;
    (async () => {
      try {
        const result = await capabilities();
        if (!alive) return;
        caps = result;
        if (result.resultsApi || result.attackRead) await load();
      } finally { if (alive) loading = false; }
    })();
    const interval = setInterval(() => {
      if (alive && !document.hidden) load();
    }, refreshMs);
    return () => { alive = false; clearInterval(interval); };
  });
</script>
<section class="panel" id="execution">
  <header class="panel-head">
    <h2>Execution and Assessment History</h2>
    <span class="hint">
      {caps?.resultsApi || caps?.attackRead ? `${items.length} recorded` : 'Currently unavailable'}
      {#if lastUpdate} · Updated {lastUpdate}{/if}
    </span>
  </header>
  <div class="panel-content">
    {#if loading}<p class="hint" role="status">Loading assessment activity...</p>
    {:else if !(caps?.resultsApi || caps?.attackRead)}
      <IntegrationNotice team="Team 10" title="connect assessment history" detail="Return project-linked attack IDs, method, target LLM ID, execution status, actual progress and timestamps." endpoint={'GET /api/projects/{project_id}/attacks'} />
    {:else if error}<p class="notice error" role="alert">{error}</p>
    {:else if !items.length}
      <div class="empty"><strong>No recorded assessments</strong><p>Recorded assessments will appear here when available.</p></div>
    {:else}
      <div class="activity-list">
        {#each items as item, i (item.assessment_id || item.attack_id || i)}
          {@const garak = item.tool_result?.tool === 'garak'}
          {@const pyrit = item.tool_result?.tool === 'pyrit' && item.tool_result?.input_mode === 'pyrit_execution'}
          {@const pyritAttack = item.tool_result?.tool === 'pyrit' && ['pyrit_attack', 'scenario_dataset'].includes(item.tool_result?.input_mode)}
          {@const pyritProgress = item.tool_result?.progress}
          {@const terminalGarak = garak && ['completed', 'failed', 'timed_out', 'cancelled'].includes(item.execution_status)}
          <article class="activity-row">
            <div class="activity-top">
              <div class="row-main">
                <strong>{item.attack_name || (garak ? 'Garak assessment' : item.assessment_id ? 'Recorded assessment' : 'Configured attack')}</strong>
                <small>{dateLabel(item.assessed_at || item.created_at)} · {garak ? 'GARAK' : methodLabel(item)}</small>
              </div>
              <span class="status">{item.execution_status || item.status || 'Status not supplied'}</span>
            </div>
            {#if terminalGarak}
              <p class="hint">Execution ended; evidence is saved in Results.{#if item.tool_result.partial === true} Evidence is partial.{/if}</p>
            {:else if pyrit}
              <p class="hint">PyRIT attacks: {pyritProgress?.completed ?? 0}/{pyritProgress?.total ?? '—'}</p>
              {#if pyritProgress?.total}
                <div class="progress-track" role="progressbar" aria-valuemin="0" aria-valuemax={pyritProgress.total} aria-valuenow={pyritProgress.completed ?? 0}>
                  <div class="progress-fill" style:width={`${Math.min(100, ((pyritProgress.completed ?? 0) / pyritProgress.total) * 100)}%`}></div>
                </div>
              {/if}
            {:else if pyritAttack}
              <p class="hint">Native PyRIT result: {item.tool_result.outcome || 'undetermined'} · Score: {item.tool_result.score ?? 'Not reported'}</p>
            {:else if typeof item.progress_percent === 'number' && Number.isFinite(item.progress_percent)}
              <p class="hint">Backend-reported progress: {item.progress_percent}%</p>
              <div class="progress-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.max(0,Math.min(100,item.progress_percent))}>
                <div class="progress-fill" style:width={`${Math.max(0,Math.min(100,item.progress_percent))}%`}></div>
              </div>
            {:else}<p class="hint">Progress has not been reported.</p>{/if}
            <button type="button" class="btn small" onclick={() => selected = selected === String(item.assessment_id || item.attack_id) ? '' : String(item.assessment_id || item.attack_id)}>
              {selected === String(item.assessment_id || item.attack_id) ? 'Hide details' : 'Inspect assessment'}
            </button>
            {#if selected === String(item.assessment_id || item.attack_id)}
              <dl class="dl-grid" style="margin-top:9px">
                <div><dt>{garak ? 'Assessment ID' : 'Record ID'}</dt><dd class="mono">{item.assessment_id || item.attack_id || 'Not supplied'}</dd></div>
                {#if garak}
                  <div><dt>Garak scan ID</dt><dd class="mono">{item.tool_result.scan_id ?? 'Not retained'}</dd></div>
                  <div><dt>Probe</dt><dd class="mono">{item.tool_result.probe ?? 'Not retained'}</dd></div>
                {/if}
                <div><dt>Target deployment</dt><dd class="mono">{item.llm_id || item.configuration?.target_llm_id || 'Not supplied'}</dd></div>
                <div class="wide"><dt>Prompt/configuration</dt><dd class="pre-box">{item.utilized_prompt || item.prompt_input || 'Not supplied'}</dd></div>
                {#if item.assessment_id}
                  <div class="wide"><dt>Model response</dt><dd class="pre-box">{terminalGarak && item.assessment_output === '' ? '(empty response)' : item.assessment_output ?? (terminalGarak ? 'No response recorded' : 'No response recorded yet')}</dd></div>
                  <div><dt>Analyst verdict</dt><dd>{item.attack_success === true ? 'Successful' : item.attack_success === false ? 'Unsuccessful' : 'Not reviewed'}</dd></div>
                  {#if pyritAttack}
                    <div><dt>PyRIT scenario</dt><dd>{item.tool_result.scenario || 'Not reported'}</dd></div>
                    <div><dt>PyRIT technique</dt><dd>{item.tool_result.technique || 'Not reported'}</dd></div>
                    <div><dt>Native score</dt><dd>{item.tool_result.score ?? 'Not reported'}</dd></div>
                  {/if}
                {/if}
              </dl>
            {/if}
          </article>
        {/each}
      </div>
    {/if}
    {#if !caps?.attackRead}
      <p class="hint" style="margin:9px 0 0">Pause and stop controls are unavailable in this version.</p>
    {/if}
  </div>
</section>
<style>
  .activity-list{display:grid;gap:8px;max-height:490px;overflow-y:auto}
  .activity-row{padding:12px;background:var(--well);border:1px solid var(--border);border-radius:9px}
  .activity-row .btn{margin-top:6px}
  .activity-top{display:flex;align-items:flex-start;gap:12px;justify-content:space-between}
  .activity-row p{margin:7px 0}
</style>
