<script>
  // Preserve the existing component interface so integrations can be connected
  // without exposing internal task assignments to the analyst.
  let { team, title = '', detail = '', endpoint = '' } = $props();
  const feature = $derived(/garak/i.test(title) ? 'Garak execution' :
    /promptfoo/i.test(title) ? 'Promptfoo execution' :
    /pyrit/i.test(title) ? 'PyRIT execution' :
    /prompt/i.test(title) ? 'Assessment execution' :
    /connection/i.test(title) ? 'Connection testing' :
    /histor/i.test(title) ? 'Assessment history' : 'This feature');
</script>
<div class="notice warning integration" role="status">
  <strong>{feature} is currently unavailable.</strong>
  <span>It will be available after the required service is connected.</span>
</div>
<style>
  .integration{display:flex;flex-direction:column;gap:5px;margin:0}
  .integration strong{font-size:12px}
  .integration span{color:var(--muted);font-size:12px}
</style>
