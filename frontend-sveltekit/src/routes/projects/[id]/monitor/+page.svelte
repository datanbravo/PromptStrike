<script>
  import { onMount } from "svelte";
  import { page } from "$app/state";
  import { resolve } from "$app/paths";
  import { capabilities } from "../../../../lib/api/capabilities.js";
  import { getProject } from "../../../../lib/api/projects.js";
  import { readProjectActivity, canReadGarakActivity, canCancelGarakActivity, cancelActivity } from "../../../../lib/api/activeActivity.js";
  import { compactError, dateLabel } from "../../../../lib/util.js";
  const id = $derived(String(page.params.id));
  let project = $state(null),
    caps = $state(null),
    attacks = $state([]),
    selected = $state(""),
    error = $state(""),
    loading = $state(true),
    pending = $state(false),
    killTarget = $state(null);
  let lastUpdated = $state(null);
  let limited = $state(false);
  let alive = false;
  const active = $derived(attacks);
  const current = $derived(attacks.find(a => a.scan_id === selected));
  const canRead = $derived(canReadGarakActivity(caps));
  const canPause = false;
  const canKill = $derived(canCancelGarakActivity(caps));
  async function reload() {
    if (!alive || !canRead || pending) return;
    pending = true;
    try {
      const value = await readProjectActivity(id, caps);
      if (!alive) return;
      attacks = value.runs;
      limited = value.limited;
      lastUpdated = new Date().toISOString();
      if (!attacks.some(a => a.scan_id === selected)) selected = attacks[0]?.scan_id || "";
      error = "";
    } catch (e) {
      if (!alive) return;
      attacks = [];
      error = compactError(e);
    } finally {
      pending = false;
      loading = false;
    }
  }
  onMount(() => {
    alive = true;
    (async () => {
      try {
        project = await getProject(id);
        caps = await capabilities();
        if (alive && canRead) await reload();
      } catch (e) {
        error = compactError(e);
      } finally {
        loading = false;
      }
    })();
    const timer = setInterval(() => {
      if (alive && !document.hidden) reload();
    }, 9000);
    return () => { alive = false; clearInterval(timer); };
  });
  async function killScan() {
    const item = killTarget;
    if (!item || pending || !canKill || item.project_id !== id) return;
    pending = true;
    error = "";
    try {
      await cancelActivity(id, item, caps);
      killTarget = null;
      pending = false;
      await reload();
    } catch (e) {
      killTarget = null;
      error = compactError(e);
    } finally {
      pending = false;
    }
  }
</script>

<svelte:head><title>Active Attack Monitoring | PromptStrike</title></svelte:head
>
<header class="page-head">
  <div>
    <div class="eyebrow">Execution Overview</div>
    <h1>Active Attack Monitoring</h1>
    <p>
      Project: {project?.project_name || "Loading"} · Live Garak execution information
    </p>
  </div>
  <div class="actions">
    <button class="btn" type="button" disabled={loading || pending || !canRead} onclick={reload}>
      {pending ? 'Refreshing…' : 'Refresh Status'}
    </button>
    <a class="btn" href={resolve("/projects/[id]/attacks", { id })}>Attack Configuration</a>
  </div>
