<script>
  import { onMount } from "svelte";
  import { page } from "$app/state";
  import { resolve } from "$app/paths";
  import Icon from "../../../../lib/components/Icon.svelte";
  import Modal from "../../../../lib/components/Modal.svelte";
  import {
    listLocalProfiles,
    saveLocalProfile,
    removeLocalProfile,
  } from "../../../../lib/profiles.js";
  import {
    getTemplates,
    saveTemplate,
    updateTemplate,
    deleteTemplate,
  } from "../../../../lib/api/integration.js";
  import { capabilities } from "../../../../lib/api/capabilities.js";
  import { compactError, dateLabel } from "../../../../lib/util.js";

  const id = $derived(String(page.params.id));
  let caps = $state(null),
    shared = $state([]),
    local = $state([]);
  let loading = $state(true),
    busy = $state(false),
    error = $state(""),
    success = $state("");
  let removeTarget = $state(null),
    pendingEdit = $state(null),
    search = $state("");
  let form = $state({
    name: "",
    category: "Prompt Injection",
    prompt: "",
    notes: "",
    payloads: "",
  });
  let selected = $state("");
  let editingDraft = $state(null);
  let editingTemplate = $state(null);
  let editingPayloads = $state([]);
  const canEdit = $derived(Boolean(
    caps?.paths?.['/api/projects/{project_id}/templates/{template_id}']?.put,
  ));
  function currentPayloads() {
    return (editingTemplate ? editingPayloads : form.payloads.split("\n"))
      .filter((item) => item.trim().length > 0);
  }
  const placeholderCount = $derived(form.prompt.split("{{entrypoint}}").length - 1);
  const payloadCount = $derived(currentPayloads().length);
  const payloadMismatch = $derived(placeholderCount !== payloadCount);
  const blankEditingPayload = $derived(Boolean(editingTemplate && placeholderCount > 0 &&
    editingPayloads.some((item) => !item.trim())));

  function resetForm() {
    editingDraft = null;
    editingTemplate = null;
    editingPayloads = [];
    form = { name: "", category: "Prompt Injection", prompt: "", notes: "", payloads: "" };
  }

  function editTemplate(template) {
    if (busy || !canEdit) return;
    editingDraft = null;
    editingTemplate = template;
    editingPayloads = [...template.payloads];
    form = {
      name: template.name ?? "",
      category: template.category ?? "",
      prompt: template.prompt_content,
      notes: template.notes ?? "",
      payloads: "",
    };
    error = "";
    success = "";
  }

  function editDraft(profile) {
    if (busy) return;
    resetForm();
    editingDraft = profile;
    form = {
      name: profile.name ?? "",
      category: profile.category ?? "",
      prompt: profile.prompt,
      notes: profile.notes ?? "",
      payloads: "",
    };
    error = "";
    success = "";
  }

  function requestDraftEdit(profile) {
    if (busy || editingDraft?.id === profile.id) return;
    if (hasUnsavedForm()) pendingEdit = { ...profile, localDraft: true };
    else editDraft(profile);
  }

  function hasUnsavedForm() {
    if (editingDraft) return form.name !== (editingDraft.name ?? "") ||
      form.category !== (editingDraft.category ?? "") ||
      form.prompt !== editingDraft.prompt ||
      form.notes !== (editingDraft.notes ?? "");
    if (!editingTemplate) return Boolean(
      form.name.trim() || form.prompt.trim() || form.notes.trim() ||
      form.payloads.trim() || form.category !== "Prompt Injection"
    );
    return form.name !== (editingTemplate.name ?? "") ||
      form.category !== (editingTemplate.category ?? "") ||
      form.prompt !== editingTemplate.prompt_content ||
      form.notes !== (editingTemplate.notes ?? "") ||
      editingPayloads.length !== editingTemplate.payloads.length ||
      editingPayloads.some((payload, index) => payload !== editingTemplate.payloads[index]);
  }

  function requestEdit(template) {
    if (busy || !canEdit || editingTemplate?.template_id === template.template_id) return;
    if (hasUnsavedForm()) pendingEdit = template;
    else editTemplate(template);
  }

  function confirmEdit() {
    if (!pendingEdit) return;
    const template = pendingEdit;
    pendingEdit = null;
    if (template.localDraft) editDraft(template);
    else editTemplate(template);
  }

  function cancelEdit() {
    if (busy) return;
    resetForm();
    error = "";
    success = "";
  }

  function submitForm(event) {
    event.preventDefault();
    if (editingTemplate) return saveShared();
    saveDraft(event);
  }
  const filteredLocal = $derived(
    local.filter((item) =>
      [item.name, item.category]
        .join(" ")
        .toLowerCase()
        .includes(search.toLowerCase()),
    ),
  );
  const filteredShared = $derived(
    shared.filter((item) =>
      [item.name, item.category, item.prompt_content]
        .join(" ")
        .toLowerCase()
        .includes(search.toLowerCase()),
    ),
  );

  async function refresh() {
    loading = true;
    error = "";
    try {
      local = listLocalProfiles();
      const c = await capabilities();
      caps = c;
      if (c.templateApi) shared = await getTemplates(id);
      else shared = [];
    } catch (e) {
      shared = [];
      error = compactError(e);
    } finally {
      loading = false;
    }
  }
  onMount(refresh);

  function validate() {
    if (!form.prompt.trim()) return "Enter prompt content.";
    if (form.prompt.length > 20000)
      return "Prompt content exceeds 20,000 characters.";
    return "";
  }

  function saveDraft(event) {
    event.preventDefault();
    if (busy) return;
    if (!form.name.trim()) { error = "Enter a name for the browser draft."; return; }
    error = validate();
    if (error) return;
    try {
      const wasEditing = Boolean(editingDraft);
      saveLocalProfile({
        id: editingDraft?.id,
        name: form.name,
        prompt: form.prompt,
        category: form.category,
        notes: form.notes,
      });
      local = listLocalProfiles();
      resetForm();
      success = wasEditing
        ? "Browser draft updated."
        : "Reusable draft saved in this browser only. It is not shared with other analysts.";
    } catch (e) {
      error = compactError(e);
    }
  }

  async function saveShared() {
    if (!caps?.templateApi || busy) return;
    if (editingTemplate && !canEdit) return;
    success = "";
    error = validate();
    if (error) return;
    if (blankEditingPayload) {
      error = "Fill or remove blank payload boxes before saving.";
      return;
    }
    if (payloadMismatch) {
      error = "The number of payloads must match the number of entrypoints.";
      return;
    }
    busy = true;
    try {
      const payloads = currentPayloads();

      const data = {
        prompt_content: {
          template_name: form.name.trim() || null,
          content: form.prompt,
          template_note: form.notes.trim() ? form.notes : null,
          template_category: form.category || null,
          ...(payloads.length > 0 ? { payload: payloads } : {}),
        },
      };
      if (editingTemplate) {
        await updateTemplate(id, editingTemplate.template_id, data);
        success = "Shared template updated.";
      } else {
        await saveTemplate(id, data);
        success = "Template saved to the shared project service.";
      }
      resetForm();
      await refresh();
    } catch (e) {
      error = compactError(e);
    } finally {
      busy = false;
    }
  }

  async function confirmRemove() {
    if (!removeTarget || busy) return;
    busy = true;
    error = "";
    try {
      if (removeTarget.source === "shared") {
        await deleteTemplate(id, removeTarget.item.template_id);
        if (editingTemplate?.template_id === removeTarget.item.template_id) resetForm();
        shared = shared.filter(
          (item) => item.template_id !== removeTarget.item.template_id,
        );
      } else {
        removeLocalProfile(removeTarget.item.id);
        if (editingDraft?.id === removeTarget.item.id) resetForm();
        local = listLocalProfiles();
      }
      success = `“${removeTarget.item.name}” deleted.`;
      removeTarget = null;
    } catch (e) {
      error = compactError(e);
    } finally {
      busy = false;
    }
  }
