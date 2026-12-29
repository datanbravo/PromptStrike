<script>
  import { resolve } from '$app/paths';
  import { executionEvidencePartial } from '../api/runStatus.js';
  let { projectId, scan, onretry, onrefresh = null } = $props();
  let token = $state('');
  let busy = $state(false);
  let error = $state('');
  const publication = $derived(scan?.publication);
  const skippedCount = $derived(publication?.skipped_count ?? 0);
  const identity = $derived(`${projectId}:${scan?.scan_id}`);
  const labels = { not_ready: 'Waiting for execution', pending: 'Waiting to save',
    publishing: 'Saving', saved: 'Saved', failed: 'Save failed', no_evidence: 'No evidence to save' };
  const tones = { pending: 'active', publishing: 'active', saved: 'saved', failed: 'failed' };

  // Credentials are transient and never enter browser drafts or scan settings.
  $effect(() => { identity; token = ''; error = ''; });

  async function retry() {
    if (busy || !token.trim()) return;
    busy = true;
    error = '';
    try { await onretry(token.trim()); }
    catch (e) { error = e.message; }
    finally { token = ''; busy = false; }
  }
</script>

<section aria-label="Garak result publication" class="publication">
  <div class="save-heading">
    <div class="save-summary">
      <h3>Saved to Results</h3>
      {#if publication?.eligible_count > 0}
        <span class="hint">{publication.saved_count} of {publication.eligible_count} evidence rows saved</span>
      {/if}
    </div>
    <span class="status {tones[publication?.state] ?? ''}" role="status">
      {labels[publication?.state] ?? 'Save status unavailable'}
    </span>
  </div>
  {#if executionEvidencePartial(scan) === true}<p class="partial">Scan evidence is incomplete.</p>{/if}
  {#if skippedCount > 0}
    <p class="hint">
      {skippedCount === 1
        ? '1 captured row was omitted from Results because its prompt was blank or missing.'
        : `${skippedCount} captured rows were omitted from Results because their prompts were blank or missing.`}
    </p>
  {/if}
  {#if publication?.error}<p class="notice error">{publication.error.message}</p>{/if}
  {#if publication?.saved_count > 0}
    <p><a class="text-link" href={resolve('/projects/[id]/results', { id: String(projectId) })}>View saved results</a></p>
    <details><summary>Saved assessment IDs</summary><ul>{#each publication.assessment_ids as assessmentId (assessmentId)}<li class="mono">{assessmentId}</li>{/each}</ul></details>
  {/if}
  {#if publication?.state === 'failed' && publication.retryable}
    <p class="hint">Retry saving the captured evidence without running Garak again.</p>
    <label class="label">Operator token
      <input type="password" bind:value={token} autocomplete="off" disabled={busy} />
    </label>
    <button type="button" class="btn small" onclick={retry} disabled={busy || !token.trim()}>{busy ? 'Saving…' : 'Retry saving results'}</button>
  {/if}
  {#if error}<p class="notice error" role="alert">{error}</p>{/if}
  {#if onrefresh}<button type="button" class="btn small" onclick={onrefresh} disabled={busy}>Refresh save status</button>{/if}
</section>

<style>
  .publication { border-top: 1px solid var(--border); margin-top: 14px; padding-top: 10px; }
  .save-heading { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px; }
  .save-summary { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 10px; }
  .save-heading h3 { margin: 0; font-size: 13px; }
  .publication p { margin: 6px 0; }
  .publication details { margin-top: 6px; }
  .publication summary { cursor: pointer; }
  .status.active { color: color-mix(in srgb, var(--accent) 72%, var(--text)); }
  .status.saved { color: color-mix(in srgb, var(--good) 72%, var(--text)); }
  .status.failed { color: color-mix(in srgb, var(--danger) 72%, var(--text)); }
  .partial { color: color-mix(in srgb, var(--warn) 72%, var(--text)); font-weight: 650; }
</style>
