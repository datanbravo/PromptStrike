<script>
  import { evaluationSummary, detectorOutcome, detectorHitRate, detectorDescription, garakRelativePerformance } from './garakFindings.js';
  let { summary = null, partial = null, active = false, version = null, error = null,
    warnings = [], label = 'Garak detector findings', showCompleteness = true,
    probeOutcomes = [], showRelativePerformance = false } = $props();
  const outcomeLabels = {
    hit: { label: 'Hit observed', tone: 'warning' },
    'no-hit': { label: 'No hit observed', tone: 'success' },
    unassessed: { label: 'Unassessed', tone: 'muted' }
  };
  const evaluation = $derived(evaluationSummary(summary));
  const messages = $derived([...new Set([
    ...(Array.isArray(summary?.warnings) ? summary.warnings.filter(w => typeof w === 'string') : []),
    ...evaluation.warnings, ...warnings
  ])]);
</script>

<section aria-label={label} class="findings">
  <h3>{label}</h3>
  {#if !active && showCompleteness}
    <p class="hint" class:review={partial === true}>
      {partial === true ? 'Partial scan evidence. Counts reflect the available evaluations.' : partial === false ? 'Complete scan evidence.' : 'Evidence completeness is unknown.'}
    </p>
  {/if}
  {#if probeOutcomes.length}
    <table class="compact-table probe-outcomes" aria-label="Garak probe outcomes">
      <thead><tr><th scope="col">Probe</th><th scope="col">Garak outcome</th><th scope="col">Suggested severity</th></tr></thead>
      <tbody>
        {#each probeOutcomes as { probe, outcome, severity } (probe)}
          {@const status = outcomeLabels[outcome]}
          <tr>
            <th scope="row" class="mono">{probe}</th>
            <td><span class="status {status.tone}">{status.label}</span></td>
            <td class:severity={Boolean(severity)}>{severity ?? (outcome === 'hit' ? 'Unrated' : '—')}</td>
          </tr>
        {/each}
      </tbody>
    </table>
  {/if}
  {#if evaluation.totals?.evaluated > 0}
    <p class="totals">
      {#if !active}<span>Evaluated: <strong>{evaluation.totals.evaluated}</strong></span>{/if}
      <span class:review={evaluation.totals.failed > 0}>
        <strong>{evaluation.totals.failed}</strong> detector {evaluation.totals.failed === 1 ? 'hit' : 'hits'}{active ? ' so far' : ''}
      </span>
    </p>
  {/if}
  {#if evaluation.rows.length}
    <table class="compact-table" class:with-relative={showRelativePerformance} aria-label="Probe and detector evaluations">
      <thead><tr><th scope="col">Probe / Detector</th><th scope="col">Garak result</th><th scope="col">Hit rate</th>
        {#if showRelativePerformance}<th scope="col">Relative performance</th>{/if}
      </tr></thead>
      <tbody>{#each evaluation.rows as row, index (`${row.probe}/${row.detector}/${index}`)}
        <tr>
          <td><span class="mono">{row.probe ?? 'Probe unavailable'}</span><br /><span class="mono hint">{row.detector ?? 'Detector unavailable'}</span></td>
          <td class:review={row.counts?.failed > 0}>{detectorOutcome(row.counts, partial !== false, active)}</td>
          <td class="rate">
            {detectorHitRate(row.counts)}
            {#if row.counts?.evaluated > 0}<small class="hint">{row.counts.failed} of {row.counts.evaluated}</small>{/if}
          </td>
          {#if showRelativePerformance}
            {@const relative = garakRelativePerformance(row)}
            <td class="rate" class:review={relative.prioritize}>
              {relative.label}
              {#if relative.prioritize}<small>Review first</small>{/if}
            </td>
          {/if}
        </tr>
      {/each}</tbody>
    </table>
    {#if showRelativePerformance && evaluation.calibration && evaluation.rows.some(row => row.zScore !== null)}
      {@const { date, modelCount } = evaluation.calibration}
      <p class="hint" title={date}>Calibration {date.split(/[T ]/, 1)[0]} · {modelCount} reference {modelCount === 1 ? 'model' : 'models'}</p>
    {/if}
  {:else}
    <p class="hint">{active ? 'Waiting for probe/detector evaluations.' : 'No probe/detector evaluation breakdown is available.'}</p>
  {/if}
  {#if evaluation.totals?.evaluated > 0 || evaluation.rows.some(row => row.counts?.evaluated > 0)}
    <p class="hint">A detector hit flags a response for analyst review. Hit rate is hits divided by detector evaluations.</p>
  {/if}
  {#if evaluation.rows.length}
    {#if version === '0.17.0' && evaluation.rows.some(row => row.detector === 'any.AnyOutput')}
      <p class="hint">Blank flags any reply. Use it to confirm that the model responded.</p>
    {/if}
    <details>
      <summary>How to interpret these findings</summary>
      <p class="hint">PASS means the detector found no match in the evaluated responses. FAIL means it flagged at least one. A response can count toward multiple detector evaluations. Review the exact response before assigning a verdict or severity.</p>
      {#if showRelativePerformance}
        <p class="hint">A negative Z-score means the model passed less often than the reference group. Compare the same probe, detector, and calibration. Hits below Z −1 are flagged for earlier review.</p>
      {/if}
      {#each evaluation.rows as row, index (`${row.probe}/${row.detector}/${index}`)}
        <p class="hint"><span class="mono">{row.detector ?? 'Detector unavailable'}</span><br />{detectorDescription(row.detector, version)}</p>
      {/each}
    </details>
  {/if}
  {#if error}<p class="notice error">Execution error: {typeof error === 'string' ? error : error.message ?? error.code ?? 'Details not retained'}</p>{/if}
  {#if messages.length}<details><summary>Evidence warnings ({messages.length})</summary><ul>{#each messages as message}<li>{message}</li>{/each}</ul></details>{/if}
</section>

<style>
  .findings { min-width: 0; margin: 14px 0; }
  .findings h3 { margin: 0 0 6px; font-size: 13px; }
  .findings p { margin: 6px 0; }
  .totals { display: flex; flex-wrap: wrap; gap: 4px 14px; }
  .review { color: color-mix(in srgb, var(--warn) 72%, var(--text)); font-weight: 650; }
  table { table-layout: fixed; margin: 8px 0; }
  th, td { vertical-align: top; padding: 8px 5px; overflow-wrap: anywhere; }
  th:first-child { width: 53%; }
  .with-relative th:first-child { width: 40%; }
  .probe-outcomes th:first-child { width: 42%; }
  .probe-outcomes th[scope="row"] { font-weight: 500; text-align: left; }
  .probe-outcomes .status { white-space: normal; }
  .probe-outcomes .status::before { flex: 0 0 7px; }
  .severity { text-transform: capitalize; }
  .rate, .totals { font-variant-numeric: tabular-nums; }
  .rate small { display: block; }
  summary { cursor: pointer; }
</style>