</header>
{#if lastUpdated}<p class="hint" role="status">Last updated {dateLabel(lastUpdated)} · Auto-refreshes every 9 seconds while this tab is visible.</p>{/if}
{#if error}<div class="notice error" role="alert">{error}</div>{/if}
{#if !canRead && !loading}<div class="notice warning">
    Live Garak monitoring is unavailable on this server.
  </div>{/if}
<p class="hint">This screen shows queued and running Garak scans for the selected project. Other tools must be monitored in Attack Configuration. Pause and Kill All are not supported.</p>
{#if limited}<p class="hint">Only the latest 100 Garak scan records were checked; older activity may not be shown.</p>{/if}
<div class="srs-sidebar">
  <section class="panel">
    <div class="panel-head">
      <h2>{current?.attack_name || "Active Attack"}</h2>
      <span class="status"
        >{current?.cancel_requested ? "Cancellation requested" : current?.status || "Unavailable"}</span
      >
    </div>
    <div class="panel-content">
      <p class="hint">Project: {project?.project_name || "—"}</p>
      {#if current}
        <dl class="dl-grid">
          <div>
            <dt>Attack Name</dt>
            <dd>{current.attack_name || "Unnamed"}</dd>
          </div>
          <div>
            <dt>Target LLM</dt>
            <dd>{project?.llms?.find(l => String(l.llm_id) === String(current.target_llm_id))?.name || current.target_llm_id || "Not reported"}</dd>
          </div>
          <div>
            <dt>Created</dt>
            <dd>{dateLabel(current.created_at)}</dd>
          </div>
          <div>
            <dt>Execution</dt>
            <dd>
              {current.cancel_requested ? "Cancellation requested" : current.status || "Not reported"}
            </dd>
          </div>
        </dl>
        {#if Number.isFinite(current.progress_percent)}<p class="hint">
            Progress: {current.progress_percent}%
          </p>
          <div
            class="progress-track"
            role="progressbar"
            aria-valuenow={current.progress_percent}
            aria-valuemin="0"
            aria-valuemax="100"
          >
            <div
              class="progress-fill"
              style:width={`${Math.max(0, Math.min(100, current.progress_percent))}%`}
            ></div>
          </div>
        {:else}<p class="hint">
            Progress information is not available for this assessment.
          </p>{/if}
        <div class="srs-actions" style="margin-top:12px">
          <button
            class="btn"
            disabled={!canPause}>Pause</button
          >
          <button
            class="btn danger"
            disabled={!canKill || pending || current.cancel_requested}
            onclick={() => (killTarget = current)}>Kill</button
          >
        </div>
        <div class="divider"></div>
        <h3>Live Execution Logs</h3>
        <div class="pre-box">
          Live execution logs are not exposed by this API.
          {#if Number.isInteger(current.completed_probes) && Number.isInteger(current.total_probes)}
            Completed probes: {current.completed_probes} of {current.total_probes}.
          {/if}
        </div>
      {:else}<div class="empty">
          {loading ? "Loading attack data..." : error || !canRead ? "Activity status unavailable." : limited ? "No active Garak scans in the latest 100 records." : "No active Garak scans reported in this project."}
        </div>{/if}
    </div>
  </section>
  <aside class="panel">
    <div class="panel-head">
      <h2>All Active Attacks</h2>
      <small class="hint">{error || !canRead || loading ? "Unavailable" : `${active.length} shown`}</small>
    </div>
    <div class="panel-content srs-activity-list">
      {#if active.length}{#each active as attack (attack.scan_id)}
          <button
            class="btn"
            class:primary={selected === attack.scan_id}
            onclick={() => (selected = attack.scan_id)}
          >
            {attack.attack_name || attack.attack_id} · {attack.cancel_requested ? "Cancellation requested" : attack.status}
          </button>
        {/each}{:else}<p class="hint">{error || !canRead || loading ? "Activity status unavailable." : limited ? "No active Garak scans in the latest 100 records." : "No active Garak scans reported."}</p>{/if}
      <p class="hint">Only activity for the selected project is shown.</p>
    </div>
  </aside>
</div>
{#if killTarget}<div class="modal-backdrop" role="presentation">
    <div
      class="modal-dialog"
      role="dialog"
      aria-modal="true"
      aria-label="Confirm Kill Attack"
    >
      <h2>Confirm Kill Attack</h2>
      <dl class="dl-grid">
        <div>
          <dt>Attack Name</dt>
          <dd>{killTarget.attack_name || killTarget.attack_id}</dd>
        </div>
        <div>
          <dt>Project</dt>
          <dd>{project?.project_name}</dd>
        </div>
        <div><dt>Scan ID</dt><dd>{killTarget.scan_id}</dd></div>
      </dl>
      <div class="modal-footer">
        <button class="btn" disabled={pending} onclick={() => (killTarget = null)}>Cancel</button
        ><button
          class="btn danger"
          disabled={pending}
          onclick={killScan}>Kill Attack</button
        >
      </div>
    </div>
  </div>{/if}