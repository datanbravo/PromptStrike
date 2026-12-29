<script>
  import { onMount } from "svelte";
  import { resolve } from "$app/paths";
  import "../lib/styles.css";
  import "../lib/polish.css";
  import "../lib/layout-refinements.css";
  import brandMark from "../lib/assets/promptstrike-mark.png";

  let { children } = $props();
  let theme = $state("dark");
  let systemStatus = $state("Checking system");
  let systemConnected = $state(false);

  function chooseTheme(next, event) {
    theme = next;
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("promptstrike.theme", next);
    } catch {
      /* Local preference may be disabled. */
    }
    event?.currentTarget?.closest(".analyst-menu")?.removeAttribute("open");
  }

  onMount(() => {
    try {
      theme =
        localStorage.getItem("promptstrike.theme") === "light"
          ? "light"
          : "dark";
    } catch {
      theme = "dark";
    }
    document.documentElement.dataset.theme = theme;

    // The indicator is based on the API response, not an assumed online state.
    let alive = true;
    async function checkHealth() {
      const paths = ["/api/health", "/health", "/api/projects"];
      for (const path of paths) {
        try {
          const controller = new AbortController();
          const timer = setTimeout(() => controller.abort(), 4000);
          let response;
          try {
            response = await fetch(path, {
              signal: controller.signal,
              headers: { Accept: "application/json" },
            });
          } finally {
            clearTimeout(timer);
          }
          if (!response.ok) continue;
          const data = await response.json();
          if (!alive) return;
          const ok =
            path === "/api/projects"
              ? Array.isArray(data) || Array.isArray(data?.projects)
              : data?.status === "ok" || data?.status === "healthy";
          const dbOk =
            !("database" in data) ||
            ["connected", "ok", "healthy"].includes(data.database);
          systemConnected = Boolean(ok && dbOk);
          systemStatus = systemConnected
            ? "System Active"
            : "System Unavailable";
          return;
        } catch {
          /* Try the other supported health route. */
        }
      }
      if (alive) {
        systemConnected = false;
        systemStatus = "System Unavailable";
      }
    }
    checkHealth();
    const interval = setInterval(checkHealth, 30000);
    return () => {
      alive = false;
      clearInterval(interval);
    };
  });
</script>

<svelte:head>
  <title>PromptStrike | Security Assessment Console</title>
  <meta
    name="description"
    content="PromptStrike LLM security assessment console"
  />
</svelte:head>
<a class="skip-link" href="#main-content">Skip to main content</a>
<div class="app-shell">
  <div class="app-frame">
    <header class="topbar">
      <a
        class="branding"
        href={resolve("/")}
        aria-label="Return to PromptStrike Dashboard"
      >
        <img
          class="brand-logo-image"
          src={brandMark}
          alt=""
          width="58"
          height="40"
        />
        <span
          ><span class="brand-main">PromptStrike</span><br /><span
            class="brand-sub">Security Assessment Console</span
          ></span
        >
      </a>
      <div class="global-actions">
        <span
          class:available={systemConnected}
          class="system-indicator"
          role="status"
          aria-live="polite"
          ><span class="system-indicator-dot" aria-hidden="true"
          ></span>{systemStatus}</span
        >
        <details class="analyst-menu">
          <summary
            class="analyst-avatar"
            aria-label="Analyst options and display preferences"
            title="Analyst preferences">A</summary
          >
          <div class="analyst-menu-content">
            <div class="analyst-menu-identity">Analyst preferences</div>
            <details class="appearance-section">
              <summary class="appearance-trigger">
                <span>Appearance</span><span
                  class="appearance-chevron"
                  aria-hidden="true">▾</span
                >
              </summary>
              <div class="appearance-options">
                <button
                  type="button"
                  class:current={theme === "light"}
                  onclick={(event) => chooseTheme("light", event)}
                  aria-pressed={theme === "light"}>Light mode</button
                >
                <button
                  type="button"
                  class:current={theme === "dark"}
                  onclick={(event) => chooseTheme("dark", event)}
                  aria-pressed={theme === "dark"}>Dark mode</button
                >
              </div>
            </details>
          </div>
        </details>
      </div>
    </header>
    <main id="main-content" class="content" tabindex="-1">
      {@render children()}
    </main>
  </div>
</div>
