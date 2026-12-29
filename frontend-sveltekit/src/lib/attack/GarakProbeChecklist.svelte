<script>
  import { tick } from 'svelte';
  import { catalogProbeRows, filterProbeRows, probeReadiness, probeSelectionIssues,
    selectedProbeIds, toggleProbeSelection } from './garakProbes.js';
  let { probes = [], selected = $bindable([]), disabled = false, loading = false,
    unavailable = false, extendedDetectors = true } = $props();
  const uid = $props.id();
  let query = $state('');
  let showSelected = $state(false);
  let searchInput = $state('');
  const rows = $derived(catalogProbeRows(probes, selected));
  const ids = $derived(new Set(selectedProbeIds(selected)));
  const shown = $derived(filterProbeRows(rows, query, showSelected, selected));
  const issues = $derived(probeSelectionIssues(selected, probes, extendedDetectors));

  async function changeProbe(probe, checked) {
    selected = toggleProbeSelection(selected, probe.id, checked);
    if (!checked && (showSelected || probe.missing)) {
      await tick();
      searchInput?.focus();
    }
  }
</script>

<fieldset class="probe-checklist" disabled={disabled || loading || unavailable}>
  <legend>Garak probes</legend>
  {#if loading}<p class="hint" role="status">Loading probe catalog…</p>
  {:else if unavailable}<p class="hint">The probe catalog is unavailable. Reload configuration before choosing probes.</p>{:else}
  <label class="label">Search probes
    <input type="search" bind:this={searchInput} bind:value={query} placeholder="Probe ID or description" />
  </label>
  <div class="probe-controls">
    <span class="hint" role="status" aria-live="polite">{ids.size} selected · {shown.length} shown</span>
    <label class="selected-filter"><input type="checkbox" bind:checked={showSelected} /> Show selected</label>
    <button type="button" class="btn small" onclick={() => selected = []} disabled={disabled || !ids.size}>Clear selection</button>
  </div>
  <p class="hint">Selections stay checked across searches. Runtime checks still apply; scanning does not download missing prerequisites.</p>
  {#if issues.length}
    <div class="selection-issues" role="alert">
      {#each issues.slice(0, 3) as issue}<p>{issue}</p>{/each}
      {#if issues.length > 3}<p>{issues.length - 3} more unavailable selections. Use Show selected to review them.</p>{/if}
    </div>
  {/if}
  <div class="probe-list" role="group" aria-label="Probe choices">
    {#each shown as probe, index (probe.id)}
      {@const status = probeReadiness(probe, extendedDetectors)}
      <div class="probe-choice" class:checked={ids.has(probe.id)}>
        <label class="probe-label">
          <input type="checkbox" aria-label={probe.id} checked={ids.has(probe.id)}
            aria-describedby={`${uid}-${index}-description ${uid}-${index}-readiness`}
            disabled={disabled || (status.blocked && !ids.has(probe.id))}
            onchange={(event) => changeProbe(probe, event.currentTarget.checked)} />
          <span><span class="mono probe-id">{probe.id}</span>
            <span id={`${uid}-${index}-description`} class="description">{probe.description || 'Description not provided.'}</span>
          </span>
        </label>
        <p id={`${uid}-${index}-readiness`} class="hint readiness">{status.compatibility} · {status.blocked ? 'Unavailable' : status.unverified ? 'Prerequisites unverified' : 'Runtime checks apply'}</p>
        {#if status.reason}<p class="hint readiness">{status.reason}{ids.has(probe.id) ? ' Deselect before running.' : ''}</p>{/if}
        {#if probe.active_by_default === false}<p class="hint readiness">Not included in Garak's default selection; explicit selection is allowed when compatible.</p>{/if}
        {#if status.requirements.length}
          <details class="readiness"><summary>Prerequisites ({status.requirements.length})</summary>
            <ul>{#each status.requirements as requirement, index (`${requirement.plugin}/${requirement.name}/${index}`)}
              <li>{requirement.kind ?? 'Prerequisite'}: <span class="mono">{requirement.name ?? 'Name not reported'}</span> — {requirement.label}{!requirement.applies ? ' (extended detector; not used by this profile)' : ''}</li>
            {/each}</ul>
          </details>
        {/if}
      </div>
    {:else}
      <p class="hint empty-probes">{showSelected && !ids.size ? 'No probes selected.' : !rows.length ? 'The server reported no probes.' : 'No probes match this search.'}</p>
    {/each}
  </div>
  {/if}
</fieldset>

<style>
  .probe-checklist { min-width: 0; margin: 12px 0; padding: 12px; border: 1px solid var(--border); border-radius: 8px; }
  legend { padding: 0 4px; font-weight: 600; }
  .probe-controls { display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center; margin-top: 8px; }
  .selected-filter { display: flex; gap: 8px; align-items: center; min-height: 36px; cursor: pointer; }
  input[type='checkbox'] { width: 18px; height: 18px; min-height: 18px; flex: 0 0 18px; accent-color: var(--accent); }
  .probe-list { max-height: 24rem; overflow-y: auto; scrollbar-width: thin; border-top: 1px solid var(--border); }
  .probe-choice { padding: 10px 6px; border-bottom: 1px solid var(--border); }
  .probe-choice.checked { background: var(--well); }
  .probe-label { display: flex; gap: 10px; align-items: flex-start; cursor: pointer; min-height: 44px; }
  .probe-label > span { min-width: 0; }
  .probe-id, .description { display: block; overflow-wrap: anywhere; }
  .description { margin-top: 4px; font-size: 0.9em; }
  .readiness { margin: 6px 0 0 28px; overflow-wrap: anywhere; }
  summary { cursor: pointer; }
  ul { padding-left: 18px; }
  .selection-issues { color: var(--danger); font-size: 0.9em; }
  .selection-issues p { margin: 6px 0; }
  .empty-probes { padding: 12px 6px; }
</style>
