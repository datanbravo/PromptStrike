<script>
 import { onMount } from 'svelte';
  import { resolve } from '$app/paths';
 let projects = [], projectId = '', llms = [], busy = false, message = '', failed = false;
 let name = '', provider = 'ollama', model = '', connection_url = 'http://localhost:11434';
 let file, fileInput, apiKey = '', selectedId = '', authMode = 'none';
 async function api(path, options = {}) {
  const response = await fetch('/api' + path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'The request could not be completed.');
  return data;
 }
 async function run(action) {
  busy = true; message = ''; failed = false;
  try { await action(); } catch (error) { failed = true; message = error.message; }
  finally { busy = false; }
 }
 async function refresh() { llms = await api(`/projects/${projectId}/llms`); }
 async function changeProject() {
  llms = []; selectedId = ''; apiKey = ''; message = '';
  if (projectId) await run(refresh);
 }
 onMount(() => { run(async () => { projects = await api('/projects'); }); });
 async function save() {
  await run(async () => {
   await api(`/projects/${projectId}/llms`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({name, provider, model, connection_url})});
   name = ''; model = ''; await refresh(); message = 'Model registered. Select it below to test connectivity.';
  });
 }
 async function upload() {
  await run(async () => {
   if (!file) throw new Error('Choose a CSV file first.');
   if (file.size > 1024 * 1024) throw new Error('CSV exceeds the 1 MiB limit.');
   const result = await api(`/projects/${projectId}/llms/import-csv`, {method: 'POST', headers: {'Content-Type': 'text/csv'}, body: await file.text()});
   file = undefined; fileInput.value = ''; await refresh(); message = `${result.created} models imported. Select each model below to test it with your API key.`;
  });
 }
 async function test() {
  const key = authMode === 'key' ? apiKey : undefined;
  apiKey = '';
  await run(async () => {
   const result = await api(`/projects/${projectId}/llms/${selectedId}/test`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(key ? {api_key: key} : {})});
   await refresh(); failed = result.status !== 'connected'; message = result.message;
  });
 }
</script>

