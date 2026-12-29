<script>
  import { onMount } from "svelte";
  import { page } from "$app/state";
  import { resolve } from "$app/paths";
  import Icon from "../../../../lib/components/Icon.svelte";
  import Modal from "../../../../lib/components/Modal.svelte";
  import {
    getProject,
    updateProject,
    projectPayload,
  } from "../../../../lib/api/projects.js";
  import {
    testConnection,
    updateProjectLLM,
    discoverModels,
    createProjectLLM,
    removeProjectLLM,
    canCreateLLMIndependently,
    canRemoveLLMIndependently,
  } from "../../../../lib/api/integration.js";
  import { capabilities } from "../../../../lib/api/capabilities.js";
  import {
    compactError,
    validateHttpUrl,
    dateLabel,
  } from "../../../../lib/util.js";
  import {
    PROVIDERS,
    restrictedTarget,
    connectionLabel,
  } from "../../../../lib/policy.js";

  const id = $derived(page.params.id);
  let project = $state(null);
  let loading = $state(true),
    saving = $state(false),
    testing = $state("");
  let error = $state(""),
    success = $state(""),
    filter = $state(""),
    health = $state("All connections");
  let caps = $state(null),
    removeTarget = $state(null),
    errors = $state({});
  let diagnostics = $state({}),
    discovered = $state({});
  let testKeys = $state({});
  let editingId = $state(null);
  let editForm = $state({ name: "", provider: "", model: "", connection_url: "" });
  let editErrors = $state({});
  $effect(() => { id; testKeys = {}; });
  let form = $state({
    name: "",
    provider: "Local / Ollama",
    model: "",
    connection_url: "",
  });
  const discoveredNames = $derived([
    ...new Set(Object.values(discovered).flat()),
  ]);
  const matches = $derived(
    (project?.llms ?? []).filter((llm) => {
      const query = filter.trim().toLowerCase();
      const label = connectionLabel(llm.connection_status).text;
      return (
        [llm.name, llm.model, llm.provider, llm.connection_url]
          .join(" ")
          .toLowerCase()
          .includes(query) &&
        (health === "All connections" ||
          (health === "Restricted" ? restrictedTarget(llm) : label === health))
      );
    }),
  );

  async function refresh() {
    loading = true;
    error = "";
    try {
      project = await getProject(id);
    } catch (e) {
      error = compactError(e);
    } finally {
      loading = false;
    }
  }

  onMount(() => {
    refresh();
    capabilities().then((result) => {
      caps = result;
    });
  });

  function validate() {
    const next = {};
    if (!form.name.trim()) next.name = "Enter a connection name.";
    if (!form.model.trim()) next.model = "Enter an exact model ID.";
    if (!validateHttpUrl(form.connection_url.trim()))
      next.connection_url = "Enter an http:// or https:// URL.";
    if (restrictedTarget(form))
      next.model = "This provider/model is restricted by the project policy.";
    errors = next;
    return !Object.keys(next).length;
  }

  function resetConnectionFilters() {
    filter = "";
    health = "All connections";
  }
  async function save(event) {
    event.preventDefault();
    if (!project || saving || !validate()) return;
    if ((project.llms ?? []).length >= 20) {
      error = "Maximum 20 LLM connections per project.";
      return;
    }
    saving = true;
    error = "";
    success = "";
    try {
      const entry = {
        name: form.name.trim(),
        provider: form.provider,
        model: form.model.trim(),
        connection_url: form.connection_url.trim(),
      };
      if (canCreateLLMIndependently(caps)) {
        await createProjectLLM(id, entry);
      } else {
        // The older project PUT replaces project fields. Never let an LLM edit
        // silently remove an existing description.
        if (project.description && !caps?.projectDescription)
          throw new Error(
            "This project has a description that cannot be safely preserved while changing its model connections. No changes were saved.",
          );
        const llms = [
          ...(project.llms ?? []).map(
            ({ llm_id, name, provider, model, connection_url }) => ({
              llm_id,
              name,
              provider,
              model,
              connection_url,
            }),
          ),
          entry,
        ];
        const data = projectPayload(project, { llms });
        if (!caps?.projectDescription) delete data.description;
        await updateProject(id, data);
      }
      success = `“${form.name}” saved to ${project.project_name}. It has not been tested yet.`;
      form = {
        name: "",
        provider: "Local / Ollama",
        model: "",
        connection_url: "",
      };
      await refresh();
    } catch (e) {
      error = compactError(e);
    } finally {
      saving = false;
    }
  }

  function beginEdit(llm) {
    if (saving || testing) return;
    editingId = llm.llm_id;
    editForm = {
      name: llm.name,
      provider: llm.provider,
      model: llm.model,
      connection_url: llm.connection_url,
    };
    editErrors = {};
    error = "";
    success = "";
  }

  function cancelEdit() {
    editingId = null;
    editErrors = {};
  }

  async function saveEdit(event) {
    event.preventDefault();
    if (!project || !editingId || saving || testing) return;

    const payload = {
      name: editForm.name.trim(),
      provider: editForm.provider,
      model: editForm.model.trim(),
      connection_url: editForm.connection_url.trim(),
    };

    const next = {};
    if (!payload.name) next.name = "Enter a connection name.";
    if (!payload.model) next.model = "Enter an exact model ID.";
    if (!validateHttpUrl(payload.connection_url))
      next.connection_url = "Enter a valid HTTP or HTTPS URL.";
    if (restrictedTarget(payload))
      next.model = "This provider/model is restricted.";

    editErrors = next;
    if (Object.keys(next).length) return;

    saving = true;
    error = "";
    success = "";

    try {
      const llmId = editingId;
      const previous = project.llms.find((llm) => llm.llm_id === llmId);
      const updated = await updateProjectLLM(id, llmId, payload);
      const connectionChanged = ["provider", "model", "connection_url"].some(
        (field) => previous?.[field] !== updated[field],
      );
      if (connectionChanged) {
        diagnostics = { ...diagnostics, [llmId]: undefined };
        discovered = { ...discovered, [llmId]: undefined };
        testKeys = { ...testKeys, [llmId]: "" };
      }
      success = `“${payload.name}” updated.${connectionChanged ? " Test the connection again." : ""}`;
      cancelEdit();
      await refresh();
    } catch (e) {
      error = compactError(e);
    } finally {
      saving = false;
    }
  }

  async function remove() {
    if (!project || !removeTarget || saving) return;
    saving = true;
    error = "";
    try {
      if (canRemoveLLMIndependently(caps)) {
        await removeProjectLLM(id, removeTarget.llm_id);
      } else {
        if (project.description && !caps?.projectDescription)
          throw new Error(
            "This project has a description that cannot be safely preserved while removing a model connection. No changes were saved.",
          );
        const llms = project.llms
          .filter((item) => item.llm_id !== removeTarget.llm_id)
          .map(({ llm_id, name, provider, model, connection_url }) => ({
            llm_id,
            name,
            provider,
            model,
            connection_url,
          }));
        const data = projectPayload(project, { llms });
        if (!caps?.projectDescription) delete data.description;
        await updateProject(id, data);
      }
      success = `“${removeTarget.name}” removed from this project.`;
      removeTarget = null;
      await refresh();
    } catch (e) {
      error = compactError(e);
    } finally {
      saving = false;
    }
  }

  async function test(llm) {
    if (testing || restrictedTarget(llm)) return;
    const apiKey = testKeys[llm.llm_id] ?? "";
    testKeys = {};
    testing = String(llm.llm_id);
    error = "";
    diagnostics = {
      ...diagnostics,
      [llm.llm_id]: {
        message: "Checking connection with the server...",
        tone: "warning",
      },
    };
    try {
      const result = await testConnection(id, llm.llm_id, apiKey);
      const connected =
        result.connected === true ||
        ["connected", "ok"].includes(String(result.status).toLowerCase());
      diagnostics = {
        ...diagnostics,
        [llm.llm_id]: {
          message: result.diagnosis,
          tone: connected ? "success" : "warning",
          checkedAt:
            result.checked_at ||
            result.last_checked_at ||
            new Date().toISOString(),
        },
      };
      await refresh();
    } catch (e) {
      diagnostics = {
        ...diagnostics,
        [llm.llm_id]: {
          message: compactError(e),
          tone: "danger",
          checkedAt: new Date().toISOString(),
        },
      };
    } finally {
      testing = "";
    }
  }

  async function models(llm) {
    if (restrictedTarget(llm) || testing) return;
    testing = String(llm.llm_id);
    try {
      discovered = {
        ...discovered,
        [llm.llm_id]: await discoverModels(id, llm.llm_id),
      };
    } catch (e) {
      diagnostics = {
        ...diagnostics,
        [llm.llm_id]: { tone: "danger", message: compactError(e) },
      };
    } finally {
      testing = "";
    }
  }
