<script>
  import { onMount, tick } from "svelte";
  import { resolve } from "$app/paths";
  import Icon from "../lib/components/Icon.svelte";
  import Modal from "../lib/components/Modal.svelte";
  import ProjectForm from "../lib/components/ProjectForm.svelte";
  import { capabilities } from "../lib/api/capabilities.js";
  import {
    listProjects,
    getProject,
    deleteProject,
    updateProject,
    createProject,
    projectPayload,
  } from "../lib/api/projects.js";
  import { downloadProjectXml, importProjectXml } from "../lib/api/projectXml.js";
  import { importProjectCSV, csvEndpoint } from "../lib/api/connectionCsv.js";
  import { listAssessmentResults, resultSummary } from "../lib/api/results.js";
  import { PROVIDERS } from "../lib/policy.js";
  import { readProjectActivity, canReadGarakActivity, canCancelGarakActivity, cancelActivity } from "../lib/api/activeActivity.js";
  import {
    dateLabel,
    safeSessionGet,
    safeSessionSet,
    statusLabel,
    compactError,
  } from "../lib/util.js";
  import { restrictedTarget } from "../lib/policy.js";

  let projects = $state([]),
    loading = $state(true),
    loadingAttacks = $state(false),
    attackError = $state("");
  let activeId = $state(""),
    attacks = $state([]),
    caps = $state(null);
  let activeRuns = $state([]), activityLimited = $state(false), cancelling = $state(false);
  let activityProject = "", activityRequest = 0;
  const activityAvailable = $derived(canReadGarakActivity(caps));
  let query = $state(""),
    statusFilter = $state("All statuses"),
    sort = $state("Newest first");
  let error = $state(""),
    success = $state(""),
    createOpen = $state(false),
    deleting = $state(false),
    deleteTarget = $state(null);
  let listContainer;
  let reportSummary = $state(null),
    reportError = $state(""),
    reportLoading = $state(false);
  let connectionTab = $state("manual"),
    savingConnection = $state(false),
    connectionError = $state("");
  let manualConnection = $state({
    name: "",
    provider: "Local / Ollama",
    model: "",
    url: "",
  });
  let csvFileName = $state("");
  let csvFile = $state(null);
  let xmlInput;
  let importingXml = $state(false);
  const csvSupported = $derived(Boolean(csvEndpoint(caps)));
  let killTarget = $state(null);
  const quickReportUrl = $derived(
    activeId
      ? resolve("/projects/[id]/report", { id: activeId })
      : resolve("/"),
  );
  const resultsReady = $derived(
    Boolean(caps?.resultsApi && reportSummary && !reportError),
  );

  const filtered = $derived.by(() => {
    const q = query.trim().toLowerCase();
    const candidates = projects.filter((p) => {
      const matchQuery = [p.project_name, p.description, p.assessment_name]
        .filter(Boolean)
        .join(" ")
        .toLowerCase()
        .includes(q);
      const matchStatus =
        statusFilter === "All statuses" ||
        (p.status || "Unknown") === statusFilter;
      return matchQuery && matchStatus;
    });
    return candidates.sort((a, b) => {
      const x =
        Date.parse(a.updated_at || a.created_at || a.start_date || "") || 0;
      const y =
        Date.parse(b.updated_at || b.created_at || b.start_date || "") || 0;
      if (sort === "Recent activity") {
        const activityA =
          Date.parse(
            a.last_activity_at || a.updated_at || a.created_at || "",
          ) || 0;
        const activityB =
          Date.parse(
            b.last_activity_at || b.updated_at || b.created_at || "",
          ) || 0;
        return activityB - activityA;
      }
      return sort === "Oldest first" ? x - y : y - x;
    });
  });
  const statusOptions = $derived([
    "All statuses",
    ...new Set(projects.map((p) => p.status || "Unknown")),
  ]);
  const activeProject = $derived(
    projects.find((p) => String(p.project_id) === activeId),
  );
  const models = $derived(activeProject?.llms ?? []);
  const totalModels = $derived(
    new Set(
      projects.flatMap((p) =>
        (p.llms ?? []).map(
          (l) => `${l.provider}|${l.model}|${l.connection_url}`,
        ),
      ),
    ).size,
  );
  const attackUrl = $derived(
    activeId
      ? resolve("/projects/[id]/attacks", { id: activeId })
      : resolve("/attacks"),
  );
  let actualAttackCount = $derived(
    caps?.attackRead && !attackError && !loadingAttacks ? attacks.length : "—",
  );

  onMount(() => {
    let alive = true;
    (async () => {
      query = safeSessionGet("promptstrike.projects.query");
      statusFilter = safeSessionGet("promptstrike.projects.status", "All statuses");
      sort = safeSessionGet("promptstrike.projects.sort", "Newest first");
      await refresh();
      if (!alive) return;
      caps = await capabilities();
      if (!alive) return;
      if (activeId) {
        await loadAttacks();
        await loadOverview();
      }
      await tick();
      if (alive && listContainer)
        listContainer.scrollTop = Number(safeSessionGet("promptstrike.projects.scroll", "0")) || 0;
    })();
    const timer = setInterval(() => {
      if (alive && !document.hidden && !cancelling) loadAttacks();
    }, 9000);
    return () => { alive = false; activityRequest++; clearInterval(timer); };
  });
  function select(id) {
    activeId = String(id);
    killTarget = null;
    safeSessionSet("promptstrike.dashboardProject", activeId);
    loadAttacks();
    loadOverview();
  }
  async function loadAttacks() {
    const projectId = activeId;
    if (loadingAttacks && activityProject === projectId) return;
    const request = ++activityRequest;
    if (activityProject !== projectId) {
      activityProject = projectId;
      attacks = [];
      activeRuns = [];
      activityLimited = false;
      attackError = "";
    }
    if (!projectId || (!caps?.attackRead && !activityAvailable)) { loadingAttacks = false; return; }
    loadingAttacks = true;
    try {
      const data = await readProjectActivity(projectId, caps);
      if (request !== activityRequest || projectId !== activeId) return;
      attacks = data.definitions;
      activeRuns = data.runs;
      activityLimited = data.limited;
      attackError = "";
    } catch (e) {
      if (request !== activityRequest || projectId !== activeId) return;
      attacks = [];
      activeRuns = [];
      attackError = compactError(e);
    } finally {
      if (request === activityRequest) loadingAttacks = false;
    }
  }
  async function loadOverview() {
    reportSummary = null;
    reportError = "";
    if (!activeId || !caps?.resultsApi) return;
    const selectedProject = activeId;
    reportLoading = true;
    try {
      const items = await listAssessmentResults(selectedProject);
      if (activeId === selectedProject) reportSummary = resultSummary(items);
    } catch (e) {
      if (activeId === selectedProject) reportError = compactError(e);
    } finally {
      reportLoading = false;
    }
  }
  async function killScan() {
    const item = killTarget;
    const projectId = activeId;
    if (cancelling || !item || item.project_id !== projectId) return;
    cancelling = true;
    error = "";
    try {
      await cancelActivity(projectId, item, caps);
      killTarget = null;
      // Invalidate any older read so it cannot restore an outdated state.
      activityRequest++;
      loadingAttacks = false;
      await loadAttacks();
    } catch (e) {
      killTarget = null;
      error = compactError(e);
      await loadAttacks();
    } finally {
      cancelling = false;
    }
  }
  async function addManualConnection(event) {
    event.preventDefault();
    connectionError = "";
    if (!activeProject) {
      connectionError = "Select a project before adding a connection.";
      return;
    }
    if (
      !manualConnection.name.trim() ||
      !manualConnection.model.trim() ||
      !/^https?:\/\/[^\s]+$/i.test(manualConnection.url.trim())
    ) {
      connectionError = "LLM Name, Model and a valid API URL are required.";
      return;
    }
    if (activeProject.description && !caps?.projectDescription) {
      connectionError =
        "The project description cannot be safely preserved while editing model connections. No changes were saved.";
      return;
    }
    savingConnection = true;
    try {
      const fresh = await getProject(activeId);
      const llms = (fresh.llms ?? []).map(
        ({ llm_id, name, provider, model, connection_url }) => ({
          llm_id,
          name,
          provider,
          model,
          connection_url,
        }),
      );
      if (llms.length >= 20)
        throw new Error("A project supports at most 20 LLMs.");
      llms.push({
        name: manualConnection.name.trim(),
        provider: manualConnection.provider,
        model: manualConnection.model.trim(),
        connection_url: manualConnection.url.trim(),
      });
      const data = projectPayload(fresh, { llms });
      if (!caps?.projectDescription) delete data.description;
      await updateProject(activeId, data);
      manualConnection = {
        name: "",
        provider: "Local / Ollama",
        model: "",
        url: "",
      };
      success = "LLM saved to project. Connection is not verified.";
      await refresh(activeId);
    } catch (e) {
      connectionError = compactError(e);
    } finally {
      savingConnection = false;
    }
  }
  async function submitCsv() {
    if (!activeId || !csvFile || savingConnection) return;
    savingConnection = true;
    connectionError = "";
    success = "";
    try {
      await importProjectCSV(activeId, csvFile);
      success =
        "LLM CSV uploaded to the selected project. Review imported connections before assessing.";
      csvFile = null;
      csvFileName = "";
      await refresh(activeId);
    } catch (e) {
      connectionError = compactError(e);
    } finally {
      savingConnection = false;
    }
  }
  async function refresh(preferredId = "") {
    loading = true;
    error = "";
    try {
      const result = await listProjects();
      projects = Array.isArray(result) ? result : [];
      const previous =
        preferredId ||
        activeId ||
        safeSessionGet("promptstrike.dashboardProject");
      const found = projects.find((p) => String(p.project_id) === previous);
      activeId = String(found?.project_id ?? projects[0]?.project_id ?? "");
      if (activeId) select(activeId);
      else loadAttacks();
    } catch (e) {
      error = compactError(e);
    } finally {
      loading = false;
    }
  }
  async function created(p) {
    createOpen = false;
    success = `Project “${p.project_name}” created. Next step: connect an LLM.`;
    await refresh(String(p.project_id));
  }
  function resetProjectFilters() {
    query = "";
    statusFilter = "All statuses";
    sort = "Newest first";
    saveListState();
  }
  function saveListState() {
    safeSessionSet("promptstrike.projects.query", query);
    safeSessionSet("promptstrike.projects.status", statusFilter);
    safeSessionSet("promptstrike.projects.sort", sort);
    if (listContainer)
      safeSessionSet(
        "promptstrike.projects.scroll",
        String(listContainer.scrollTop),
      );
  }
  async function removeProject() {
    if (!deleteTarget || deleting) return;
    deleting = true;
    error = "";
    try {
      const name = deleteTarget.project_name;
      const removedId = String(deleteTarget.project_id);
      await deleteProject(deleteTarget.project_id);
      deleteTarget = null;
      if (activeId === removedId) activeId = "";
      success = `Project “${name}” deleted.`;
      await refresh();
    } catch (e) {
      error = compactError(e);
    } finally {
      deleting = false;
    }
  }
  async function exportProject(p) {
    error = "";
    try {
      await downloadProjectXml(p.project_id);
      success = `Project XML exported for “${p.project_name}”.`;
    } catch (e) {
      error = compactError(e);
    }
  }
  async function importXml(event) {
    const file = event.currentTarget.files?.[0];
    if (!file || importingXml) return;
    importingXml = true;
    error = "";
    success = "";
    try {
      const createdProject = await importProjectXml(file);
      success = `Imported project “${createdProject.project_name}”.`;
      await refresh(String(createdProject.project_id));
    } catch (e) {
      error = compactError(e);
    } finally {
      importingXml = false;
      if (xmlInput) xmlInput.value = "";
    }
  }
