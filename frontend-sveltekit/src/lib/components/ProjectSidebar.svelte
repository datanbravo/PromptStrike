<script>
  import { resolve } from "$app/paths";

  let { projectId = "", active = "info" } = $props();

  const infoUrl = $derived(
    projectId
      ? resolve("/projects/[id]", { id: String(projectId) })
      : resolve("/"),
  );

  const attacksUrl = $derived(
    projectId
      ? `${resolve("/attacks")}?project=${encodeURIComponent(String(projectId))}`
      : resolve("/attacks"),
  );
</script>

<nav class="project-sidebar" aria-label="Project navigation">
  <a
    href={infoUrl}
    class:active={active === "info"}
    aria-current={active === "info" ? "page" : undefined}
  >
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v5M12 8h.01" />
    </svg>
    <span>Project Info</span>
  </a>

  <a
    href={attacksUrl}
    class:active={active === "attacks"}
    aria-current={active === "attacks" ? "page" : undefined}
  >
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="9" />
      <circle cx="12" cy="12" r="5" />
      <circle cx="12" cy="12" r="1.5" />
    </svg>
    <span>Attack Configuration</span>
  </a>

  <button
    type="button"
    disabled
    title="Live attack monitoring is awaiting the execution API"
  >
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M2 12h4l3-7 5 14 3-7h5" />
    </svg>
    <span>Active Attacks</span>
  </button>

  <button
    type="button"
    disabled
    title="Results View is awaiting Team 14 integration"
  >
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M4 20V10M10 20V5M16 20v-9M22 20V3" />
      <path d="M2 21h20" />
    </svg>
    <span>Results</span>
  </button>

  <button
    type="button"
    disabled
    title="Report View is awaiting Team 13 integration"
  >
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M6 2h8l5 5v15H6z" />
      <path d="M14 2v6h5M9 12h7M9 16h7" />
    </svg>
    <span>Report</span>
  </button>
</nav>

<style>
  .project-sidebar {
    display: flex;
    flex-direction: column;
    flex: 0 0 220px;
    box-sizing: border-box;
    width: 220px;
    min-height: 100%;
    gap: 7px;
    padding: 20px 12px;
    background: var(--shell);
    border-right: 1px solid var(--border);
  }

  .project-sidebar a,
  .project-sidebar button {
    display: flex;
    align-items: center;
    gap: 13px;
    width: 100%;
    min-height: 43px;
    box-sizing: border-box;
    padding: 10px 12px;
    border: 1px solid transparent;
    border-radius: 10px;
    background: transparent;
    color: var(--muted);
    font: inherit;
    font-size: 12px;
    font-weight: 600;
    text-decoration: none;
    text-align: left;
    cursor: pointer;
    transition:
      background 0.15s,
      color 0.15s,
      border-color 0.15s;
  }

  .project-sidebar a:hover {
    background: color-mix(in srgb, var(--accent) 10%, var(--surface));
    color: var(--text);
  }

  .project-sidebar a.active {
    background: color-mix(in srgb, var(--accent) 15%, var(--surface));
    border-color: color-mix(in srgb, var(--accent) 35%, var(--border));
    color: var(--accent);
    box-shadow: inset 3px 0 var(--accent);
  }

  .project-sidebar svg {
    width: 19px;
    height: 19px;
    flex: none;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.8;
    stroke-linecap: round;
    stroke-linejoin: round;
  }

  .project-sidebar button:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }

  .project-sidebar span {
    white-space: nowrap;
  }

  @media (max-width: 700px) {
    .project-sidebar {
      width: 100%;
      min-height: auto;
      flex: none;
      flex-direction: row;
      overflow-x: auto;
      gap: 4px;
      padding: 10px;
      border-right: none;
      border-bottom: 1px solid var(--border);
    }

    .project-sidebar a,
    .project-sidebar button {
      width: auto;
      flex: none;
      padding: 9px;
    }

    .project-sidebar span {
      font-size: 11px;
    }
  }
</style>