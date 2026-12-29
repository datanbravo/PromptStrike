<script>
  import { onMount } from "svelte";
  import { page } from "$app/state";
  import { goto } from "$app/navigation";
  import { resolve } from "$app/paths";
  import Icon from "../../../lib/components/Icon.svelte";
  import Modal from "../../../lib/components/Modal.svelte";
  import ProjectForm from "../../../lib/components/ProjectForm.svelte";
  import ProjectNotes from "../../../lib/components/ProjectNotes.svelte";
  import { getTemplates } from "../../../lib/api/integration.js";
  import { getProject, deleteProject } from "../../../lib/api/projects.js";
  import {
    dateLabel,
    safeSessionSet,
    compactError,
    statusLabel,
  } from "../../../lib/util.js";
  import { restrictedTarget } from "../../../lib/policy.js";

  let project = $state(null),
    loading = $state(true),
    error = $state(""),
    success = $state("");
  let currentTab = $state("details"),
    editOpen = $state(false),
    deleteOpen = $state(false),
    deleting = $state(false);
  const id = $derived(page.params.id);
  const modelCount = $derived(project?.llms?.length ?? 0);
  const attackUrl = $derived(
    resolve("/projects/[id]/attacks", { id: String(id) }),
  );

  let sharedTemplates = $state([]);
  let templatesLoading = $state(false);
  let templatesError = $state("");

  async function refreshTemplates() {
    if (templatesLoading) return;
    templatesLoading = true;
    templatesError = "";
    try {
      sharedTemplates = await getTemplates(id);
    } catch (e) {
      templatesError = compactError(e);
    } finally {
      templatesLoading = false;
    }
  }

  function selectTab(tab) {
    currentTab = tab;
    if (tab === "template") refreshTemplates();
  }

  async function refresh() {
    loading = true;
    error = "";
    try {
      project = await getProject(id);
      safeSessionSet("promptstrike.dashboardProject", String(id));
    } catch (e) {
      error = compactError(e);
    } finally {
      loading = false;
    }
  }
  async function remove() {
    if (!project || deleting) return;
    deleting = true;
    error = "";
    try {
      await deleteProject(project.project_id);
      await goto(resolve("/"));
    } catch (e) {
      error = compactError(e);
      deleteOpen = false;
    } finally {
      deleting = false;
    }
  }
  async function updated(p) {
    editOpen = false;
    success = `Changes to “${p.project_name}” saved.`;
    await refresh();
  }
  onMount(refresh);
</script>

<svelte:head
  ><title>{project?.project_name ?? "Project Details"} | PromptStrike</title
  ></svelte:head
