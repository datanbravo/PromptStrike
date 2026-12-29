<script>
  import { onMount } from "svelte";

  let { labels = [], values = [], colors = [], ariaLabel = "Pie chart" } = $props();
  let canvas = $state();
  let Chart = $state();
  onMount(async () => {
    ({ Chart } = await import("chart.js/auto"));
  });

  $effect(() => {
    if (!Chart || !canvas || !labels.length) return;
    const chart = new Chart(canvas, {
      type: "pie",
      data: { labels: [...labels], datasets: [{ data: [...values], backgroundColor: [...colors], borderColor: "var(--panel)", borderWidth: 3 }] },
      options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { position: "bottom", labels: { color: "#d7e2f2", padding: 16, usePointStyle: true } } } },
    });
    return () => chart.destroy();
  });
</script>

<div class="pie-chart" aria-label={ariaLabel} role="img">
  {#if labels.length}<canvas bind:this={canvas}></canvas>{:else}<p class="hint">No classified data available.</p>{/if}
</div>

<style>
  .pie-chart { min-height: 260px; height: 280px; position: relative; display: grid; place-items: center; }
  canvas { max-height: 280px; }
</style>
