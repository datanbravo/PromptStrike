<script>
  let { chart } = $props();
</script>

<figure aria-label={chart.title}>
  <figcaption>{chart.title}</figcaption>
  {#if chart.total > 0}
    <div class="pie-content">
      <svg viewBox="0 0 100 100" width="136" height="136" aria-hidden="true">
        {#each chart.slices as slice (slice.label)}
          {#if slice.path}<path fill={slice.color} d={slice.path} />{/if}
        {/each}
      </svg>
      <ul>
        {#each chart.slices as slice (slice.label)}
          <li>
            <span class="swatch" style:background-color={slice.color} aria-hidden="true"></span>
            {slice.label}: <strong>{slice.count}</strong>
          </li>
        {/each}
      </ul>
    </div>
  {:else}
    <p>No data to chart.</p>
  {/if}
</figure>

<style>
  figure { margin: 16px 0; break-inside: avoid; print-color-adjust: exact; }
  figcaption { font-weight: 700; margin-bottom: 8px; overflow-wrap: anywhere; }
  .pie-content { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 20px; }
  svg { display: block; max-width: 100%; }
  ul { list-style: none; margin: 0; padding: 0; }
  li { margin: 4px 0; }
  .swatch {
    display: inline-block;
    width: 0.75em;
    height: 0.75em;
    border-radius: 50%;
    margin-right: 0.35em;
  }
</style>