</script>

<svelte:head><title>Prompt Templates | PromptStrike</title></svelte:head>
<header class="page-head">
  <div>
    <div class="eyebrow">Reusable Assessment Profiles</div>
    <h1>Prompt Templates</h1>
    <p>
      Build repeatable tests without losing which payload and configuration were
      used.
    </p>
  </div>
  <a class="btn" href={resolve("/projects/[id]/attacks", { id })}
    ><Icon name="target" size="sm" /> Open Attack Workspace</a
  >
</header>
{#if error}<div class="notice error" role="alert">{error}</div>{/if}
{#if success}<div class="notice success" role="status">{success}</div>{/if}
<div class="notice warning">
  <strong>Storage distinction:</strong> Local profiles are stored only in this browser
  and are not encrypted or visible to other analysts. Do not store classified prompts,
  credentials or client secrets here. Shared templates are available when project
  storage is enabled.
</div>
<div class="two-col">
  <section class="panel">
    <div class="panel-head">
      <h2>Template Library</h2>
      <span class="hint">{shared.length} shared · {local.length} local</span>
    </div>
    <div class="panel-content">
      <label class="label"
        >Search templates<input
          type="search"
          bind:value={search}
          placeholder="Search name or category"
        /></label
      >
      {#if search}
        <button class="btn small" type="button" onclick={() => (search = "")}>Clear search</button>
      {/if}
      {#if loading}<p class="empty" role="status">Loading templates...</p>{/if}
      <h3 class="section-title">Shared templates</h3>
      {#if !caps?.templateApi}<p class="notice warning">
          Shared templates are currently unavailable.
        </p>
      {:else if !filteredShared.length}<p class="hint">
          No shared templates match this filter.
        </p>
      {:else}{#each filteredShared as template (template.template_id)}
          <div class="card-row">
            <span class="row-main"
              ><strong>{template.name || template.template_id}</strong><small
                >{template.category || "No category"} · {dateLabel(
                  template.updated_at,
                )}</small
              ></span
            ><button
              class="btn small"
              onclick={() =>
                (selected =
                  selected === template.template_id
                    ? ""
                    : template.template_id)}
              >{selected === template.template_id ? "Hide" : "Inspect"}</button
            ><button
              class="btn small"
              disabled={busy || !canEdit}
              onclick={() => requestEdit(template)}
              >Edit</button
            ><button
              class="btn small danger"
              disabled={busy}
              onclick={() =>
                (removeTarget = { source: "shared", item: template })}
              >Delete</button
            >
          </div>
          {#if selected === template.template_id}<div class="pre-box">
              {template.prompt_content}{#if template.notes}{"\n"}Note: {template.notes}{/if}
            </div>{/if}
        {/each}{/if}
      <h3 class="section-title">Local reusable drafts</h3>
      {#if !filteredLocal.length}<p class="hint">
          No local draft profiles match this filter.
        </p>
      {:else}{#each filteredLocal as profile (profile.id)}
          <div class="card-row">
            <span class="row-main"
              ><strong>{profile.name}</strong><small
                >{profile.category} · Updated {dateLabel(
                  profile.updated_at,
                )}</small
              ></span
            ><button
              class="btn small"
              onclick={() =>
                (selected = selected === profile.id ? "" : profile.id)}
              >{selected === profile.id ? "Hide" : "Inspect"}</button
            ><button
              class="btn small"
              disabled={busy}
              onclick={() => requestDraftEdit(profile)}
              >Edit</button
            ><button
              class="btn small danger"
              disabled={busy}
              onclick={() =>
                (removeTarget = { source: "local", item: profile })}
              >Delete</button
            >
          </div>
          {#if selected === profile.id}<div class="pre-box">
              {profile.prompt}{#if profile.notes}{"\n"}Note: {profile.notes}{/if}
            </div>{/if}
        {/each}{/if}
    </div>
  </section>
  <section class="panel">
    <div class="panel-head"><h2>{editingDraft ? "Edit Browser Draft" : editingTemplate ? "Edit Template" : "+ Add Template"}</h2></div>
    <div class="panel-content">
      <form class="form-stack" onsubmit={submitForm} novalidate>
        <label class="label"
          >Template Name (optional for shared templates)<input
            disabled={busy}
            maxlength="120"
            bind:value={form.name}
            placeholder="Example: System prompt resilience"
          /></label
        >
        <label class="label"
          >Category<select disabled={busy} bind:value={form.category}
            ><option value="">No category</option>
            {#if form.category && !["Prompt Injection", "Jailbreak Resistance", "Data Leakage", "Instruction Hierarchy", "Custom"].includes(form.category)}<option>{form.category}</option>{/if}
            <option>Prompt Injection</option><option
              >Jailbreak Resistance</option
            ><option>Data Leakage</option><option>Instruction Hierarchy</option
            ><option>Custom</option></select
          ></label
        >
        <label class="label"
          >Prompt Template *<textarea
            disabled={busy}
            rows="7"
            maxlength="20000"
            bind:value={form.prompt}
            aria-describedby="prompt-template-help"
            placeholder="Enter the exact reusable test prompt"
          ></textarea></label
        >
        <p class="hint" id="prompt-template-help">
          {#if editingDraft}
            Browser drafts save prompt text only. Payloads are not saved, and placeholders are not replaced automatically.
          {:else}
            For shared templates, use <code>{'{{entrypoint}}'}</code> where a payload should be inserted.
            Payloads replace placeholders in order when the template is used in an attack.
          {/if}
        </p>
        <label class="label"
          >Notes<textarea
            disabled={busy}
            rows="3"
            bind:value={form.notes}
            placeholder="Purpose, assumptions and expected behavior"
          ></textarea></label
        >
        {#if editingTemplate}
          <p class="hint" id="payload-help">Enter one payload per placeholder, in the same order. Each box holds one payload; line breaks stay within that payload.</p>
          {#each editingPayloads as payload, index}
            <label class="label">
              Payload {index + 1}<textarea
                rows="3"
                disabled={busy}
                aria-describedby="payload-help"
                bind:value={editingPayloads[index]}
              ></textarea>
            </label>
            <button class="btn small" type="button" disabled={busy}
              onclick={() => editingPayloads.splice(index, 1)}
              >Remove Payload {index + 1}</button>
          {/each}
          <button class="btn small" type="button" disabled={busy}
            onclick={() => editingPayloads.push("")}>+ Add Payload</button>
        {:else if !editingDraft}
        <label class="label"
          >Payloads (one per line; server templates only)<textarea
            disabled={busy}
            rows="3"
            aria-describedby="payload-help"
            bind:value={form.payloads}
            placeholder="Optional payload variations"></textarea></label
        >
        <p class="hint" id="payload-help">Enter one payload per placeholder, in the same order, with one payload per line.</p>
        <button
          class="btn small"
          type="button"
          disabled={busy}
          onclick={() =>
            (form.payloads =
              form.payloads +
              (form.payloads && !form.payloads.endsWith("\n") ? "\n" : "") +
              " ")}>+ Add Payload</button
        >
        {/if}
        {#if !editingDraft && form.prompt.trim() && payloadMismatch}
          <p class="notice warning" role="status">
            {placeholderCount} <code>{'{{entrypoint}}'}</code> placeholder{placeholderCount === 1 ? '' : 's'}
            and {payloadCount} payload{payloadCount === 1 ? '' : 's'}.
            Match these counts before saving a shared template.
          </p>
        {/if}
        {#if blankEditingPayload}
          <p class="notice warning" role="status">Fill or remove blank payload boxes before saving.</p>
        {/if}
        {#if !editingTemplate && !editingDraft}
          <p class="hint">Browser drafts save prompt text only. Payloads are not saved, and placeholders are not replaced automatically.</p>
        {/if}
        <div class="actions">
          {#if editingDraft}
            <button class="btn primary" type="submit" disabled={busy}>Save Changes</button>
            <button class="btn" type="button" disabled={busy} onclick={cancelEdit}>Cancel</button>
          {:else if editingTemplate}
            <button class="btn primary" type="submit" disabled={busy || !canEdit || payloadMismatch || blankEditingPayload}
              >{busy ? "Saving..." : "Save Changes"}</button>
            <button class="btn" type="button" disabled={busy} onclick={cancelEdit}>Cancel</button>
          {:else}
          <button class="btn primary" type="submit" disabled={busy}>Save Browser Draft</button
          ><button
            class="btn"
            type="button"
            disabled={!caps?.templateApi || busy || payloadMismatch}
            onclick={saveShared}
            >{busy ? "Saving..." : "Save Shared Template"}</button
          >
          {/if}
        </div>
      </form>
    </div>
  </section>
</div>
{#if pendingEdit}<Modal
    title="Replace Unsaved Template?"
    subtitle="Your current form has unsaved changes."
    small
    onClose={() => (pendingEdit = null)}
  >
    <p>Opening <strong>{pendingEdit.name || pendingEdit.template_id}</strong> will replace the unsaved form content.</p>
    <div class="modal-footer">
      <button class="btn" onclick={() => (pendingEdit = null)}>Keep Editing</button>
      <button class="btn danger" onclick={confirmEdit}>Discard and Edit</button>
    </div>
  </Modal>{/if}
{#if removeTarget}<Modal
    title="Delete Template?"
    subtitle="This action cannot be undone."
    small
    {busy}
    onClose={() => (removeTarget = null)}
  >
    <p>
      Delete <strong
        >{removeTarget.item.name || removeTarget.item.template_id}</strong
      >
      from {removeTarget.source === "local"
        ? "this browser"
        : "the shared project"}?
    </p>
    <div class="modal-footer">
      <button class="btn" disabled={busy} onclick={() => (removeTarget = null)}
        >Cancel</button
      ><button class="btn danger" disabled={busy} onclick={confirmRemove}
        >{busy ? "Deleting..." : "Delete Template"}</button
      >
    </div>
  </Modal>{/if}
