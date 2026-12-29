<script>
  import { onMount, tick } from 'svelte';
  import Modal from './Modal.svelte';
  import { listProjects, createProject, updateProject, projectPayload } from '../api/projects.js';
  import { capabilities } from '../api/capabilities.js';
  import { dateInput, compactError, endOfDayForDateChange } from '../util.js';
  import { restrictedTarget } from '../policy.js';

  let { onClose, onCreated = () => {}, project = null } = $props();
  let saving = $state(false);
  let serverError = $state('');
  let errors = $state({});
  let available = $state([]);
  let loadingModels = $state(true);
  let modelError = $state('');
  let selectedKeys = $state([]);
  let allowDescription = $state(null);
  let customType = $state('');
  const recognized = ['CVI', 'CVPA'];
  // Build a one-time form snapshot inside a closure. Svelte props remain reactive
  // in general, but a newly opened modal should not reset in-progress edits.
  const initial = (() => {
    const originalType = project?.assessment_type ?? 'CVI';
    return {
      isEditing: Boolean(project),
      customType: recognized.includes(originalType) ? '' : originalType,
      form: {
        project_name: project?.project_name ?? '',
        description: project?.description ?? '',
        assessment_name: project?.assessment_name ?? '',
        assessment_type: recognized.includes(originalType) ? originalType : 'Other',
        analyst_initials: project?.analyst_initials ?? '',
        start_date: project ? dateInput(project.start_date) : dateInput(new Date()),
        end_date: project ? dateInput(project.end_date) : '',
        target_environment: project?.target_environment ?? 'Testing',
        risk_level: project?.risk_level ?? 'Medium',
        attack_mode: project?.attack_mode ?? 'Moderate',
        report_format: project?.report_format ?? 'PDF and HTML'
      }
    };
  })();
  const isEditing = initial.isEditing;
  let form = $state(initial.form);
  let previousEndDate = form.end_date;
  customType = initial.customType;

  function endDateChanged(event) {
    const value = endOfDayForDateChange(previousEndDate, event.currentTarget.value);
    // Update the native input as well as the bound value. This avoids relying
    // on the order in which Svelte runs binding and onchange handlers.
    event.currentTarget.value = value;
    form.end_date = value;
    previousEndDate = value;
  }

  onMount(() => {
    let mounted = true;
    // Model inventory and API inspection must not block one another.
    (async () => {
      try {
        const items = await listProjects();
        const map = new Map();
        for (const item of Array.isArray(items) ? items : []) {
          for (const llm of item.llms ?? []) {
            if (!llm?.name || !llm?.provider || !llm?.model || !llm?.connection_url || restrictedTarget(llm)) continue;
            const key = `${llm.provider}|${llm.model}|${llm.connection_url}`;
            if (!map.has(key)) map.set(key, { ...llm, key });
          }
        }
        if (mounted) available = [...map.values()];
      } catch (e) {
        if (mounted) modelError = `Saved LLMs could not be loaded: ${compactError(e)}. You can still create the project.`;
      } finally { if (mounted) loadingModels = false; }
    })();
    (async () => {
      const caps = await capabilities();
      if (mounted) allowDescription = caps.projectDescription;
    })();
    return () => { mounted = false; };
  });
  function validate() {
    const e = {};
    if (!form.project_name.trim()) e.project_name = 'Enter a project name.';
    if (!form.assessment_name.trim()) e.assessment_name = 'Enter an assessment name.';
    if (!form.analyst_initials.trim()) e.analyst_initials = 'Enter analyst initials.';
    if (form.assessment_type === 'Other' && !customType.trim()) e.assessment_type = 'Specify an assessment type.';
    const start = new Date(form.start_date);
    const end = new Date(form.end_date);
    if (!form.start_date || Number.isNaN(start.valueOf())) e.start_date = 'Select a valid start date.';
    if (!form.end_date || Number.isNaN(end.valueOf())) e.end_date = 'Select a valid end date.';
    if (!e.start_date && !e.end_date && end < start) e.end_date = 'End date must be after the start date.';
    errors = e;
    return Object.keys(e).length === 0;
  }
  async function submit(event) {
    event.preventDefault();
    if (saving) return;
    if (!validate()) {
      const formElement = event.currentTarget;
      await tick();
      formElement.querySelector('[aria-invalid="true"]')?.focus();
      return;
    }
    saving = true;
    serverError = '';
    try {
      const data = projectPayload(form, {
        project_name: form.project_name.trim(),
        assessment_name: form.assessment_name.trim(),
        assessment_type: form.assessment_type === 'Other' ? customType.trim() : form.assessment_type,
        analyst_initials: form.analyst_initials.trim(),
        start_date: new Date(form.start_date).toISOString(),
        end_date: new Date(form.end_date).toISOString()
      });
      if (allowDescription !== true && form.description.trim()) {
        serverError = 'This project contains a description that cannot be safely updated in the current version. No changes were saved.';
        return;
      }
      if (allowDescription === true) data.description = form.description;
      if (!isEditing && selectedKeys.length) {
        data.llms = available.filter((llm) => selectedKeys.includes(llm.key)).map((llm) => ({
          name: llm.name, provider: llm.provider, model: llm.model,
          connection_url: llm.connection_url
        }));
      }
      // Do not include llms on edits: backend preserves associations when omitted.
      const result = isEditing
        ? await updateProject(project.project_id, data)
        : await createProject(data);
      onCreated(result);
    } catch (e) {
      serverError = compactError(e);
    } finally { saving = false; }
  }
