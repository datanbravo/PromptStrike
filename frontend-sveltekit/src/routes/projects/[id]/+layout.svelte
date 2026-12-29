<script>
  import { page } from "$app/state";
  import { resolve } from "$app/paths";
  import Icon from "../../../lib/components/Icon.svelte";
  let { children } = $props();
  const id = $derived(String(page.params.id ?? ""));
  const activePath = $derived(page.url.pathname.replace(/\/$/, ""));
  const routes = $derived([
    {
      label: "Project Info",
      icon: "info",
      href: resolve("/projects/[id]", { id }),
    },
    {
      label: "Attack Configuration",
      icon: "target",
      href: resolve("/projects/[id]/attacks", { id }),
    },
    {
      label: "Active Attacks",
      icon: "activity",
      href: resolve("/projects/[id]/attacks", { id }) + "#execution",
    },
    {
      label: "Results",
      icon: "chart",
      href: resolve("/projects/[id]/results", { id }),
    },
    {
      label: "Report",
      icon: "file",
      href: resolve("/projects/[id]/report", { id }),
    },
  ]);
</script>

<div class="project-toolbar">
  <a class="back-link" href={resolve("/")}
    ><Icon name="back" size="sm" /> Back to Dashboard</a
  >
  <span class="hint">Project workspace · ID <span class="mono">{id}</span></span
  >
</div>
<div class="workspace-shell">
  <nav class="workspace-side" aria-label="Project navigation">
    {#each routes as r (r.label)}
      <a
        href={r.href}
        class:active={r.label === "Active Attacks"
          ? activePath === resolve("/projects/[id]/attacks", { id }) &&
            page.url.hash === "#execution"
          : activePath === r.href && page.url.hash !== "#execution"}
        aria-current={r.label === "Active Attacks"
          ? page.url.hash === "#execution"
            ? "location"
            : undefined
          : activePath === r.href && page.url.hash !== "#execution"
            ? "page"
            : undefined}
      >
        <Icon name={r.icon} />{r.label}
      </a>
    {/each}
  </nav>
  <div class="workspace-main">
    {#key id}{@render children()}{/key}
  </div>
</div>