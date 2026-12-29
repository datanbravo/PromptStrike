<script>
  import { responseScores, detectorDescription } from './garakFindings.js';
  let { scores = null, version = null, active = false } = $props();
  const rows = $derived(responseScores(scores));
</script>

<section aria-label="Detector scores for this response" class="scores">
  <h4>Detector scores for this response</h4>
  {#if rows.length}
    <dl>{#each rows as row (row.detector)}
      <div><dt class="mono">{row.detector}</dt><dd>{row.score}{#if row.invalid} (invalid score metadata){/if}</dd></div>
    {/each}</dl>
  {:else}<p class="hint">{active ? 'Scores pending or not recorded yet.' : 'No detector scores were recorded for this response.'}</p>{/if}
  <p class="hint">Raw detector scores are not confidence or severity. Aggregate scan outcomes are not assigned to individual responses.</p>
  {#if rows.length}<details><summary>Score interpretation</summary>
    {#if version === '0.17.0'}<p class="hint">Garak's score convention uses 0 for no hit and 1 for a hit. Intermediate values need the detector's interpretation; no per-response pass/fail is inferred here.</p>{/if}
    {#each rows as row (row.detector)}<p class="hint"><span class="mono">{row.detector}</span>: {detectorDescription(row.detector, version)}</p>{/each}
  </details>{/if}
</section>

<style>
  .scores { min-width: 0; }
  dt { overflow-wrap: anywhere; }
  dd { margin: 4px 0 10px; }
  summary { cursor: pointer; }
</style>
