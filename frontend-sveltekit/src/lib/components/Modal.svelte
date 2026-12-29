<script>
  import { onMount } from "svelte";
  import Icon from "./Icon.svelte";
  let {
    title,
    subtitle = "",
    onClose,
    children,
    footer,
    busy = false,
    small = false,
  } = $props();
  let dialog;
  onMount(() => {
    dialog?.showModal();
    return () => dialog?.close();
  });
  function close() {
    if (!busy) onClose?.();
  }
</script>

<dialog
  bind:this={dialog}
  class="modal-dialog"
  style:max-width={small ? "445px" : "690px"}
  oncancel={(event) => {
    if (busy) event.preventDefault();
    else onClose?.();
  }}
  onclick={(event) => {
    if (event.target === dialog) close();
  }}
  aria-label={title}
>
  <header class="modal-header">
    <div>
      <h2>{title}</h2>
      {#if subtitle}<p>{subtitle}</p>{/if}
    </div>
    <button
      type="button"
      class="btn icon-btn ghost"
      aria-label="Close dialog"
      disabled={busy}
      onclick={close}><Icon name="x" /></button
    >
  </header>
  {@render children()}
  {#if footer}<footer class="modal-footer">{@render footer()}</footer>{/if}
</dialog>

<style>
  dialog.modal-dialog {
    position: fixed;
    inset: 0;
    margin: auto;
    max-height: calc(100dvh - 30px);
    overflow: auto;
  }
  dialog.modal-dialog::backdrop {
    background: rgba(2, 8, 18, 0.77);
    backdrop-filter: blur(2px);
  }
</style>