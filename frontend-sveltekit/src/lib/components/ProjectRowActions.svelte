<script>
  import { deleteProject, getProject } from "../api/projects.js";

  let { project } = $props();

  let confirmDelete = $state(false);
  let busy = $state(false);
  let error = $state("");

  async function downloadProject() {
    if (busy) return;

    busy = true;
    error = "";

    try {
      const details = await getProject(project.project_id);

      const exportData = {
        format: "promptstrike-project-snapshot-v1",
        exported_at: new Date().toISOString(),
        note: "Project details and LLM connections only. Attack results and templates are not included.",
        project: details,
      };

      const blob = new Blob([JSON.stringify(exportData, null, 2)], {
        type: "application/json",
      });

      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");

      const safeName = project.project_name
        .replace(/[^a-z0-9_-]+/gi, "-")
        .slice(0, 60);

      link.href = url;
      link.download = `${safeName || "project"}.json`;

      document.body.appendChild(link);
      link.click();
      link.remove();

      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      error = err.message || "Download failed.";
    } finally {
      busy = false;
    }
  }

  async function removeProject() {
    if (busy) return;

    busy = true;
    error = "";

    try {
      await deleteProject(project.project_id);

      if (
        sessionStorage.getItem("promptstrike.dashboardProject") ===
        String(project.project_id)
      ) {
        sessionStorage.removeItem("promptstrike.dashboardProject");
      }

      window.location.reload();
    } catch (err) {
      error = err.message || "Unable to delete project.";
      busy = false;
    }
  }
</script>

<div class="actions">
  <button
    type="button"
    class="icon-button download"
    title="Download project details"
    aria-label={`Download ${project.project_name}`}
    disabled={busy}
    onclick={downloadProject}
  >
    <svg
      viewBox="0 0 24 24"
      width="17"
      height="17"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <path d="M12 3v12m0 0 5-5m-5 5-5-5M4 17v3h16v-3" />
    </svg>
  </button>

  <button
    type="button"
    class="icon-button delete"
    title="Delete project"
    aria-label={`Delete ${project.project_name}`}
    disabled={busy}
    onclick={() => {
      error = "";
      confirmDelete = true;
    }}
  >
    <svg
      viewBox="0 0 24 24"
      width="17"
      height="17"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <path d="M4 7h16M10 3h4M6 7l1 14h10l1-14M10 11v6m4-6v6" />
    </svg>
  </button>
</div>

{#if error && !confirmDelete}
  <small class="error" role="alert">{error}</small>
{/if}

{#if confirmDelete}
  <div class="backdrop">
    <section
      class="dialog"
      role="dialog"
      aria-modal="true"
      aria-labelledby="delete-project-title"
    >
      <h2 id="delete-project-title">Delete Project?</h2>

      <p>
        You are about to permanently delete
        <strong>{project.project_name}</strong>.
      </p>

      <p class="warning">This action cannot be undone.</p>

      {#if error}
        <p class="error" role="alert">{error}</p>
      {/if}

      <div class="dialog-actions">
        <button
          type="button"
          class="cancel-button"
          disabled={busy}
          onclick={() => (confirmDelete = false)}
        >
          Cancel
        </button>

        <button
          type="button"
          class="confirm-button"
          disabled={busy}
          onclick={removeProject}
        >
          {busy ? "Deleting..." : "Delete Project"}
        </button>
      </div>
    </section>
  </div>
{/if}

<style>
  .actions {
    display: flex;
    align-items: center;
    gap: 5px;
  }

  .icon-button {
    display: grid;
    place-items: center;
    width: 32px;
    height: 32px;
    border: 1px solid transparent;
    border-radius: 7px;
    background: transparent;
    cursor: pointer;
    transition:
      background 0.15s,
      border-color 0.15s;
  }

  .download {
    color: var(--accent);
  }

  .download:hover {
    background: rgba(35, 124, 255, 0.13);
    border-color: var(--accent);
  }

  .delete {
    color: #ff6676;
  }

  .delete:hover {
    background: rgba(255, 102, 118, 0.12);
    border-color: #ff6676;
  }

  .icon-button:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }

  .backdrop {
    position: fixed;
    inset: 0;
    z-index: 2000;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 20px;
    background: rgba(0, 0, 0, 0.7);
  }

  .dialog {
    width: 100%;
    max-width: 420px;
    padding: 25px;
    border: 1px solid var(--border);
    border-radius: 14px;
    background: var(--surface);
    color: var(--text);
    box-shadow: 0 15px 50px rgba(0, 0, 0, 0.35);
  }

  .dialog h2 {
    margin: 0 0 15px;
    font-size: 19px;
  }

  .dialog p {
    font-size: 13px;
    line-height: 1.6;
  }

  .warning,
  .error {
    color: #ff858c;
  }

  .dialog-actions {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
    margin-top: 24px;
  }

  .cancel-button,
  .confirm-button {
    padding: 10px 15px;
    border-radius: 8px;
    font-size: 12px;
    cursor: pointer;
  }

  .cancel-button {
    background: var(--shell);
    border: 1px solid var(--border);
    color: var(--text);
  }

  .confirm-button {
    background: #c43a48;
    border: none;
    color: #fff;
  }

  .confirm-button:disabled,
  .cancel-button:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
</style>