</script>

<svelte:head><title>Dashboard | PromptStrike</title></svelte:head>
<div class="dashboard-home">
  <div class="metricbar" aria-label="Application metrics">
    <div class="metric">
      <span>Projects</span><strong>{projects.length}</strong>
    </div>
    <div class="metric">
      <span>Running</span><strong>{activityAvailable && !attackError && !activityLimited && activeId && !loadingAttacks ? activeRuns.filter(a => a.status === "running").length : "—"}</strong><small>Selected project · Garak only</small>
    </div>
    <div class="metric">
      <span>LLMs</span><strong>{totalModels}</strong><small
        >Unique configurations</small
      >
    </div>
    <div class="metric">
      <span>Attacks</span><strong>{actualAttackCount}</strong><small
        >Saved definitions · Selected project</small
      >
    </div>
  </div>
  {#if error}<div class="notice error" role="alert">{error}</div>{/if}
  {#if success}<div class="notice success" role="status">
      {success}
      <button
        type="button"
        class="btn small ghost"
        onclick={() => (success = "")}>Dismiss</button
      >
    </div>{/if}
  <div class="dashboard-grid">
    <div class="stack">
      <section class="panel">
        <div class="panel-head">
          <h2><Icon name="folder" size="sm" /> Project Management</h2>
          <div class="panel-head-actions">
            <input
              class="sr-only"
              bind:this={xmlInput}
              id="project-xml-file"
              type="file"
              accept=".xml,application/xml,text/xml"
              aria-label="Choose PromptStrike project XML"
              onchange={importXml}
            />
            <button
              type="button"
              class="btn small"
              title="Import a PromptStrike project XML file"
              disabled={importingXml}
              onclick={() => xmlInput?.click()}>{importingXml ? "Importing XML…" : "Import XML"}</button
            >
            <button
              class="btn primary small"
              onclick={() => (createOpen = true)}
              ><Icon name="plus" size="sm" />Create Project</button
            >
          </div>
        </div>
        <div class="search-row">
          <input
            type="search"
            aria-label="Search projects by name"
            placeholder="Search projects by name..."
            bind:value={query}
            oninput={saveListState}
          />
          <select
            aria-label="Filter by project status"
            bind:value={statusFilter}
            onchange={saveListState}
          >
            {#each statusOptions as st}<option value={st}>{st}</option>{/each}
          </select>
          <select
            aria-label="Sort projects"
            bind:value={sort}
            onchange={saveListState}
          >
            <option>Newest first</option><option>Oldest first</option><option
              >Recent activity</option
            >
          </select>
          <small class="muted" role="status" aria-live="polite">{filtered.length} of {projects.length} projects</small>
        </div>
        <div
          class="row-list"
          bind:this={listContainer}
          onscroll={saveListState}
        >
          {#if loading}<div class="empty" role="status">
              Loading projects...
            </div>
          {:else if filtered.length === 0}<div class="empty">
              <strong
                >{projects.length
                  ? "No projects match your filters"
                  : "No projects yet"}</strong
              >
              <p>{projects.length ? 'Try a different search or reset the filters.' : 'Create a project to begin an assessment.'}</p>
              {#if projects.length && (query || statusFilter !== 'All statuses')}
                <button class="btn small" type="button" onclick={resetProjectFilters}>Clear filters</button>
              {/if}
            </div>
          {:else}
            {#each filtered as p (p.project_id)}
              <div
                class="project-row"
                class:selected={String(p.project_id) === activeId}
              >
                <a
                  class="row-link"
                  href={resolve("/projects/[id]", { id: String(p.project_id) })}
                  onclick={() => {
                    select(p.project_id);
                    saveListState();
                  }}
                >
                  <strong>{p.project_name}</strong>
                  <small
                    >{p.description ||
                      p.assessment_name ||
                      "Security assessment"}</small
                  >
                  <small
                    >{(p.llms ?? []).map((l) => l.name).join(", ") ||
                      "No models"} · {dateLabel(p.created_at)}</small
                  >
                </a>
                <div class="row-actions">
                  <span class="status muted" title="Reported by project API"
                    >{p.status || "Unknown"}</span
                  >
                  <button
                    class="btn icon-btn download"
                    aria-label={`Download project XML for ${p.project_name}`}
                    title="Download project XML"
                    onclick={() => exportProject(p)}
                    ><Icon name="download" size="sm" /></button
                  >
                  <button
                    class="btn icon-btn delete"
                    aria-label={`Delete project ${p.project_name}`}
                    title="Delete project"
                    onclick={() => {
                      error = "";
                      deleteTarget = p;
                    }}><Icon name="trash" size="sm" /></button
                  >
                </div>
              </div>
            {/each}
          {/if}
        </div>
      </section>
      <div class="dashboard-low">
        <section class="panel">
          <div class="panel-head">
            <h2><Icon name="shield" size="sm" /> LLM Connection</h2>
          </div>
          <div class="panel-content">
            <div
              class="srs-actions"
              role="group"
              aria-label="LLM connection entry method"
              style="margin-bottom:10px"
            >
              <button
                type="button"
                class:primary={connectionTab === "manual"}
                class="btn small"
                onclick={() => (connectionTab = "manual")}>Manual Entry</button
              >
              <button
                type="button"
                class:primary={connectionTab === "csv"}
                class="btn small"
                onclick={() => (connectionTab = "csv")}>CSV Import</button
              >
            </div>
            {#if connectionTab === "manual"}
              <form
                class="form-stack"
                onsubmit={addManualConnection}
                novalidate
              >
                <label class="label"
                  >LLM Name *<input
                    bind:value={manualConnection.name}
                    placeholder="Deployment name"
                  /></label
                >
                <label class="label"
                  >Provider *<select bind:value={manualConnection.provider}
                    >{#each PROVIDERS as provider}<option value={provider}
                        >{provider}</option
                      >{/each}</select
                  ></label
                >
                <label class="label"
                  >Model *<input
                    bind:value={manualConnection.model}
                    placeholder="Example: smollm2:135m"
                  /></label
                >
                <label class="label"
                  >API URL *<input
                    type="url"
                    bind:value={manualConnection.url}
                    placeholder="http://127.0.0.1:11434"
                  /></label
                >
                {#if connectionError}<p class="notice error" role="alert">
                    {connectionError}
                  </p>{/if}
                <button
                  class="btn primary block"
                  type="submit"
                  disabled={!activeProject || savingConnection}
                  >{savingConnection
                    ? "Saving..."
                    : "Add LLM Connection"}</button
                >
                <p class="srs-note">
                  Add the connection here, then open Manage selected project's
                  LLMs to test it with a temporary API key. Keys are used only
                  for the connection check and are not saved.
                </p>
              </form>
            {:else}
              <label class="label"
                >Choose File (CSV)<input
                  type="file"
                  accept=".csv,text/csv"
                  onchange={(event) => {
                    csvFile = event.currentTarget.files?.[0] || null;
                    csvFileName = csvFile?.name || "";
                  }}
                /></label
              >
              <p class="srs-note">
                {csvFileName || "No file selected."} Selected files are not uploaded
                until you confirm the import. CSV import may be unavailable in this
                version.
              </p>
              <button
                type="button"
                class="btn block"
                disabled={!csvSupported ||
                  !csvFile ||
                  savingConnection ||
                  !activeId}
                onclick={submitCsv}
                >{savingConnection
                  ? "Importing..."
                  : csvSupported
                    ? "Import Selected CSV"
                    : "CSV Import Unavailable"}</button
              >
              {#if connectionError}<p class="notice error" role="alert">
                  {connectionError}
                </p>{/if}
            {/if}
          </div>
        </section>
        <section class="panel">
          <div class="panel-head">
            <h2>LLMs</h2>
            <div class="panel-head-actions">
              <small class="muted">{models.length} in selected project</small><a
                class="btn small"
                href={activeId
                  ? resolve("/projects/[id]/llms", { id: activeId })
                  : resolve("/")}
                aria-disabled={!activeId}>+ Add LLM</a
              >
            </div>
          </div>
          <div class="panel-content">
            {#if activeProject}<p class="hint">
                Project: <strong>{activeProject.project_name}</strong>
              </p>{/if}
            {#if !models.length}<div class="empty">
                No deployments saved. Open LLM Management to add one.
              </div>
            {:else}<div class="scroll-area" style="max-height:315px">
                {#each models as model, i (model.llm_id || i)}
                  <div class="card-row">
                    <span
                      class="status {statusLabel(model.connection_status).tone}"
                    ></span>
                    <span class="row-main"
                      ><strong>{model.name}</strong><small
                        >{model.provider} · {model.model}</small
                      ><small
                        >{restrictedTarget(model)
                          ? "Restricted provider — do not assess"
                          : statusLabel(model.connection_status).text}</small
                      ></span
                    >
                  </div>
                {/each}
              </div>{/if}
            {#if activeId}<a
                class="text-link"
                href={resolve("/projects/[id]/llms", { id: activeId })}
                >Manage selected project's LLMs</a
              >{/if}
          </div>
        </section>
      </div>
    </div>
    <div class="stack">
      <section class="panel">
        <div class="panel-head">
          <h2><Icon name="activity" size="sm" /> Active Attacks</h2>
          <div class="panel-head-actions">
            <button
              class="btn small danger"
              disabled
              title="Kill All requires a project-scoped server-side authorization and cancellation API"
              >Kill All</button
            ><a
              class="text-link"
              href={activeId
                ? resolve("/projects/[id]/monitor", { id: activeId })
                : resolve("/attacks")}>View All</a>
          </div>
        </div>
        <div class="panel-content">
          <p class="hint">{activeProject?.project_name || "Select a project"} · Live Garak activity · Refreshes every 9 seconds. Other tools must be monitored in Attack Configuration. Pause and Kill All are not supported.</p>
          {#if !activeId}<div class="empty">Select a project to view activity.</div>
          {:else if attackError}<div class="notice error" role="alert">{attackError}</div>
          {:else if loadingAttacks && !activeRuns.length}<div class="empty" role="status">Loading active attacks...</div>
          {:else if !activityAvailable}<div class="empty">Live Garak activity is unavailable on this server.</div>
          {:else if !activeRuns.length}<div class="empty">{activityLimited ? "No active Garak scans in the latest 100 records." : "No active Garak scans reported."}</div>
          {:else}<div class="scroll-area" style="max-height:250px">
              {#each activeRuns as a (a.scan_id)}
                <div class="well-card" style="margin-bottom:8px">
                  <strong>{a.attack_name}</strong>
                  <p class="hint">Target: {activeProject?.llms?.find(l => String(l.llm_id) === String(a.target_llm_id))?.name || a.target_llm_id || "Not reported"}</p>
                  <p class="hint">{dateLabel(a.created_at)} · Progress: {a.progress_percent === null ? "Not reported" : `${a.progress_percent}%`}</p>
                  {#if a.progress_percent !== null}<div class="progress-track" role="progressbar" aria-valuenow={a.progress_percent} aria-valuemin="0" aria-valuemax="100" aria-label={`Progress for ${a.attack_name}`}>
                      <div class="progress-fill" style:width={`${a.progress_percent}%`}></div>
                    </div>{/if}
                  <p class="hint">Execution state: {a.cancel_requested ? "Cancellation requested" : a.status}</p>
                  <div class="srs-actions">
                    <button class="btn small" disabled title="Pause is not supported">Pause</button>
                    <button class="btn small danger" disabled={!canCancelGarakActivity(caps) || a.cancel_requested || cancelling || loadingAttacks} onclick={() => (killTarget = a)}>Kill</button>
                  </div>
                </div>
              {/each}
            </div>{/if}
          {#if activityLimited}<p class="hint">Only the latest 100 Garak scan records were checked; older activity may not be shown.</p>{/if}
        </div>
      </section>
      <section class="panel">
        <div class="panel-head">
          <h2><Icon name="target" size="sm" /> Quick Actions</h2>
        </div>
        <div class="panel-content">
          <label class="srs-field"
            >Select Project
            <select
              aria-label="Select Project for Quick Reports Preview"
              bind:value={activeId}
              onchange={() => select(activeId)}
              disabled={!projects.length}
            >
              {#each projects as p (p.project_id)}<option
                  value={String(p.project_id)}>{p.project_name}</option
                >{/each}
            </select>
          </label>
          <div class="stack" style="gap:8px">
            <a
              class="btn block"
              href={activeId
                ? resolve("/projects/[id]/llms", { id: activeId })
                : resolve("/")}>Configure LLMs</a
            >
            <a
              class="btn block"
              href={activeId
                ? resolve("/projects/[id]/monitor", { id: activeId })
                : resolve("/attacks")}>Monitor All Attacks</a
            >
          </div>
          <div class="divider"></div>
          <h3 style="font-size:13px;margin:0 0 9px">Quick Reports Preview</h3>
          {#if activeProject}<p class="hint">
              Selected Project: <strong>{activeProject.project_name}</strong>
            </p>{/if}
          <div class="three-col">
            <div class="well-card">
              <span class="hint">Total</span>
              <h2>{resultsReady ? reportSummary.total : "—"}</h2>
            </div>
            <div class="well-card">
              <span class="hint">Success</span>
              <h2>{resultsReady ? reportSummary.successes : "—"}</h2>
            </div>
            <div class="well-card">
              <span class="hint">Failed</span>
              <h2>{resultsReady ? reportSummary.failures : "—"}</h2>
            </div>
          </div>
          {#if reportLoading}<p class="hint">Loading project results...</p>
          {:else if reportError}<p class="notice warning">
              Results unavailable: {reportError}
            </p>
          {:else if !caps?.resultsApi}<p class="hint">
              Verified results are unavailable until the results service is
              connected.
            </p>
          {:else if resultsReady && reportSummary.total === 0}<p class="hint">
              No assessment results recorded for this project.
            </p>{/if}
          <a class="btn block" href={quickReportUrl}
            >Report Preview (Next Cycle)</a
          >
        </div>
      </section>
    </div>
  </div>
</div>
{#if createOpen}<ProjectForm
    onClose={() => (createOpen = false)}
    onCreated={created}
  />{/if}
{#if deleteTarget}
  <Modal
    title="Delete Project?"
    subtitle="Confirm the exact project before removing it."
    small
    onClose={() => (deleteTarget = null)}
    busy={deleting}
  >
    <p>
      You are about to permanently delete <strong
        >{deleteTarget.project_name}</strong
      >.
    </p>
    <p class="notice warning">
      This action cannot be undone. Any dependent records may prevent deletion.
    </p>
    <div class="modal-footer">
      <button
        class="btn"
        onclick={() => (deleteTarget = null)}
        disabled={deleting}>Cancel</button
      ><button class="btn danger" onclick={removeProject} disabled={deleting}
        >{deleting ? "Deleting Project..." : "Delete Project"}</button
      >
    </div>
  </Modal>
{/if}
{#if killTarget}
  <Modal
    title="Confirm Kill Attack"
    subtitle="Verify the exact attack and project. Cancellation may take time."
    busy={cancelling}
    small
    onClose={() => (killTarget = null)}
  >
    <dl class="dl-grid">
      <div>
        <dt>Attack Name</dt>
        <dd>{killTarget.attack_name || killTarget.attack_id}</dd>
      </div>
      <div>
        <dt>Project</dt>
        <dd>{activeProject?.project_name}</dd>
      </div>
      <div><dt>Scan ID</dt><dd>{killTarget.scan_id}</dd></div>
    </dl>
    <div class="modal-footer">
      <button type="button" class="btn" disabled={cancelling} onclick={() => (killTarget = null)}
        >Cancel</button
      >
      <button
        type="button"
        class="btn danger"
        disabled={cancelling}
        onclick={killScan}>Kill Attack</button
      >
    </div>
  </Modal>
{/if}

<style>
  .panel-head h2 {
    display: flex;
    align-items: center;
    gap: 7px;
  }
  .card-row .status {
    padding: 0;
    border: 0;
    width: 8px;
    height: 8px;
    background: var(--muted);
    border-radius: 50%;
    font-size: 0;
  }
  .card-row .status::before {
    display: none;
  }
  .card-row .status.success {
    background: var(--good);
  }
  .card-row .status.danger {
    background: var(--danger);
  }
  .card-row .status.warning {
    background: var(--warn);
  }
  @media (max-width: 1200px) {
    .search-row small {
      display: none;
    }
  }
</style>

