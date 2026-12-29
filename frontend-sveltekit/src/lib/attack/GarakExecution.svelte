<script>
  import { tick } from 'svelte';
  import { activeGarakStatus } from '../api/garak.js';
  import Modal from '../components/Modal.svelte';
  import { dateLabel } from '../util.js';
  import GarakLiveEvidence from './GarakLiveEvidence.svelte';
  import GarakPublication from './GarakPublication.svelte';

  let { projectId, scan, targetModel, onrefresh, oncancel, onretry, errorAnnounced = false } = $props();
  let confirmingScan = $state(null);
  let canceling = $state(false);
  let cancelButton = $state(null);
  const active = $derived(activeGarakStatus(scan.status));
  const scanKey = $derived(`${projectId}:${scan.scan_id}`);
  const canCancel = $derived(active && !scan.cancel_requested && !canceling);
  const showCancelDialog = $derived(canCancel && confirmingScan === scanKey);
  const config = $derived(scan.configuration);
  const progress = $derived(scan.progress);
  const attempts = $derived(progress?.attempts);
  const evaluations = $derived(progress?.evaluations);
  const hasAttempts = $derived(Number.isSafeInteger(attempts) && attempts >= 0);
  const hasEvaluations = $derived(Number.isSafeInteger(evaluations) && evaluations >= 0);
  const hasProbeCount = $derived(Number.isSafeInteger(progress?.total_probes) && progress.total_probes > 0 &&
    Number.isSafeInteger(progress.completed_probes) && progress.completed_probes >= 0 &&
    progress.completed_probes <= progress.total_probes);
  const hasProbeProgress = $derived(hasProbeCount && Number.isFinite(progress.percent));
  const hasCounts = $derived(hasAttempts || hasEvaluations || hasProbeCount);
  const progressDescription = $derived([
    active && 'garak-activity', hasCounts && 'garak-counts'
  ].filter(Boolean).join(' '));
  const updatedAt = $derived(scan.updated_at ?? scan.finished_at ?? scan.started_at ?? scan.created_at);
  const logs = $derived(Array.isArray(scan.logs) ? scan.logs.slice(-30) : []);

  $effect(() => {
    if (!showCancelDialog) confirmingScan = null;
  });

  async function dismissCancellation() {
    const button = cancelButton;
    confirmingScan = null;
    await tick();
    button?.focus();
  }

  async function confirmCancellation() {
    if (!showCancelDialog) return;
    confirmingScan = null;
    canceling = true;
    try { await oncancel(); }
    finally { canceling = false; }
  }
</script>

<dl class="dl-grid scan-overview">
  <div><dt>Target model</dt><dd>{targetModel ?? 'Unavailable'}</dd></div>
  <div><dt>Method</dt><dd>Garak</dd></div>
</dl>

