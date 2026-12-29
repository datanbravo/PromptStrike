<script>
  import { untrack } from 'svelte';
  import { getGarakResults, activeGarakStatus } from '../api/garak.js';
  import { executionEvidencePartial } from '../api/runStatus.js';
  import GarakFindings from './GarakFindings.svelte';
  import GarakDetectorScores from './GarakDetectorScores.svelte';

  let { projectId, scan } = $props();
  let snapshot = $state(null);
  let error = $state('');
  let loading = $state(false);
  let offset = $state(0);
  let controller;
  let requestVersion = 0;
  const active = $derived(activeGarakStatus(scan?.status));
  const statusPartial = $derived(executionEvidencePartial(scan));
  const snapshotKey = $derived(`${projectId}:${scan?.scan_id}:${scan?.results?.revision}:${scan?.status}:${!!scan?.restored}`);

  async function load(nextOffset = 0) {
    controller?.abort();
    controller = new AbortController();
    const version = ++requestVersion;
    loading = true;
    error = '';
    try {
      const result = await getGarakResults(projectId, scan.scan_id,
        { offset: nextOffset, revision: nextOffset ? snapshot?.snapshot?.revision : undefined }, controller.signal);
      if (version !== requestVersion) return;
      snapshot = result;
      offset = result.page?.offset ?? nextOffset;
    } catch (e) {
      if (version !== requestVersion || e.name === 'AbortError') return;
      if (e.status === 409 && e.details?.detail?.code === 'snapshot_changed') {
        await load(0);
        return;
      }
      error = e.status === 404
        ? 'Live scan evidence is unavailable. Previously saved assessments may still be in Results.'
        : `Evidence update unavailable: ${e.message}`;
    } finally {
      if (version === requestVersion) loading = false;
    }
  }

  $effect(() => {
    snapshotKey;
    untrack(() => {
      if (scan?.scan_id && !scan.restored && scan.status !== 'unavailable') load(0);
    });
    return () => { requestVersion += 1; controller?.abort(); };
  });
</script>

<section aria-label="Garak captured evidence" class="evidence">
  {#if scan?.restored || scan?.status === 'unavailable'}
    <h3>Captured evidence</h3>
    <p class="hint">Live evidence history is unavailable after restart. Open Results for saved evidence.</p>
  {:else}
    <GarakFindings summary={snapshot?.summary ?? scan?.summary}
      partial={scan?.partial ?? snapshot?.execution?.partial ?? statusPartial}
      showCompleteness={statusPartial !== true}
      {active} version={snapshot?.identity?.tool_version} />
    <h3>Captured evidence</h3>
    {#if snapshot}<p class="hint" role="status">Evidence items available: {snapshot.snapshot?.evidence_count ?? 0}</p>
    {:else if loading}<p class="hint" role="status">Loading evidence…</p>{/if}
    {#if error}
      <p class="notice error" role="alert">{error}</p>
      <button type="button" class="btn small" onclick={() => load(0)} disabled={loading}>Retry evidence update</button>
    {/if}
    {#if snapshot?.evidence?.length}
      {#each snapshot.evidence as item, index (item.id)}
        <details class="evidence-item">
          <summary>Evidence {offset + index + 1} · <span class="mono">{item.probe ?? 'Probe not reported'}</span> · Response {item.output_index == null ? 'pending' : item.output_index + 1}</summary>
          <dl class="dl-grid">
            <div class="wide"><dt>Garak attempt ID</dt><dd class="mono">{item.attempt_id ?? 'Not recorded'}</dd></div>
            <div class="wide"><dt>Exact prompt</dt><dd class="pre-box">{item.utilized_prompt == null ? 'Prompt not recorded yet' : item.utilized_prompt === '' ? '(empty prompt)' : item.utilized_prompt}</dd></div>
            <div class="wide"><dt>Model response</dt><dd class="pre-box">{item.generated_response == null ? 'Response not recorded yet' : item.generated_response === '' ? '(empty response)' : item.generated_response}</dd></div>
          </dl>
          <GarakDetectorScores scores={item.detector_scores} version={snapshot?.identity?.tool_version} {active} />
        </details>
      {/each}
      {#if snapshot.page && (offset > 0 || snapshot.page.next_offset != null)}
        <nav aria-label="Evidence pages" class="actions">
          <button type="button" class="btn small" disabled={loading || offset === 0} onclick={() => load(Math.max(0, offset - snapshot.page.limit))}>Previous evidence</button>
          <span class="hint">{offset + 1}–{offset + snapshot.evidence.length} of {snapshot.page.total}</span>
          <button type="button" class="btn small" disabled={loading || snapshot.page.next_offset == null} onclick={() => load(snapshot.page.next_offset)}>Next evidence</button>
        </nav>
      {/if}
    {:else if !loading && !error}
      <p class="hint">{active ? 'Waiting for Garak to record prompt and response evidence.' : 'No prompt or response evidence was recorded.'}</p>
    {/if}
  {/if}
</section>

<style>
  .evidence { min-width: 0; }
  .evidence > h3 { margin: 12px 0 6px; font-size: 13px; }
  details { border-top: 1px solid var(--border); padding: 10px 0; }
  summary { cursor: pointer; overflow-wrap: anywhere; }
  .dl-grid { margin-top: 10px; }
</style>
