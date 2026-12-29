<script>
  // Attacks are configured and run in each project's Assessment Workspace.
  // This page only picks the project; ?project=<id> goes straight there.
  import { onMount } from "svelte";
  import { goto } from "$app/navigation";
  import { page } from "$app/state";
  import { resolve } from "$app/paths";
  import { listProjects } from "../../lib/api/projects.js";
  import { compactError } from "../../lib/util.js";

  let projects = $state([]);
  let loading = $state(true);
  let error = $state("");

  const workspace = (id) => resolve("/projects/[id]/attacks", { id: String(id) });

  async function load() {
    loading = true;
    error = "";
    try {
      projects = await listProjects();
    } catch (e) {
      error = compactError(e);
    } finally {
      loading = false;
    }
  }

  onMount(() => {
    const requested = page.url.searchParams.get("project");
    if (requested && /^\d+$/.test(requested)) {
      goto(workspace(requested), { replaceState: true });
      return;
    }
    load();
  });
</script>

<svelte:head><title>Attacks | PromptStrike</title></svelte:head>
<header class="page-head">
  <div>
    <div class="eyebrow">Attacks</div>
    <h1>Choose a project</h1>
    <p>Attacks are configured, run and reviewed in a project's Assessment Workspace.</p>
  </div>
</header>

<section class="panel">
  <div class="panel-head"><h2>Projects</h2></div>
  <div class="panel-content">
    {#if loading}
      <p class="hint" role="status">Loading projects…</p>
    {:else if error}
      <div class="notice error" role="alert">
        Could not load projects: {error}
        <button type="button" class="btn small" onclick={load}>Try again</button>
      </div>
    {:else if projects.length === 0}
      <div class="empty">
        <strong>No projects yet</strong>
        <p>Create a project with at least one LLM from the dashboard first.</p>
        <a class="btn" href={resolve("/")}>Go to Dashboard</a>
      </div>
    {:else}
      <ul class="project-list">
        {#each projects as item (item.project_id)}
          <li>
            <a class="btn block" href={workspace(item.project_id)}>
              {item.project_name}
              <span class="hint">{(item.llms ?? []).length} LLM{(item.llms ?? []).length === 1 ? "" : "s"}</span>
            </a>
          </li>
        {/each}
      </ul>
    {/if}
  </div>
</section>

<style>
  .project-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 8px;
  }
  .project-list a {
    display: flex;
    justify-content: space-between;
    gap: 12px;
  }
</style>