{#if active || hasProbeProgress}
  <div class="scan-activity">
    <div class="progress-track" role="progressbar" aria-label="Garak scan progress"
      aria-describedby={progressDescription} aria-valuemin="0" aria-valuemax="100"
      aria-valuenow={hasProbeProgress ? progress.percent : undefined}>
      <div class="progress-fill" class:indeterminate={!hasProbeProgress}
        class:moving={!hasProbeProgress && scan.status === 'running' && !scan.cancel_requested}
        style:width={hasProbeProgress ? `${progress.percent}%` : undefined} aria-hidden="true"></div>
    </div>
    {#if active}
      <p class="hint" id="garak-activity">
        {#if scan.cancel_requested}Waiting for Garak to stop.
        {:else if scan.status === 'queued'}Waiting for Garak to start.
        {:else if !hasProbeProgress}Waiting for the first probe to finish.
        {:else if progress.percent === 100}Preparing the report.
        {:else}Progress updates as each probe finishes.{/if}
      </p>
    {/if}
    {#if hasCounts}
      <p class="scan-counts" id="garak-counts">
        {#if hasProbeCount}
          <span><strong>{progress.completed_probes} of {progress.total_probes}</strong> {progress.total_probes === 1 ? 'probe' : 'probes'} evaluated · <strong>{hasProbeProgress ? progress.percent : 0}%</strong></span>
        {/if}
        {#if hasAttempts}<span><strong>{attempts}</strong> {attempts === 1 ? 'attempt' : 'attempts'}</span>{/if}
        {#if hasEvaluations}<span><strong>{evaluations}</strong> detector {evaluations === 1 ? 'evaluation' : 'evaluations'}</span>{/if}
      </p>
    {/if}
  </div>
{/if}

<div class="actions scan-actions">
  {#if active}
    <button type="button" class="btn small danger" bind:this={cancelButton}
      onclick={() => (confirmingScan = scanKey)} disabled={!canCancel}>Cancel scan</button>
  {/if}
  <button type="button" class="btn small" onclick={onrefresh} disabled={!scan.scan_id}>Refresh scan</button>
</div>

{#if showCancelDialog}
  <Modal title="Cancel Garak scan?" small onClose={dismissCancellation}>
    <p>Stopping the scan may leave partial evidence.</p>
    {#snippet footer()}
      <button type="button" class="btn" onclick={dismissCancellation}>Keep running</button>
      <button type="button" class="btn danger" onclick={confirmCancellation}>Confirm cancellation</button>
    {/snippet}
  </Modal>
{/if}

{#if scan.error}
  <p class="notice error" role={errorAnnounced ? undefined : 'alert'}>
    {typeof scan.error === 'string' ? scan.error : scan.error.message ?? scan.error.code}
  </p>
{/if}

<GarakPublication {projectId} {scan} {onretry} />
{#key `${projectId}:${scan.scan_id}`}
  <GarakLiveEvidence {projectId} {scan} />
{/key}

{#if scan.scan_id || config || logs.length}
  <details class="scan-details">
    <summary>Scan details</summary>
    <dl class="dl-grid">
      {#if scan.scan_id}<div class="wide"><dt>Scan ID</dt><dd class="mono">{scan.scan_id}</dd></div>{/if}
      {#if scan.status}<div><dt>Server status</dt><dd>{scan.status}</dd></div>{/if}
      {#if updatedAt}<div><dt>Updated</dt><dd>{dateLabel(updatedAt)}</dd></div>{/if}
      {#if config?.profile}<div><dt>Profile</dt><dd>{config.profile}</dd></div>{/if}
      {#if config?.generations != null}<div><dt>Responses per prompt</dt><dd>{config.generations}</dd></div>{/if}
      {#if config?.max_tokens != null}<div><dt>Max tokens</dt><dd>{config.max_tokens}</dd></div>{/if}
      {#if config?.timeout_seconds !== undefined}
        <div><dt>Total deadline</dt><dd>{config.timeout_seconds === null ? 'No total deadline' : `${config.timeout_seconds} seconds`}</dd></div>
      {/if}
      {#if config?.inference?.request_timeout_seconds != null}
        <div><dt>Model request timeout</dt><dd>{config.inference.request_timeout_seconds} seconds</dd></div>
      {/if}
      {#if config?.inference?.generator}<div><dt>Generator</dt><dd class="mono">{config.inference.generator}</dd></div>{/if}
    </dl>
    {#if logs.length}<pre class="pre-box">{logs.join('\n')}</pre>{/if}
  </details>
{/if}

<style>
  .scan-overview { grid-template-columns: minmax(0, 1fr) auto; }
  .scan-overview dd { font-size: 14px; }
  .scan-activity, .scan-actions { margin-top: 12px; }
  .scan-activity p { margin: 6px 0 0; }
  .scan-counts { display: flex; flex-wrap: wrap; column-gap: 14px; font-variant-numeric: tabular-nums; }
  .scan-activity .progress-fill {
    border-radius: inherit;
    background: var(--accent);
  }
  .scan-activity .indeterminate {
    width: 28%;
    transform: translateX(129%);
  }
  .scan-activity .moving { animation: garak-scan 1.8s ease-in-out infinite alternate; }
  @keyframes garak-scan {
    from { transform: translateX(0); }
    to { transform: translateX(257%); }
  }
  @media (prefers-reduced-motion: reduce) { .scan-activity .progress-fill { animation: none; transition: none; } }
  @media (forced-colors: active) {
    .scan-activity .progress-fill { background: Highlight; forced-color-adjust: none; }
  }
  .scan-details { border-top: 1px solid var(--border); margin-top: 14px; padding-top: 10px; }
  .scan-details summary { cursor: pointer; font-weight: 650; }
  .scan-details dl { margin-top: 10px; }
</style>