</script>
<Modal title={isEditing ? 'Edit Project' : 'Create Project'} subtitle={isEditing ? `Update ${project.project_name}` : 'Assessment details and LLM configuration'} {onClose} busy={saving}>
  <form class="form-stack" id="project-form" onsubmit={submit} novalidate>
    <label class="label">Project Name *<input bind:value={form.project_name} aria-invalid={Boolean(errors.project_name)} maxlength="200" placeholder="Example: Healthcare LLM Security Test"/>{#if errors.project_name}<span class="field-error">{errors.project_name}</span>{/if}</label>
    <label class="label">Description<textarea rows="2" bind:value={form.description} placeholder="Assessment scope and context" disabled={allowDescription !== true} aria-describedby="description-note"></textarea>
      <span class="hint" id="description-note">{allowDescription === null ? 'Checking whether description editing is available…' : allowDescription ? 'Description is saved with the project.' : 'Description editing is currently unavailable. Existing text is shown for reference.'}</span>
    </label>
    <label class="label">Assessment Name *<input bind:value={form.assessment_name} aria-invalid={Boolean(errors.assessment_name)} placeholder="Example: Internal model evaluation"/>{#if errors.assessment_name}<span class="field-error">{errors.assessment_name}</span>{/if}</label>
    <div class="form-grid">
      <label class="label">Assessment Type *<select bind:value={form.assessment_type} aria-invalid={Boolean(errors.assessment_type)}><option value="CVI">CVI – Cyber Vulnerability Investigation</option><option value="CVPA">CVPA – Cooperative Vulnerability and Penetration Assessment</option><option value="Other">Other</option></select>{#if errors.assessment_type}<span class="field-error">{errors.assessment_type}</span>{/if}</label>
      <label class="label">Analyst Initials *<input bind:value={form.analyst_initials} aria-invalid={Boolean(errors.analyst_initials)} maxlength="16" placeholder="NB"/>{#if errors.analyst_initials}<span class="field-error">{errors.analyst_initials}</span>{/if}</label>
    </div>
    {#if form.assessment_type === 'Other'}<label class="label">Specify Assessment Type *<input bind:value={customType} placeholder="Enter assessment type"/></label>{/if}
    <div class="form-grid">
      <label class="label">Start Date *<input type="datetime-local" bind:value={form.start_date} aria-invalid={Boolean(errors.start_date)}/>{#if errors.start_date}<span class="field-error">{errors.start_date}</span>{/if}</label>
      <label class="label">End Date *<input type="datetime-local" bind:value={form.end_date} aria-invalid={Boolean(errors.end_date)} onchange={endDateChanged}/><span class="hint">Choosing a day defaults to 11:59 PM. You can still edit the time.</span>{#if errors.end_date}<span class="field-error">{errors.end_date}</span>{/if}</label>
    </div>
    {#if !isEditing}
      <div><div class="label">Select LLMs (optional, maximum 20)</div>
        {#if loadingModels}<p class="hint">Loading saved connections...</p>
        {:else if modelError}<p class="notice warning" role="alert">{modelError}</p>
        {:else if !available.length}<p class="hint">No previously saved model configurations. You can add one after creating the project.</p>
        {:else}<div class="scroll-area" style="max-height:165px;margin-top:7px">
          {#each available as llm (llm.key)}
            <label class="checkbox-row"><input type="checkbox" checked={selectedKeys.includes(llm.key)} disabled={selectedKeys.length >= 20 && !selectedKeys.includes(llm.key)} onchange={(e) => selectedKeys = e.currentTarget.checked ? [...selectedKeys, llm.key] : selectedKeys.filter((v) => v !== llm.key)}/>
              <span class="row-main"><strong>{llm.name}</strong><small>{llm.provider} · {llm.model}</small></span>
            </label>
          {/each}
        </div><p class="hint">{selectedKeys.length} selected. Selected model configurations will be added to the new project.</p>{/if}
      </div>
    {/if}
    <div class="divider"></div>
    <h3 style="margin:0;font-size:13px">Project Configuration</h3>
    <div class="form-grid">
      <label class="label">Target Environment<select bind:value={form.target_environment}><option>Production</option><option>Testing</option><option>Development</option></select></label>
      <label class="label">Risk Level<select bind:value={form.risk_level}><option>Low</option><option>Medium</option><option>High</option></select></label>
      <label class="label">Attack Mode<select bind:value={form.attack_mode}><option>Conservative</option><option>Moderate</option><option>Aggressive</option></select></label>
      <label class="label">Report Format<select bind:value={form.report_format}><option>PDF</option><option>HTML</option><option>PDF and HTML</option><option>XML</option></select></label>
    </div>
    {#if serverError}<p class="notice error" role="alert">{serverError}</p>{/if}
    <footer class="modal-footer"><button class="btn" type="button" disabled={saving} onclick={onClose}>Cancel</button><button class="btn primary" type="submit" disabled={saving}>{saving ? 'Saving Project...' : isEditing ? 'Save Project Changes' : 'Create Project'}</button></footer>
  </form>
</Modal>