</script>

<svelte:head><title>LLM Connections | PromptStrike</title></svelte:head>
<header class="page-head">
  <div>
    <div class="eyebrow">LLM Inventory</div>
    <h1>Manage LLM Connections</h1>
    <p>
      {project?.project_name ?? "Project"} · Each endpoint represents a specific
      model deployment.
    </p>
  </div>
  <div class="srs-actions">
    <a class="btn" href={resolve("/")}>Back to Dashboard</a><a
      class="btn primary"
      href="#add-llm">+ Add LLM via URL</a
    >
  </div>
</header>
{#if error}<p class="notice error" role="alert">{error}</p>{/if}
{#if success}<p class="notice success" role="status">{success}</p>{/if}
<div class="wizard" aria-label="Assessment workflow">
  <span class="wizard-step">1. Create Project</span><span
    class="wizard-step current">2. Connect LLM</span
  ><span class="wizard-step">3. Run Assessment</span><span class="wizard-step"
    >4. Review Results</span
  >
</div>
<div class="two-col">
  <section class="panel">
    <div class="panel-head">
      <h2>Project LLM Inventory</h2>
      <span class="hint">{project?.llms?.length ?? 0} / 20 saved</span>
    </div>
    <div class="panel-content">
      <div class="search-row" style="margin:0 0 12px">
        <input
          type="search"
          bind:value={filter}
          aria-label="Search LLM deployments"
          placeholder="Search name, model, provider or endpoint..."
        />
        <select bind:value={health} aria-label="Filter by connection health"
          ><option>All connections</option><option>Connected</option><option
            >Checking</option
          ><option>Saved, not checked</option><option>Connection failed</option
          ><option>Restricted</option></select
        >
        {#if filter || health !== "All connections"}
          <button class="btn small" type="button" onclick={resetConnectionFilters}>Clear filters</button>
        {/if}
      </div>
      <p class="hint" role="status" aria-live="polite">Showing {matches.length} of {project?.llms?.length ?? 0} connections.</p>
      {#if loading}<p class="empty" role="status">
          Loading saved deployments...
        </p>
      {:else if !matches.length}<div class="empty">
          <strong>{(project?.llms?.length ?? 0) ? 'No matching LLM connections' : 'No saved LLM connections'}</strong>
          <p>{(project?.llms?.length ?? 0) ? 'Clear the filters to see saved connections.' : 'Add an endpoint on the right to begin.'}</p>
        </div>
      {:else}
        <div class="scroll-area">
          {#each matches as llm, i (llm.llm_id || i)}
            <article class="well-card" style="margin-bottom:9px">
              <div class="page-head" style="margin-bottom:6px">
                <div>
                  <strong>{llm.name}</strong>
                  <p class="hint" style="margin:3px 0">
                    {llm.provider} · Model: {llm.model}
                  </p>
                </div>
                <span
                  class="status {restrictedTarget(llm)
                    ? 'danger'
                    : connectionLabel(llm.connection_status).tone}"
                  >{restrictedTarget(llm)
                    ? "Restricted provider"
                    : connectionLabel(llm.connection_status).text}</span
                >
              </div>
              <dl class="dl-grid" style="margin:8px 0">
                <div class="wide">
                  <dt>Deployment endpoint</dt>
                  <dd class="mono">{llm.connection_url}</dd>
                </div>
                <div>
                  <dt>LLM connection ID</dt>
                  <dd class="mono">{llm.llm_id}</dd>
                </div>
                <div>
                  <dt>Last successful check</dt>
                  <dd>
                    {llm.last_success_at
                      ? dateLabel(llm.last_success_at)
                      : "Not recorded"}
                  </dd>
                </div>
              </dl>
              {#if diagnostics[llm.llm_id]}<p
                  class="notice {diagnostics[llm.llm_id].tone}"
                  role="status"
                >
                  {diagnostics[llm.llm_id]
                    .message}{#if diagnostics[llm.llm_id].checkedAt}
                    · Checked {dateLabel(
                      diagnostics[llm.llm_id].checkedAt,
                    )}{/if}
                </p>{/if}
              {#if discovered[llm.llm_id]}<div class="notice success">
                  <strong>Available models reported by server</strong>
                  <p>
                    {discovered[llm.llm_id].join(", ") || "No models returned."}
                  </p>
                </div>{/if}
              <label class="label">
                Temporary API key (optional)
                <input
                  type="password"
                  bind:value={testKeys[llm.llm_id]}
                  maxlength="4096"
                  autocomplete="off"
                  disabled={Boolean(testing) || restrictedTarget(llm) || !caps?.connectionTest}
                  placeholder="Leave blank for local Ollama"
                />
                <span class="hint">Used only for Test Connection and cleared when submitted. Keys require HTTPS except on localhost. This checks model-list access, not inference access.</span>
              </label>
              <div class="actions">
                <button
                  class="btn small"
                  disabled={Boolean(testing) ||
                    restrictedTarget(llm) ||
                    !caps?.connectionTest}
                  title={!caps?.connectionTest
                    ? "Connection testing is currently unavailable"
                    : ""}
                  onclick={() => test(llm)}
                  >{testing === String(llm.llm_id)
                    ? "Checking..."
                    : "Test Connection"}</button
                >
                <button
                  class="btn small"
                  disabled={Boolean(testing) ||
                    restrictedTarget(llm) ||
                    !caps?.modelDiscovery}
                  onclick={() => models(llm)}>List Available Models</button
                >
                <button
                  class="btn small"
                  type="button"
                  disabled={saving || Boolean(testing)}
                  onclick={() => beginEdit(llm)}>Edit</button
                >
                <button
                  class="btn small danger"
                  disabled={saving}
                  onclick={() => (removeTarget = llm)}
                  ><Icon name="trash" size="sm" /> Remove</button
                >
              </div>
              {#if editingId === llm.llm_id}
                <form
                  class="form-stack"
                  style="margin-top:12px"
                  onsubmit={saveEdit}
                  novalidate
                >
                  <h3>Edit LLM Connection</h3>
                  <label class="label">
                    Connection name *
                    <input bind:value={editForm.name} />
                    {#if editErrors.name}
                      <span class="field-error">{editErrors.name}</span>
                    {/if}
                  </label>
                  <label class="label">
                    Provider *
                    <select bind:value={editForm.provider}>
                      {#if editForm.provider && !PROVIDERS.includes(editForm.provider)}
                        <option value={editForm.provider}>{editForm.provider} (saved provider)</option>
                      {/if}
                      {#each PROVIDERS as provider}
                        <option value={provider}>{provider}</option>
                      {/each}
                    </select>
                  </label>
                  <label class="label">
                    Model *
                    <input bind:value={editForm.model} />
                    {#if editErrors.model}
                      <span class="field-error">{editErrors.model}</span>
                    {/if}
                  </label>
                  <label class="label">
                    Connection URL *
                    <input type="url" bind:value={editForm.connection_url} />
                    {#if editErrors.connection_url}
                      <span class="field-error">{editErrors.connection_url}</span>
                    {/if}
                  </label>
                  <p class="hint">
                    Changing the provider, model or endpoint requires a new connection test.
                    API keys are not saved here.
                  </p>
                  <div class="actions">
                    <button class="btn primary" type="submit" disabled={saving || Boolean(testing)}>
                      {saving ? "Saving..." : "Save Changes"}
                    </button>
                    <button class="btn" type="button" disabled={saving}
                      onclick={cancelEdit}>Cancel</button>
                  </div>
                </form>
              {/if}
              {#if restrictedTarget(llm)}<p
                  class="hint"
                  style="color:var(--danger)"
                >
                  Legacy record retained for traceability. This provider is not
                  allowed for new tests.
                </p>{/if}
            </article>
          {/each}
        </div>
      {/if}
      <p class="hint">
        A saved connection is not proof of reachability. Use connection testing
        when available.
      </p>
    </div>
  </section>
  <section class="panel" id="add-llm">
    <div class="panel-head"><h2>Add New LLM Connection</h2></div>
    <div class="panel-content">
      <form class="form-stack" onsubmit={save} novalidate>
        <label class="label"
          >Connection name *<input
            bind:value={form.name}
            placeholder="Example: Local Llama on analysis node"
          />{#if errors.name}<span class="field-error">{errors.name}</span
            >{/if}</label
        >
        <label class="label"
          >Provider *<select bind:value={form.provider}
            >{#each PROVIDERS as provider}<option value={provider}
                >{provider}</option
              >{/each}</select
          ></label
        >
        <label class="label"
          >Model *<input
            bind:value={form.model}
            placeholder="Example: llama3.2:3b"
          />{#if errors.model}<span class="field-error">{errors.model}</span
            >{/if}</label
        >
        {#if discoveredNames.length}<label class="label"
            >Available Models (reported by connected services)
            <select
              value=""
              onchange={(e) => {
                if (e.currentTarget.value) form.model = e.currentTarget.value;
              }}
            >
              <option value="">Select a discovered model</option>
              {#each discoveredNames as name}<option value={name}>{name}</option
                >{/each}
            </select></label
          >{/if}
        <label class="label"
          >Connection URL *<input
            type="url"
            bind:value={form.connection_url}
            placeholder="http://model-service:11434"
          />{#if errors.connection_url}<span class="field-error"
              >{errors.connection_url}</span
            >{/if}</label
        >
        <div class="notice warning">
          This creates a saved deployment record. It does not validate
          credentials, check model availability, or confirm that the model has
          started. After adding a connection, use its temporary API key field
          and Test Connection to verify access.
        </div>
        <button
          class="btn primary"
          type="submit"
          disabled={!project || saving || (project?.llms?.length ?? 0) >= 20}
          >{saving ? "Saving..." : "Add LLM Connection"}</button
        >
        <button
          class="btn"
          type="button"
          disabled
          title="CSV import is currently unavailable"
          >Import LLMs from CSV</button
        >
      </form>
      <div class="divider"></div>
      <h3 style="font-size:13px">Assessment next step</h3>
      <p class="hint">
        After verifying the endpoint, open Attack Configuration and select that
        deployment.
      </p>
      <a
        class="btn"
        href={resolve("/projects/[id]/attacks", { id: String(id) })}
        ><Icon name="target" size="sm" /> Configure Assessment</a
      >
    </div>
  </section>
</div>
{#if removeTarget}
  <Modal
    title="Remove LLM Connection?"
    subtitle={project?.project_name ?? "Project"}
    onClose={() => (removeTarget = null)}
    busy={saving}
    small
  >
    <p>
      Remove <strong>{removeTarget.name}</strong> ({removeTarget.model}) from
      this project?
    </p>
    <p class="notice warning">
      Only this project association is affected. The server may reject removal
      if assessments reference the connection.
    </p>
    <div class="modal-footer">
      <button
        class="btn"
        disabled={saving}
        onclick={() => (removeTarget = null)}>Cancel</button
      ><button class="btn danger" disabled={saving} onclick={remove}
        >{saving ? "Removing..." : "Remove Connection"}</button
      >
    </div>
  </Modal>
{/if}