>
{#if loading}<div class="notice" role="status">Loading project details...</div>
{:else if error && !project}<div class="notice error" role="alert">
    {error} <button class="btn small" onclick={refresh}>Try Again</button>
  </div>
{:else if project}
  <header class="page-head">
    <div>
      <div class="eyebrow">Project Details</div>
      <h1>{project.project_name}</h1>
      <p>
        {project.assessment_name || "Security assessment"} · {project.assessment_type ||
          "Assessment"} · Created {dateLabel(project.created_at)}
      </p>
    </div>
    <div class="actions">
      <button class="btn primary" onclick={() => (editOpen = true)}
        ><Icon name="edit" size="sm" />Edit Project</button
      ><button
        class="btn"
        style="color:var(--danger)"
        onclick={() => (deleteOpen = true)}
        ><Icon name="trash" size="sm" />Delete Project</button
      >
    </div>
  </header>
  {#if success}<div class="notice success" role="status">{success}</div>{/if}
  {#if error}<div class="notice error" role="alert">{error}</div>{/if}
  <nav class="tabs" aria-label="Project information tabs">
    {#each ["details", "template", "notes"] as tab}
      <button
        class="tab"
        class:active={currentTab === tab}
        onclick={() => selectTab(tab)}
        aria-current={currentTab === tab ? "page" : undefined}
        >{tab === "details"
          ? "Details"
          : tab === "template"
            ? "Template"
            : "Notes"}</button
      >
    {/each}
  </nav>
  {#if currentTab === "details"}
    <section class="page-head">
      <div>
        <h1 style="font-size:18px">Project Overview</h1>
        <p>Assessment information and selected LLMs</p>
      </div>
      <a class="btn primary" href={attackUrl}
        ><Icon name="target" size="sm" />Open Assessment Workspace</a
      >
    </section>
    <div class="two-col">
      <section class="panel">
        <div class="panel-head"><h2>Basic Information</h2></div>
        <div class="panel-content">
          <dl class="dl-grid">
            <div>
              <dt>Project Name</dt>
              <dd>{project.project_name}</dd>
            </div>
            <div>
              <dt>Assessment Name</dt>
              <dd>{project.assessment_name || "Not specified"}</dd>
            </div>
            <div>
              <dt>Assessment Type</dt>
              <dd>{project.assessment_type || "Not specified"}</dd>
            </div>
            <div>
              <dt>Analyst Initials</dt>
              <dd>{project.analyst_initials || "Not specified"}</dd>
            </div>
            <div>
              <dt>Start Date</dt>
              <dd>{dateLabel(project.start_date)}</dd>
            </div>
            <div>
              <dt>End Date</dt>
              <dd>{dateLabel(project.end_date)}</dd>
            </div>
            <div class="wide">
              <dt>Description</dt>
              <dd>{project.description || "Not provided"}</dd>
            </div>
          </dl>
        </div>
      </section>
      <section class="panel">
        <div class="panel-head"><h2>Project Configuration</h2></div>
        <div class="panel-content">
          <div class="form-grid">
            <label class="label"
              >Target Environment<select disabled
                ><option>{project.target_environment || "Not specified"}</option
                ></select
              ></label
            ><label class="label"
              >Risk Level<select disabled
                ><option>{project.risk_level || "Not specified"}</option
                ></select
              ></label
            ><label class="label"
              >Attack Mode<select disabled
                ><option>{project.attack_mode || "Not specified"}</option
                ></select
              ></label
            ><label class="label"
              >Report Format<select disabled
                ><option>{project.report_format || "Not specified"}</option
                ></select
              ></label
            >
          </div>
          <p class="hint">Use Edit Project to change configuration safely.</p>
          <p class="hint">
            STIG verification and the remaining REST endpoints are scheduled for
            the next implementation cycle (Implementation Phase 3, Demo 6).
          </p>
          <dl class="dl-grid">
            <div class="wide">
              <dt>Project ID</dt>
              <dd class="mono">{project.project_id}</dd>
            </div>
          </dl>
        </div>
      </section>
      <section class="panel">
        <div class="panel-head"><h2>Attack Statistics</h2></div>
        <div class="panel-content">
          <div class="empty">
            <strong>Awaiting verified assessment results</strong>
            <p>
              Attack outcomes, severity, target LLM, timestamps and execution
              activity will appear when the assessment services are connected.
            </p>
          </div>
          <a class="btn block" href={attackUrl + "#execution"}
            >Inspect Execution Activity</a
          >
        </div>
      </section>
      <section class="panel">
        <div class="panel-head">
          <h2>Selected LLMs</h2>
          <span class="hint">{modelCount} configured</span>
        </div>
        <div class="panel-content">
          {#if modelCount === 0}<div class="empty">
              <strong>No LLM deployment configured yet</strong>
              <p>Add a model configuration before launching an assessment.</p>
            </div>
          {:else}<div class="scroll-area" style="max-height:220px">
              {#each project.llms as llm, i (llm.llm_id || i)}
                <div class="card-row">
                  <div class="row-main">
                    <strong>{llm.name}</strong><small
                      >{llm.provider} · {llm.model}</small
                    >
                  </div>
                  <span class="status {statusLabel(llm.connection_status).tone}"
                    >{restrictedTarget(llm)
                      ? "Restricted provider"
                      : statusLabel(llm.connection_status).text}</span
                  >
                </div>
              {/each}
            </div>{/if}
          <a
            class="btn block"
            href={resolve("/projects/[id]/llms", { id: String(id) })}
            >+ Add LLM</a
          >
        </div>
      </section>
    </div>
    <section class="panel" style="margin-top:12px">
      <div class="panel-head"><h2>Timestamps</h2></div>
      <div class="panel-content">
        <dl class="dl-grid">
          <div>
            <dt>Created</dt>
            <dd>{dateLabel(project.created_at)}</dd>
          </div>
          <div>
            <dt>Assessment Begins</dt>
            <dd>{dateLabel(project.start_date)}</dd>
          </div>
          <div>
            <dt>Assessment Ends</dt>
            <dd>{dateLabel(project.end_date)}</dd>
          </div>
          <div>
            <dt>Last Activity</dt>
            <dd>
              {project.last_activity_at
                ? dateLabel(project.last_activity_at)
                : "Not reported by project API"}
            </dd>
          </div>
        </dl>
      </div>
    </section>
  {:else if currentTab === "template"}
    <section class="panel">
      <div class="panel-head"><h2>Prompt Templates</h2></div>
      <div class="panel-content">
        <a
          class="btn primary"
          href={resolve("/projects/[id]/templates", { id: String(id) })}
          >Manage Prompt Templates</a
        ><a class="btn" href={attackUrl}>Open Prompt Configuration</a>
        {#if templatesLoading}
          <div class="notice" role="status">Loading shared templates...</div>
        {:else if templatesError}
          <div class="notice error" role="alert">
            {templatesError}
            <button class="btn small" onclick={refreshTemplates}>Try Again</button>
          </div>
        {:else if sharedTemplates.length}
          <ul class="shared-templates" aria-label="Shared templates">
            {#each sharedTemplates as template (template.template_id)}
              <li>
                <strong>{template.name || "Unnamed template"}</strong>
                {#if template.category}
                  <p><span>Category:</span> {template.category}</p>
                {/if}
                {#if template.notes}
                  <p class="template-note"><span>Note:</span> {template.notes}</p>
                {/if}
              </li>
            {/each}
          </ul>
        {:else}
          <div class="empty">
            <strong>Template library and reusable profiles</strong>
            <p>
              Create and manage reusable templates with Manage Prompt Templates.
              Choose a template and configure prompts with Open Prompt Configuration.
            </p>
          </div>
        {/if}
      </div>
    </section>
  {:else}
    <ProjectNotes projectId={id} analyst={project.analyst_initials || ""} />
  {/if}
{/if}
{#if editOpen && project}<ProjectForm
    {project}
    onClose={() => (editOpen = false)}
    onCreated={updated}
  />{/if}
{#if deleteOpen && project}
  <Modal
    title="Delete Project?"
    subtitle="Confirm the project before deletion."
    small
    busy={deleting}
    onClose={() => (deleteOpen = false)}
  >
    <p>
      You are about to permanently delete <strong>{project.project_name}</strong
      >.
    </p>
    <p class="notice warning">This action cannot be undone.</p>
    <div class="modal-footer">
      <button
        class="btn"
        disabled={deleting}
        onclick={() => (deleteOpen = false)}>Cancel</button
      ><button class="btn danger" disabled={deleting} onclick={remove}
        >{deleting ? "Deleting..." : "Delete Project"}</button
      >
    </div>
  </Modal>
{/if}

<style>
  .shared-templates {
    list-style: none;
    padding: 0;
    margin: 20px 0 0;
  }
  .shared-templates li {
    padding: 16px 0;
    border-top: 1px solid var(--border);
    overflow-wrap: anywhere;
  }
  .shared-templates p { margin: 8px 0 0; }
  .shared-templates span { font-weight: 600; }
  .template-note { white-space: pre-wrap; }
</style>