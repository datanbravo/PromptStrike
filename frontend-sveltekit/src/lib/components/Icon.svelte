<script>
  let { name = "info", size = "" } = $props();
</script>

<svg
  class:sm={size === "sm"}
  class="icon"
  viewBox="0 0 24 24"
  aria-hidden="true"
>
  {#if name === "folder"}<path d="M3 7h7l2 2h9v11H3zM3 7V4h7l2 3" />
  {:else if name === "info"}<circle cx="12" cy="12" r="9" /><path
      d="M12 11v5M12 8h.01"
    />
  {:else if name === "target"}<circle cx="12" cy="12" r="9" /><circle
      cx="12"
      cy="12"
      r="5"
    /><circle cx="12" cy="12" r="1.5" />
  {:else if name === "activity"}<path d="M2 12h5l3-8 5 16 3-8h4" />
  {:else if name === "chart"}<path d="M3 3v18h18M7 17v-5M12 17V7M17 17v-8" />
  {:else if name === "file"}<path d="M6 2h8l5 5v15H6zM14 2v6h5M9 12h7M9 16h7" />
  {:else if name === "plus"}<path d="M12 5v14M5 12h14" />
  {:else if name === "download"}<path d="M12 3v12m-5-5 5 5 5-5M4 17v4h16v-4" />
  {:else if name === "trash"}<path
      d="M4 7h16M10 3h4M6 7l1 14h10l1-14M10 11v6m4-6v6"
    />
  {:else if name === "edit"}<path d="m4 20 4-.9L20 7l-4-4L4 15zM14 5l4 4" />
  {:else if name === "refresh"}<path
      d="M20 11a8 8 0 0 0-14-5L3 9M3 4v5h5M4 13a8 8 0 0 0 14 5l3-3M16 15h5v5"
    />
  {:else if name === "back"}<path d="M19 12H5m7-7-7 7 7 7" />
  {:else if name === "check"}<path d="m5 12 5 5L20 7" />
  {:else if name === "alert"}<path d="M12 3 2 21h20zM12 9v5M12 18h.01" />
  {:else if name === "shield"}<path
      d="m12 2 9 4v6c0 5-4 9-9 10-5-1-9-5-9-10V6z"
    />
  {:else if name === "search"}<circle cx="11" cy="11" r="7" /><path
      d="m16 16 5 5"
    />
  {:else if name === "settings"}<circle cx="12" cy="12" r="3" /><path
      d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"
    />
  {:else if name === "sun"}<circle cx="12" cy="12" r="4" /><path
      d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l2 2m10 10 2 2M19 5l-2 2M7 17l-2 2"
    />
  {:else if name === "moon"}<path d="M20 15a8 8 0 0 1-11-11A8 8 0 1 0 20 15" />
  {:else if name === "loader"}<circle
      cx="12"
      cy="12"
      r="9"
      stroke-dasharray="34 25"
    />
  {:else if name === "play"}<path d="m7 4 14 8-14 8z" />
  {:else if name === "x"}<path d="M5 5l14 14M19 5 5 19" />
  {:else if name === "bolt"}<path d="m13 2-9 12h7l-1 8 10-12h-7z" />
  {:else}<circle cx="12" cy="12" r="9" /><path d="M12 11v5M12 8h.01" />{/if}
</svg>