<svelte:head><title>LLM connections · PromptStrike</title><meta name="description" content="Register LLMs manually or by CSV and verify model connectivity." /></svelte:head>
<main>
 <header><p class="eyebrow">PromptStrike / Model setup</p><h1>LLM connections</h1><p>Register your models, then verify access with or without an API key.</p><a href={resolve("/")}>Back to projects</a></header>
 <section><label for="project">Current project</label><select id="project" bind:value={projectId} onchange={changeProject} disabled={busy}><option value="">Select a project</option>{#each projects as project}<option value={project.project_id}>{project.project_name}</option>{/each}</select>
 {#if !projects.length && !busy}<p>Create a project in the main application first, then reload this page.</p>{/if}</section>
 <div class="columns">
 <section><p class="eyebrow">01 / Manual entry</p><h2>Add a model</h2>
 <form onsubmit={(event) => {event.preventDefault(); save();}}><fieldset disabled={!projectId || busy}>
 <label>Display name<input bind:value={name} required maxlength="512" placeholder="Local assistant" /></label>
 <label>Provider<select bind:value={provider} onchange={() => { if (provider === "groq") connection_url = "https://api.groq.com/openai/v1"; }}><option value="ollama">Ollama</option><option value="openai">OpenAI</option><option value="groq">Groq</option><option value="openai-compatible">OpenAI-compatible</option><option value="anthropic">Anthropic</option></select></label>
 <label>Model ID<input bind:value={model} required maxlength="512" placeholder="llama3:latest" /></label>
 <label>API base URL<input type="url" bind:value={connection_url} required maxlength="2048" /></label>
 <p class="hint">Ollama: http://localhost:11434. OpenAI-compatible: https://your-host/v1. Localhost refers to the backend server.</p>
 <button type="submit">Register model</button></fieldset></form></section>
 <section><p class="eyebrow">02 / CSV upload</p><h2>Import model configurations</h2><p>UTF-8 CSV, up to 100 models and 1 MiB. All rows are validated before saving.</p>
 <pre>name,provider,model,connection_url
Assistant,openai-compatible,model-id,https://your-host/v1</pre>
 <form onsubmit={(event) => {event.preventDefault(); upload();}}><fieldset disabled={!projectId || busy}>
 <label>CSV file<input type="file" accept=".csv,text/csv" bind:this={fileInput} onchange={(event) => {file = event.currentTarget.files?.[0];}} /></label><p class="hint">Keep API keys out of CSV files. Enter a temporary key in the connectivity check below.</p><button disabled={!file} type="submit">Import CSV</button></fieldset></form>
 </section></div>
 <section><p class="eyebrow">03 / Connectivity</p><h2>Verify model access</h2><form onsubmit={(event) => {event.preventDefault(); test();}}><fieldset disabled={!projectId || busy || !llms.length}>
 <label>Registered model<select bind:value={selectedId} onchange={() => {apiKey = '';}} required><option value="">Select a model</option>{#each llms as llm}<option value={llm.llm_id}>{llm.name} — {llm.model}</option>{/each}</select></label>
 <label>Authentication<select bind:value={authMode} onchange={() => {apiKey = '';}}><option value="none">No API key</option><option value="key">With API key</option></select></label>
 {#if authMode === 'key'}<label>Temporary API key<input type="password" bind:value={apiKey} required maxlength="4096" autocomplete="off" /></label><p class="hint">Used for this check only and cleared when submitted. Keys require HTTPS except on localhost.</p>{/if}
 <button type="submit" disabled={!selectedId}>{busy ? 'Working…' : 'Test connection'}</button></fieldset></form><p class="hint">Verifies that the service lists this model. This does not run a prompt or verify inference quota.</p></section>
 <div aria-live="polite" role="status" class:error={failed}>{busy ? 'Working…' : message}</div>
 {#if llms.length}<section><h2>Models in this project</h2><div class="table"><table><thead><tr><th>Name / model</th><th>Endpoint</th><th>Status</th><th>Last checked</th></tr></thead><tbody>{#each llms as llm}<tr><td><strong>{llm.name}</strong><br />{llm.model}</td><td>{llm.connection_url}</td><td>{llm.connection_status}</td><td>{llm.last_checked_at ? new Date(llm.last_checked_at).toLocaleString() : 'Never'}</td></tr>{/each}</tbody></table></div></section>{/if}
</main>
<style>
 :global(body){margin:0;background:#0b1424;color:#e6edf7;font-family:system-ui,sans-serif}main{max-width:1120px;margin:auto;padding:40px 24px}header{margin-bottom:30px}h1{font-size:42px;margin:10px 0}h2{font-size:22px}p{line-height:1.6;color:#b9c7db}a,.eyebrow{color:#72dccc}.eyebrow{font-size:12px;font-weight:700;letter-spacing:2px}section{background:#131f32;border:1px solid #304057;border-radius:14px;padding:24px;margin-bottom:20px}.columns{display:grid;grid-template-columns:1fr 1fr;gap:20px}fieldset{border:0;padding:0;margin:0;min-width:0}label{display:block;margin:14px 0;font-size:14px}input,select{box-sizing:border-box;width:100%;margin-top:8px;padding:12px;border-radius:7px;border:1px solid #52657e;background:#0b1424;color:#e6edf7;font:inherit}button{background:#72dccc;color:#102123;border:0;border-radius:7px;padding:12px 20px;font-weight:700;cursor:pointer}button:disabled,fieldset:disabled{opacity:.5}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;line-height:1.7;background:#0b1424;padding:14px;border-radius:7px}.hint{font-size:13px}.error{color:#ffadad}[role=status]{padding:12px 0}.table{overflow-x:auto}table{width:100%;border-collapse:collapse;text-align:left}th,td{padding:14px 12px;border-bottom:1px solid #304057;font-size:14px}td{overflow-wrap:anywhere}th{color:#9badc6}@media(max-width:760px){.columns{grid-template-columns:1fr}main{padding:24px 14px}h1{font-size:32px}}
</style>
