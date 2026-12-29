<script>
  import { onMount } from 'svelte';
  import { capabilities } from '../api/capabilities.js';
  import { apiRequest } from '../api/client.js';
  import { compactError, dateLabel } from '../util.js';
  let { projectId, analyst = '' } = $props();
  let items=$state([]),content=$state(''),error=$state(''),success=$state(''),busy=$state(false),ready=$state(false),loading=$state(true);
  const path=$derived(`/api/projects/${encodeURIComponent(String(projectId))}/notes`);
  async function reload(){
    if (!ready)return;
    try{const value=await apiRequest(path);items=Array.isArray(value)?value:value?.notes??[];error='';}
    catch(e){error=compactError(e);}finally{loading=false;}
  }
  onMount(async()=>{const c=await capabilities();ready=Boolean(c.notesApi);if(ready)await reload();else loading=false;});
  async function add(e){e.preventDefault();if(!ready||!content.trim()||busy)return;
    busy=true;error='';try{await apiRequest(path,{method:'POST',body:{note_text:content,analyst_initials:analyst}});
      content='';success='Project note saved.';await reload();}catch(e){error=compactError(e);}finally{busy=false;}
  }
</script>
<div class="two-col">
  <section class="panel"><div class="panel-head"><h2>Add New Note</h2></div><div class="panel-content">
    <form class="form-stack" onsubmit={add}>
      <label class="label">Enter your note here...<textarea rows="6" bind:value={content} placeholder="Record assessment notes or follow-up actions"></textarea></label>
      <p class="hint">Analyst: {analyst || 'Unassigned'}. Saved notes are linked to the project and include a timestamp.</p>
      {#if error}<div class="notice error">{error}</div>{/if}
      {#if success}<div class="notice success">{success}</div>{/if}
      <button type="submit" class="btn primary" disabled={!ready||!content.trim()||busy}>+ Add Note</button>
      {#if !ready}<p class="notice warning">Persistent project notes are unavailable until the project-scoped Notes API is implemented.</p>{/if}
    </form>
  </div></section>
  <section class="panel"><div class="panel-head"><h2>Previous Notes</h2></div><div class="panel-content">
    {#if loading}<p role="status">Loading project notes...</p>
    {:else if !ready}<p class="hint">No shared project notes service connected. Browser-only notes are not used for assessment evidence.</p>
    {:else if !items.length}<p class="hint">No previous notes for this project.</p>
    {:else}<div class="scroll-area">{#each items as note,i(note.note_id||i)}
      <article class="well-card" style="margin-bottom:8px"><div class="card-row" style="border:0;padding:0"><strong>{note.analyst_initials||note.author||'Analyst'}</strong><small class="hint">{dateLabel(note.created_at)}</small></div><div class="pre-box">{note.note_text??note.content??''}</div></article>
    {/each}</div>{/if}
  </div></section>
</div>
