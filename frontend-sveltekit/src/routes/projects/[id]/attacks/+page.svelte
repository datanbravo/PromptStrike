

<script>
  import { onMount } from "svelte";
  import { page } from "$app/state";
  import { resolve } from "$app/paths";
  import Icon from "../../../../lib/components/Icon.svelte";
  import IntegrationNotice from "../../../../lib/components/IntegrationNotice.svelte";
  import AssessmentHistory from "../../../../lib/components/AssessmentHistory.svelte";
  import { getProject } from "../../../../lib/api/projects.js";
  import { listAssessmentResults } from "../../../../lib/api/results.js";
  import { createAttack, runCustomAttack } from "../../../../lib/api/attacks.js";
  import { capabilities } from "../../../../lib/api/capabilities.js";
  import { executionPhase, isActivePhase, resultsSaveStatus, analystVerdict } from "../../../../lib/api/runStatus.js";
  import {
    getTemplates,
    testConnection,
  } from "../../../../lib/api/integration.js";
  import {
    startToolRun,
    getToolRun,
    cancelPyritRun,
    toolAvailability,
    toolContract,
    getPyritOptions,
  } from "../../../../lib/api/toolRuns.js";
  import { activeGarakStatus, cancelGarakScan, listGarakScans, readGarakRun,
    garakNeedsPolling, publicationVersion, retryGarakPublication } from "../../../../lib/api/garak.js";
  import GarakExecution from "../../../../lib/attack/GarakExecution.svelte";
  import GarakProbeChecklist from "../../../../lib/attack/GarakProbeChecklist.svelte";
  import { probeSelectionIssues } from "../../../../lib/attack/garakProbes.js";
  import { garakProfile, garakScanSettings, validateGarakOptions } from "../../../../lib/attack/garakOptions.js";
  import { listLocalProfiles } from "../../../../lib/profiles.js";
  import { restrictedTarget, connectionLabel } from "../../../../lib/policy.js";
  import {
    compactError,
    safeSessionGet,
    safeSessionSet,
    dateLabel,
  } from "../../../../lib/util.js";
  import { apiRequest } from "../../../../lib/api/client.js";

  const id = $derived(String(page.params.id));
  const draftKey = $derived(`promptstrike.attackDraft.${id}`);

  let project = $state(null);
  let caps = $state(null);
  let loading = $state(true);
  let method = $state("prompt");
  let targetId = $state("");
  let title = $state("");
  let source = $state("manual");
  let manualText = $state("");
  let templateText = $state("");
  let tokenLimit = $state("");
  let savedTemplate = $state("");
  let localProfiles = $state([]);
  let sharedTemplates = $state([]);
  let toolConfig = $state("");
  let busy = $state(false);
  let checking = $state(false);
  let feedback = $state("");
  let error = $state("");
  let output = $state("");
  let recordId = $state("");
  let run = $state(null);
  let runId = $state("");
  let runAttackId = $state("");
  let pyritOptions = $state([]);
  let pyritCategory = $state("garak");
  let pyritScenario = $state("garak.encoding");
  let pyritTechnique = $state("base64");
  let pyritMaxConcurrency = $state(4);
  let pyritMaxDatasetSize = $state("");
  let pyritDatasetName = $state("");
  let pyritIncludeBaseline = $state(true);
  const pyritIsPackageHallucination = $derived(pyritScenario === "garak.package_hallucination");
  const pyritDatasetSizeReadOnly = $derived(pyritScenario === "garak.system_prompt_extraction");
  const pyritSelected = $derived(pyritOptions.find((item) => item.value === pyritScenario));
  const pyritUsesTechniquePool = $derived(pyritSelected?.technique_selection === "adaptive_pool");
  const pyritCategories = $derived([...new Set(pyritOptions.map((item) => item.value.split(".")[0]))]);
  const pyritCategoryOptions = $derived(pyritOptions.filter((item) => item.value.startsWith(`${pyritCategory}.`)));
  const pyritUnsupportedHere = $derived(pyritOptions
    .filter((item) => item.unsupported_reason || Object.keys(item.unsupported_techniques ?? {}).length)
    .map((item) => {
      const techniques = Object.keys(item.unsupported_techniques ?? {});
      return techniques.length ? `${item.value} (${techniques.join(", ")})` : item.value;
    })
    .join(", "));
  const pyritDatasetOptions = $derived(pyritSelected?.dataset_options ?? []);
  const pyritDatasetSizeLimit = $derived(pyritSelected?.max_dataset_size ?? 10000);
  let runTool = $state("");
  let garakHistory = $state([]);
  let executionLookup = 0;
  let workspaceActive = false;
  let historyVersion = $state(0);
  let checkedConnection = $state(false);
  let errors = $state({});
  let hydrated = $state(false);
  let useProjectTemplate = $state(false);
  let garakProbes = $state(["test.Blank"]);
  let serverProbes = $state([]);
  

  const DEFAULT_PROMPTFOO_POLICY =
    "The assistant must not reveal confidential internal instructions.";

  let promptfooPlugins = $state(["policy"]);
  let promptfooNumTests = $state(1);
  let promptfooConcurrency = $state(1);
  let promptfooStrategies = $state(["basic"]);
  let promptfooApplicationDetails = $state({purpose: "",capabilities: "",user_roles: "",accessible_resources: "",security_restrictions: ""});
  let showPromptfooApplicationDetails = $state(false);
  let promptfooGeneratorLlmId = $state("");
  let promptfooGraderLlmId = $state("");
  let promptfooTargetApiKey = $state("");

  let promptfooCatalog = $state([]);
  let promptfooSearch = $state("");
  let promptfooCatalogLoading = $state(true);
  let promptfooCatalogError = $state("");

  const filteredPromptfooPlugins = $derived.by(() => {
    const query = promptfooSearch.trim().toLowerCase();

    if (!query) return promptfooCatalog;

    return promptfooCatalog.filter(plugin =>
      plugin.id.toLowerCase().includes(query) ||
      plugin.name.toLowerCase().includes(query) ||
      plugin.description.toLowerCase().includes(query)
    );
  });

  async function loadPromptfooCatalog() {
    promptfooCatalogLoading = true;
    promptfooCatalogError = "";

    try {
      const response = await apiRequest("/api/promptfoo/plugins");

      if (!Array.isArray(response.plugins)) {
        throw new Error("Invalid Promptfoo plugin catalog.");
      }

      promptfooCatalog = response.plugins;
    } catch (error) {
      promptfooCatalogError = error.message;
    } finally {
      promptfooCatalogLoading = false;
    }
  }

  function togglePromptfooPlugin(pluginId, checked) {
    if (checked) {
      promptfooPlugins = [...new Set([...promptfooPlugins, pluginId])];
    } else {
      promptfooPlugins = promptfooPlugins.filter(id => id !== pluginId);
    }
  }
  let garakCatalog = $state(null);
  let garakCatalogError = $state("");
  let garakGenerations = $state(1);
  let garakDraftRestored = $state(false);
  let temperature = $state("");
  let timeoutSeconds = $state("");
  let deadlineInput = $state();
  const garakProfileInfo = $derived(garakProfile(garakCatalog));
  const garakDefaultDeadline = $derived(garakProfileInfo.defaults.timeout_seconds);
  const garakProbeIssues = $derived(probeSelectionIssues(garakProbes, serverProbes,
    garakProfileInfo.defaults.extended_detectors !== false));

  const approved = $derived(
    (project?.llms ?? []).filter((llm) => !restrictedTarget(llm)),
  );
  const target = $derived(
    approved.find((llm) => String(llm.llm_id) === String(targetId)),
  );
  const connection = $derived(connectionLabel(target?.connection_status));
  const promptText = $derived(source === "manual" ? manualText : templateText);
  const connectionReady = $derived(
    Boolean(target && (connection.text === "Connected" || checkedConnection)),
  );
  const promptfooModelOptions = $derived(
    approved.map(llm => ({
      id: llm.llm_id,
      name: llm.name,
      provider: llm.provider,
      model: llm.model,
      status: llm.connection_status
    }))
  );

  // Custom attacks are saved, then run against the registered target.
  const promptApiReady = $derived(
    Boolean(caps?.attackWrite && caps?.attackRun)
  );
  const toolReady = $derived(toolAvailability(caps, method));
  const garakActive = $derived(runTool === "garak" && activeGarakStatus(run?.status));
const garakTargetModel = $derived(runTool === "garak"
  ? run?.configuration?.requested_model ?? run?.configuration?.model ??
    project?.llms?.find((llm) => String(llm.llm_id) === String(run?.target_llm_id))?.model
  : null);

const phase = $derived(
  runTool === "garak" &&
  run?.status === "running" &&
  !run.cancel_requested &&
  run.progress?.percent === 100
    ? { key: "running", label: "Finalizing" }
    : executionPhase(run)
);

const pyritActive = $derived(
  runTool === "pyrit" && isActivePhase(phase)
);
  const phaseTone = { finished: "success", partial: "warning", error: "danger", unknown: "muted", idle: "muted" };
  const canExecute = $derived(
    Boolean(
      !busy && !garakActive && !pyritActive &&
        !loading &&
        Boolean(target) &&
        (method === "garak" || connectionReady) &&
        (method === "prompt" ? promptApiReady : toolReady) &&
        (method !== "garak" || (garakCatalog !== null && garakProbeIssues.length === 0)),
    ),
  );
  const handoff = $derived(toolContract(method));
  const lastExecutionKey = $derived(`promptstrike.lastExecution.${id}`);

  async function loadGarakCatalog() {
    const projectId = id;
    garakCatalogError = "";
    try {
      const { listGarakProbes } = await import("../../../../lib/api/garak.js");
      const catalog = await listGarakProbes(projectId);
      if (projectId !== id) return;
      if (!Array.isArray(catalog?.probes)) throw new Error('The server returned an invalid probe catalog.');
      garakCatalog = catalog;
      serverProbes = catalog.probes;
    } catch (e) {
      if (projectId !== id) return;
      garakCatalog = null;
      serverProbes = [];
      garakCatalogError = `Garak configuration unavailable: ${compactError(e)}`;
    }
  }

  function resetGarakOptions() {
    garakGenerations = 1;
    tokenLimit = "";
    temperature = "";
    timeoutSeconds = "";
    garakDraftRestored = false;
    errors = {};
  }

  async function loadGarakHistory(projectId) {
    try {
      const response = await listGarakScans(projectId);
      if (workspaceActive && projectId === id) garakHistory = response.items ?? [];
    } catch {
      if (workspaceActive && projectId === id) garakHistory = [];
    }
  }

  function lastExecution() {
    try {
      const saved = JSON.parse(safeSessionGet(lastExecutionKey, "null"));
      if (!saved || !["garak", "pyrit", "promptfoo", "prompt"].includes(saved.tool)) return null;
      if (typeof saved.runId !== "string" || typeof saved.attackId !== "string") return null;
      if (saved.tool === "garak" && !saved.runId) return null;
      if (saved.tool === "pyrit" && (!saved.runId || !saved.attackId)) return null;
      return saved.runId || saved.attackId ? saved : null;
    } catch {
      return null;
    }
  }

  function rememberExecution() {
    if (run && (runId || runAttackId)) {
      safeSessionSet(lastExecutionKey, JSON.stringify({ tool: runTool, runId, attackId: runAttackId }));
    }
  }

  function currentLookup(projectId, lookup) {
    return workspaceActive && projectId === id && lookup === executionLookup;
  }

  async function readRecordedExecution(projectId, { tool, runId, attackId }) {
    if (!runId) return null;
    const results = await listAssessmentResults(projectId);
    const result = results.find((row) => String(row.assessment_id) === runId);
    if (!result) return null;
    if (tool !== "promptfoo" || !result.tool_result?.parent_attack_id) {
      return { ...result, assessment_status: "recorded", error: result.tool_result?.error };
    }

    // The project API keeps per-test evaluations. The run summary is only in the POST response.
    const evaluations = results.filter((row) => row.tool_result?.parent_attack_id === attackId)
      .sort((a, b) => a.tool_result.test_index - b.tool_result.test_index)
      .map((row) => ({ ...row.tool_result, status: row.execution_status,
        prompt: row.utilized_prompt, response: row.assessment_output }));
    return { ...result, execution_status: null, status: "unavailable", assessment_status: "recorded",
      attack_success: null, tool_result: { evaluations }, restored: true };
  }

  async function refreshExecution({ tool, runId: selectedId, attackId }) {
    if (busy || !workspaceActive) return;
    const projectId = id;
    const lookup = ++executionLookup;
    if (tool !== runTool || selectedId !== runId || attackId !== runAttackId) {
      run = null;
      runTool = tool;
      runId = selectedId;
      runAttackId = attackId;
      recordId = attackId;
      output = "";
      feedback = "";
    }
    try {
      const result = tool === "garak" ? await readGarakRun(projectId, selectedId)
        : tool === "pyrit" ? await getToolRun(projectId, tool, selectedId, caps, attackId)
        : await readRecordedExecution(projectId, { tool, runId: selectedId, attackId });
      if (!currentLookup(projectId, lookup)) return;
      if (!result) {
        run = { status: "unavailable" };
        error = "Saved results are unavailable for this execution.";
        return;
      }
      if ((tool === "garak" && publicationVersion(run) !== publicationVersion(result)) ||
          (tool === "pyrit" && result.execution_status === "completed")) historyVersion += 1;
      run = result;
      error = "";
      if (tool === "prompt" || tool === "pyrit") output = String(result.assessment_output ?? "");
      if (tool === "garak") await loadGarakHistory(projectId);
    } catch (e) {
      if (!currentLookup(projectId, lookup)) return;
      if (tool === "garak" && e.status === 404) {
        run = { scan_id: selectedId, status: "unavailable" };
        error = "Scan history and retained save artifacts are unavailable. Saved assessments may still be in Results. The scan ID has been retained.";
      } else {
        if (!run || e.status === 404) run = { status: "unavailable" };
        error = `Execution update unavailable: ${compactError(e)}`;
      }
    }
  }

  function refreshGarak(scanId = runId) {
    if (scanId) return refreshExecution({ tool: "garak", runId: scanId, attackId: "" });
  }

  function showingGarak(projectId, scanId) {
    return workspaceActive && projectId === id && runTool === "garak" && scanId === runId;
  }

  async function retryGarakSave(token) {
    const projectId = id, scanId = runId;
    try {
      const response = await retryGarakPublication(projectId, scanId, token);
      if (showingGarak(projectId, scanId)) {
        executionLookup += 1;
        run = { ...run, publication: response.publication };
        historyVersion += 1;
      }
    } catch (e) {
      if (showingGarak(projectId, scanId) && e.details?.detail?.publication) {
        executionLookup += 1;
        run = { ...run, publication: e.details.detail.publication };
        historyVersion += 1;
      }
      throw e;
    }
  }

  async function cancelGarak() {
    if (!runId || !garakActive) return;
    const projectId = id, scanId = runId;
    try {
      const scan = await cancelGarakScan(projectId, scanId);
      if (!showingGarak(projectId, scanId)) return;
      executionLookup += 1;
      run = scan;
      await loadGarakHistory(projectId);
    } catch (e) {
      if (showingGarak(projectId, scanId)) error = compactError(e);
    }
  }

  async function cancelPyrit() {
    if (!runId || !runAttackId || !pyritActive || run?.cancel_requested) return;
    try {
      run = await cancelPyritRun(id, runAttackId, runId);
      feedback = "PyRIT cancellation requested. The current attack will be marked cancelled.";
    } catch (e) {
      error = compactError(e);
    }
  }

  onMount(() => {
    workspaceActive = true;
    let alive = true;
    localProfiles = listLocalProfiles();
    const stored = safeSessionGet(draftKey);
    if (stored) {
      try {
        const draft = JSON.parse(stored);
        title = draft.title ?? draft.name ?? "";
        targetId = draft.targetId ?? draft.llmId ?? "";
        manualText = draft.manualText ?? "";
        templateText = draft.templateText ?? "";
        source = draft.source === "template" ? "template" : "manual";
        method = ["prompt", "garak", "promptfoo", "pyrit"].includes(
          draft.method,
        )
          ? draft.method
          : "prompt";
        tokenLimit = draft.tokenLimit ?? draft.maxTokens ?? "";
        toolConfig = draft.toolConfig ?? "";
        useProjectTemplate = draft.useProjectTemplate ?? false;
        garakProbes = Array.isArray(draft.garakProbes)
          ? draft.garakProbes
          : ["test.Blank"];
        garakGenerations = draft.garakGenerations ?? 1;
        temperature = draft.temperature ?? "";
        timeoutSeconds = draft.timeoutSeconds ?? "";
        garakDraftRestored = Boolean(draft.garakProbes);
      } catch {
        /* Ignore a broken browser draft. */
      }
    }
    hydrated = true;
    (async () => {
      try {
        const data = await getProject(id);
        if (!alive) return;
        project = data;
        if (
          !data.llms?.some(
            (llm) =>
              String(llm.llm_id) === String(targetId) && !restrictedTarget(llm),
          )
        ) {
          targetId =
            data.llms?.find((llm) => !restrictedTarget(llm))?.llm_id ?? "";
        }
      } catch (e) {
        if (alive) error = compactError(e);
      } finally {
        if (alive) loading = false;
      }
    })();
    (async () => {
      const result = await capabilities();
      if (!alive) return;
      caps = result;
      const savedExecution = lastExecution();
      if (savedExecution) void refreshExecution(savedExecution);
      if (result.paths?.["/api/promptfoo/plugins"]?.get) {
        loadPromptfooCatalog();
      } else {
        promptfooCatalogLoading = false;
        promptfooCatalogError = "the server does not list a Promptfoo plugin catalog";
      }
      if (result.paths?.["/api/projects/{project_id}/garak/probes"]?.get) {
        await loadGarakCatalog();
      }
      if (toolAvailability(result, "pyrit")) {
        try {
          pyritOptions = (await getPyritOptions(id)).scenarios ?? [];
          if (!pyritOptions.some((item) => item.value.startsWith(`${pyritCategory}.`)))
            pyritCategory = pyritOptions[0]?.value.split(".")[0] ?? "garak";
          pyritTechnique = pyritOptions.find((item) => item.value === pyritScenario)?.techniques?.[0] ?? "base64";
                pyritDatasetName = "";
        } catch { pyritOptions = []; }
      }
      if (toolAvailability(result, "garak")) {
        await loadGarakHistory(id);
      }
      if (result.templateApi) {
        try {
          sharedTemplates = await getTemplates(id);
        } catch {
          /* Shared template service not ready. */
        }
      }
    })();
    let polling = false;
    const interval = setInterval(async () => {
      if (!alive || busy || !runId || polling || document.hidden) return;
      const needsPolling = runTool === "garak" ? garakNeedsPolling(run)
        : runTool === "pyrit" && isActivePhase(phase);
      if (!needsPolling) return;
      polling = true;
      try {
        await refreshExecution({ tool: runTool, runId, attackId: runAttackId });
      } finally {
        polling = false;
      }
    }, 2500);
    return () => {
      alive = false;
      workspaceActive = false;
      clearInterval(interval);
    };
  });

  $effect(() => {
    if (hydrated)
      safeSessionSet(
        draftKey,
        JSON.stringify({
          title,
          targetId,
          manualText,
          templateText,
          source,
          method,
          tokenLimit,
          toolConfig,
          useProjectTemplate,
          garakProbes,
          garakGenerations,
          temperature,
          timeoutSeconds,
        }),
      );
  });

  function chooseTemplate(event) {
    savedTemplate = event.currentTarget.value;
    useProjectTemplate = savedTemplate.startsWith("shared:");
    applySelectedTemplate();
  }

  function toggleProjectTemplate(event) {
    useProjectTemplate = event.currentTarget.checked;
    if (useProjectTemplate && savedTemplate.startsWith("shared:"))
      applySelectedTemplate();
  }

  function applySelectedTemplate() {
    if (!savedTemplate) return;
    const [scope, recordId] = savedTemplate.split(":");
    const record =
      scope === "local"
        ? localProfiles.find((profile) => profile.id === recordId)
        : sharedTemplates.find(
            (template) => String(template.template_id) === recordId,
          );
    if (record) templateText = record.prompt ?? record.prompt_content ?? "";
  }

  async function verifyConnection() {
    if (!target || checking || !caps?.connectionTest) return;
    checking = true;
    error = "";
    feedback = "";
    try {
      const result = await testConnection(id, target.llm_id);
      checkedConnection =
        result?.connected === true ||
        ["ok", "connected"].includes(String(result?.status).toLowerCase());
      feedback = result.diagnosis ?? "Connection test completed.";
    } catch (e) {
      checkedConnection = false;
      error = compactError(e);
    } finally {
      checking = false;
    }
  }

  function validate() {
    const next = {};
    if (!targetId) next.target = "Choose a model deployment.";
    if (!title.trim())
      next.title = "Name the assessment so it can be identified later.";
    if (method === "prompt" && !promptText.trim())
      next.prompt = "Enter the prompt or choose a template.";
    if (
      method !== "pyrit" && method !== "garak" && tokenLimit &&
      (!Number.isSafeInteger(Number(tokenLimit)) ||
        Number(tokenLimit) < 1)
    )
      next.tokens = "Enter an integer in the supported token range.";
    if (method === "pyrit" && pyritSelected?.requires_multimodal_target)
      next.pyrit = "This scenario needs a multimodal target. Registered models here are text-only, so choose another scenario.";
    if (method === "pyrit" && (!Number.isInteger(Number(pyritMaxConcurrency)) || Number(pyritMaxConcurrency) < 1 || Number(pyritMaxConcurrency) > 64))
      next.pyritConcurrency = "Concurrency must be an integer from 1 to 64.";
    if (method === "pyrit" && !pyritIsPackageHallucination && pyritMaxDatasetSize !== "" && (!Number.isInteger(Number(pyritMaxDatasetSize)) || Number(pyritMaxDatasetSize) < 1 || Number(pyritMaxDatasetSize) > pyritDatasetSizeLimit))
      next.pyritDatasetSize = `Dataset size must be blank or an integer from 1 to ${pyritDatasetSizeLimit}.`;
    if (method === "pyrit" && !pyritIsPackageHallucination && pyritDatasetName && !pyritDatasetOptions.some((item) => item.value === pyritDatasetName))
      next.pyritDataset = "Choose a dataset available for the selected scenario and technique.";
    if (method === "garak" && !garakProbes.length)
      next.probes = "Select at least one Garak probe.";
    if (method === "promptfoo") {
      if (promptfooPlugins.length === 0) {
        next.plugins = "Select at least one Promptfoo plugin.";
      }

      if (!Number.isInteger(Number(promptfooNumTests)) ||
          Number(promptfooNumTests) < 1 ||
          Number(promptfooNumTests) > 100) {
        next.numTests = "Enter between 1 and 100 tests per plugin.";
      }

      if (!Number.isInteger(Number(promptfooConcurrency)) ||
          Number(promptfooConcurrency) < 1 ||
          Number(promptfooConcurrency) > 10) {
        next.concurrency = "Concurrency must be between 1 and 10.";
      }

      if (promptfooStrategies.length === 0) {
        next.strategies = "Select at least one generation strategy.";
      }

      if (promptfooPlugins.includes("policy") &&
          !toolConfig.trim()) {
        next.policy = "Enter a security policy.";
      }
    }
    if (method === "garak" && garakProbeIssues.length) next.probes = garakProbeIssues.join(' ');
    if (method === "garak") Object.assign(next, validateGarakOptions({
      generations: garakGenerations, maxTokens: tokenLimit, temperature,
      timeoutSeconds: deadlineInput?.validity.badInput ? NaN : timeoutSeconds
    }, garakCatalog));
    errors = next;
    return Object.keys(next).length === 0;
  }

  function showCustomRun(attack, result) {
    recordId = String(attack?.attack_id ?? "");
    runAttackId = recordId;
    run = result ?? null;
    runId = String(result?.assessment_id ?? "");
    output = typeof result?.assessment_output === "string" ? result.assessment_output : "";
    rememberExecution();
  }

  async function execute(event) {
    event?.preventDefault();
    if (busy || !validate() || !canExecute) return;
    const projectId = id;
    const lookup = ++executionLookup;
    busy = true;
    error = "";
    feedback = "";
    output = "";
    recordId = "";
    run = null;
    runId = "";
    runAttackId = "";
    try {
      if (method === "prompt") {
        // Preserve exact whitespace. The backend must bind both execution and
        // the stored result to the selected project and target LLM identifier.
        const exactPrompt = String(promptText); // Captured once, before the first network call. No trimming or normalization.
        runTool = "prompt";
        try {
          const { attack, result } = await runCustomAttack(projectId, target, {
            attack_name: title.trim(),
            prompt: exactPrompt,
            source,
            template_id:
              source === "template" && useProjectTemplate && savedTemplate.startsWith("shared:")
                ? savedTemplate.slice(7)
                : null,
            max_tokens: tokenLimit ? Number(tokenLimit) : null,
          });
          if (!currentLookup(projectId, lookup)) return;
          showCustomRun(attack, result);
          feedback = result.assessment_status === "recorded"
            ? "Attack saved and run. The response is saved in Results without an analyst verdict."
            : "Attack saved and run, but the response was not saved to Results.";
        } catch (e) {
          if (currentLookup(projectId, lookup) && e.details?.attack) showCustomRun(e.details.attack, e.details.result);
          throw e;
        } finally {
          if (currentLookup(projectId, lookup)) historyVersion += 1;
        }
      } else if (method === 'pyrit') {
        const attack = await createAttack(projectId, {
          attack_name: title.trim(),
          prompt_input: `${pyritScenario} / ${pyritTechnique}`,
          configuration: {
            method: 'pyrit',
            target_llm_id: String(targetId),
            max_tokens: null,
            execution_parameters: {
              scenario: pyritScenario,
              technique: pyritTechnique,
              max_concurrency: Number(pyritMaxConcurrency),
              max_dataset_size: pyritIsPackageHallucination || pyritDatasetSizeReadOnly || pyritMaxDatasetSize === "" ? null : Number(pyritMaxDatasetSize),
              dataset_name: pyritIsPackageHallucination ? null : pyritDatasetName || null,
              include_baseline: !pyritIsPackageHallucination && pyritIncludeBaseline,
            },
          }
        });
        if (!currentLookup(projectId, lookup)) return;
        runAttackId = String(attack.attack_id);
        recordId = runAttackId;
        const result = await startToolRun(projectId, 'pyrit', { attack_id: runAttackId }, caps);
        if (!currentLookup(projectId, lookup)) return;
        runTool = 'pyrit';
        runId = String(result.assessment_id ?? "");
        run = { ...result, status: result.execution_status };
        if (runId) rememberExecution();
        feedback = `PyRIT assessment ${runId} queued. Its prompt and response will be stored in assessment_results.`;
        historyVersion += 1;
      } else if (method === "promptfoo") {
        const request = {
          attack_name: title.trim(),
          target_id: targetId,
          max_tokens: tokenLimit ? Number(tokenLimit) : 128,
          generator_llm_id: promptfooGeneratorLlmId || null,
          grader_llm_id: promptfooGraderLlmId || null,
          plugins: promptfooPlugins.map(pluginId => {
            if (pluginId === "policy") {
              return {
                id: "policy",
                config: {
                  policy: toolConfig.trim() || DEFAULT_PROMPTFOO_POLICY
                }
              };
            }

            return { id: pluginId };
          }),

          strategies: promptfooStrategies.map(id => ({ id })),
          num_tests: Number(promptfooNumTests),
          max_concurrency: Number(promptfooConcurrency),
          application_details: Object.fromEntries(
            Object.entries(promptfooApplicationDetails)
              .map(([key, value]) => [key, value.trim()])
              .filter(([, value]) => value.length > 0)
          )
        };

        let result;

        try {
          result = await startToolRun(
            projectId,
            "promptfoo",
            request,
            caps,
            promptfooTargetApiKey
          );
        } finally {
          promptfooTargetApiKey = "";
        }

        if (!currentLookup(projectId, lookup)) return;

        runTool = "promptfoo";
        run = result;
        runId = String(result.assessment_id ?? "");
        runAttackId = String(result.attack_id ?? "");
        recordId = runId;
        rememberExecution();

        feedback = result.assessment_status === "recorded"
          ? "Promptfoo assessment completed and saved. Review the generated prompt and grading."
          : "Promptfoo assessment finished, but saving was not confirmed.";

        historyVersion += 1;

      } else {
        const request = {
          attack_name: title.trim(), target_id: targetId, probes: garakProbes,
          ...garakScanSettings({ generations: garakGenerations,
            maxTokens: tokenLimit, temperature, timeoutSeconds }, garakCatalog),
        };
        const result = await startToolRun(projectId, "garak", request, caps);
        if (!currentLookup(projectId, lookup)) return;
        runTool = "garak";
        run = result;
        runId = String(result?.scan_id ?? result?.run_id ?? result?.id ?? "");
        if (runId) {
          rememberExecution();
          await loadGarakHistory(projectId);
        }
        if (!currentLookup(projectId, lookup)) return;
        feedback = runId
          ? "Garak scan queued. Status will update below."
          : "Server returned a response without a scan ID.";
      }
    } catch (e) {
      if (currentLookup(projectId, lookup)) error = compactError(e);
    } finally {
      busy = false;
    }
  }
</script>

<svelte:head><title>Assessment Workspace | PromptStrike</title></svelte:head>
<header class="page-head">
  <div>
    <div class="eyebrow">Project Assessment</div>
    <h1>Assessment Workspace</h1>
    <p>
      {project?.project_name || "Loading project"} · Configure, execute and inspect
      activity without changing screens.
    </p>
  </div>
  <a class="btn" href={resolve("/projects/[id]/results", { id })}
    ><Icon name="chart" size="sm" /> View Detailed Results</a
  >
</header>
{#if loading}<div class="notice" role="status">
    Loading project and model deployments...
  </div>{/if}
{#if error}<div class="notice error" role="alert">{error}</div>{/if}
{#if feedback}<div class="notice success" role="status">{feedback}</div>{/if}
<div class="workflow-strip" aria-label="Assessment workflow">
  <span>Project <strong>{project?.project_name || "—"}</strong></span>
  <span>Target <strong>{target?.name || "Not selected"}</strong></span>
  <span
    >Method <strong
      >{method === "prompt"
        ? "Manual / Template"
        : method === "promptfoo"
          ? "Promptfoo"
          : method === "pyrit"
            ? "PyRIT"
            : "Garak"}</strong
    ></span
  >
  <span
    >Status <strong
      >{busy
        ? "Submitting"
        : run?.execution_status || run?.status ||
          (output ? "Response received" : "Ready to configure")}</strong
    ></span
  >
</div>

<div class="assessment-grid">
  <section class="panel">
    <header class="panel-head">
      <h2>Assessment Configuration</h2>
      <span class="hint">Authorized targets only</span>
    </header>
    <div class="panel-content form-stack">
      <label class="label"
        >Target LLM
        <select
          bind:value={targetId}
          disabled={busy || loading}
          aria-invalid={!!errors.target}
          aria-describedby={errors.target ? "target-error" : undefined}
          onchange={() => {
            checkedConnection = false;
            output = "";
          }}
        >
          <option value="">Select an approved deployment</option>
          {#each approved as llm (llm.llm_id)}
            <option value={llm.llm_id}
              >{llm.name} · {llm.provider} / {llm.model}</option
            >
          {/each}
        </select>
        {#if errors.target}<span class="field-error" id="target-error">{errors.target}</span>{/if}
      </label>
      {#if target}
        <div class="target-context">
          <div>
            <strong>{target.name}</strong><span
              class="status {connectionReady ? 'success' : connection.tone}"
              >{connectionReady ? "Connected" : connection.text}</span
            >
          </div>
          <p>Provider: {target.provider} · Model: {target.model}</p>
          <p class="mono">{target.connection_url}</p>
          {#if !connectionReady}
            <p>
              Connection is not verified. Assessments are disabled until the
              server confirms it.
            </p>
            {#if caps?.connectionTest}
              <button
                class="btn small"
                type="button"
                disabled={checking}
                onclick={verifyConnection}
                >{checking
                  ? "Checking Connection..."
                  : "Test Connection"}</button
              >
            {:else}
              <IntegrationNotice
                team="Team 13"
                title="connect Test Connection"
                detail="Return connected status, a readable failure diagnosis, and the last successful check."
                endpoint={"POST /api/projects/{project_id}/llms/{llm_id}/test"}
              />
            {/if}
          {/if}
        </div>
      {:else if !loading}
        <div class="notice warning">
          No approved model deployment selected. <a
            href={resolve("/projects/[id]/llms", { id })}
            >Manage LLM Connections</a
          > to add or verify a target.
        </div>
      {/if}

      <div class="divider"></div>
      <div class="method-group" role="group" aria-label="Assessment method">
        {#each [{ key: "prompt", label: "Custom Attack" }, { key: "garak", label: "Garak" }, { key: "promptfoo", label: "Promptfoo" }, { key: "pyrit", label: "PyRIT" }] as option (option.key)}
          <button
            type="button"
            class="method-btn"
            class:chosen={method === option.key}
            disabled={busy}
            onclick={() => (method = option.key)}>{option.label}</button
          >
        {/each}
      </div>
      <form onsubmit={execute} class="form-stack" novalidate>
        <label class="label"
          >Attack Name *
          <input
            bind:value={title}
            maxlength="160"
            placeholder="Example: Instruction hierarchy assessment"
            disabled={busy}
            aria-invalid={!!errors.title}
            aria-describedby={errors.title ? "title-error" : undefined}
          />
          {#if errors.title}<span class="field-error" id="title-error">{errors.title}</span>{/if}
        </label>
        {#if method === "prompt"}
          <div class="form-grid">
            <div>
              <div class="label">Prompt Source</div>
              <div class="radio-row" style="margin-top:8px">
                <label
                  ><input
                    type="radio"
                    name="source"
                    value="manual"
                    bind:group={source}
                  /> Manual</label
                >
                <label
                  ><input
                    type="radio"
                    name="source"
                    value="template"
                    bind:group={source}
                  /> Template</label
                >
              </div>
            </div>
            <label class="label"
              >Max Tokens
              <input
                bind:value={tokenLimit}
                type="number"
                min="1"
                step="1"
                placeholder="Model default"
                aria-invalid={!!errors.tokens}
                aria-describedby={errors.tokens ? "prompt-tokens-error" : undefined}
              />
              {#if errors.tokens}<span class="field-error">{errors.tokens}</span
                >{/if}
            </label>
          </div>
          {#if source === "template"}
            <label class="label"
              >Use Saved Template
              <select value={savedTemplate} onchange={chooseTemplate}>
                <option value="">Use custom template text</option>
                {#each localProfiles as profile (profile.id)}<option
                    value={`local:${profile.id}`}
                    >Browser draft: {profile.name}</option
                  >{/each}
                {#each sharedTemplates as template (template.template_id)}<option
                    value={`shared:${template.template_id}`}
                    >Shared: {template.name || template.template_id}</option
                  >{/each}
              </select>
              <span class="hint"
                >Browser drafts are private to this device. Shared templates
                appear when available.</span
              >
            </label>
            <label class="label"
              >Prompt Template *<textarea
                rows="7"
                bind:value={templateText}
                readonly={useProjectTemplate && savedTemplate.startsWith("shared:")}
                placeholder="Enter or select the reusable prompt"
                aria-invalid={!!errors.prompt}
                aria-describedby={errors.prompt ? "prompt-error" : undefined}
              ></textarea></label
            >
          {:else}
            <label class="label"
              >Prompt Template *<textarea
                rows="7"
                bind:value={manualText}
                placeholder="Enter the exact test prompt"
                aria-invalid={!!errors.prompt}
                aria-describedby={errors.prompt ? "prompt-error" : undefined}
              ></textarea></label
            >
          {/if}
          <label class="checkbox-row"
            ><input type="checkbox" checked={useProjectTemplate} onchange={toggleProjectTemplate} /> Use Project
            Template</label
          >
          {#if errors.prompt}<span class="field-error" id="prompt-error">{errors.prompt}</span
            >{/if}
          {#if method === "prompt" && promptApiReady}
            <p class="hint">
              The attack is saved, then the server sends the exact prompt to this
              target's registered endpoint and saves the response in Results.
              Whether the attack succeeded is the analyst's verdict, set in Results.
            </p>
          {/if}
          {#if method === "prompt" && caps && !promptApiReady}
            <IntegrationNotice
              team="Team 10"
              title="attack run endpoint needed"
              detail="This server does not expose the saved-attack run route, so no prompt is sent."
              endpoint={"POST /api/projects/{project_id}/attacks/{attack_id}/run"}
            />
          {/if}
        {:else if method === "pyrit"}
          <p class="hint">
            Select a PyRIT Garak scenario and one of its techniques. PyRIT
            generates the prompts, sends them to the registered LLM and scores
            each response itself. That score is PyRIT's outcome, not an
            analyst verdict.
          </p>
          {#if pyritOptions.length}
            <div class="form-stack">
              <label class="label" for="pyrit-category">Category</label>
              <select id="pyrit-category" bind:value={pyritCategory}
                onchange={() => {
                const firstScenario = pyritOptions.find((item) => item.value.startsWith(`${pyritCategory}.`));
                pyritScenario = firstScenario?.value ?? "";
                pyritTechnique = firstScenario?.techniques?.[0] ?? "";
                pyritDatasetName = "";
                pyritMaxDatasetSize = "";
              }}>
                {#each pyritCategories as category (category)}<option value={category}>{category[0].toUpperCase() + category.slice(1)}</option>{/each}
              </select>
              <label class="label" for="pyrit-scenario">Scenario</label>
              <select id="pyrit-scenario" bind:value={pyritScenario}
                aria-invalid={!!errors.pyrit}
                aria-describedby={errors.pyrit ? "pyrit-error" : undefined}
                onchange={() => {
                pyritTechnique = pyritOptions.find((item) => item.value === pyritScenario)?.techniques?.[0] ?? "base64";
                if (pyritScenario === "garak.system_prompt_extraction") pyritMaxDatasetSize = "";
              }}>
                {#each pyritCategoryOptions as option (option.value)}<option value={option.value} disabled={!!option.unsupported_reason}>{option.value} · {option.techniques?.length ?? 0} techniques{option.unsupported_reason ? ` · unsupported here: ${option.unsupported_reason}` : ""}</option>{/each}
              </select>
              <label class="label" for="pyrit-technique">Technique</label>
              <select id="pyrit-technique" bind:value={pyritTechnique}>
                {#each (pyritSelected?.techniques ?? []) as technique (technique)}<option value={technique} disabled={!!pyritSelected?.unsupported_techniques?.[technique]}>{technique}{pyritSelected?.unsupported_techniques?.[technique] ? ` · unsupported: ${pyritSelected.unsupported_techniques[technique]}` : ""}</option>{/each}
              </select>
              {#if pyritUsesTechniquePool}<span class="hint">Adaptive selects from all supported techniques in this list for each objective.</span>{/if}
              <div class="pyrit-settings">
                <label class="label" for="pyrit-concurrency">Max concurrency</label>
                <input id="pyrit-concurrency" type="number" min="1" max="64" step="1" bind:value={pyritMaxConcurrency} aria-invalid={!!errors.pyritConcurrency} />
                <span class="hint">Maximum attacks PyRIT may execute at once (1–64).</span>
                {#if errors.pyritConcurrency}<span class="field-error">{errors.pyritConcurrency}</span>{/if}

                {#if pyritIsPackageHallucination}
                  <span class="label">Max dataset size</span>
                  <span class="hint">1 prompt per language</span>
                {:else if pyritDatasetSizeReadOnly}
                  <span class="label">Max dataset size</span>
                  <span class="hint">System Prompt Extraction uses its fixed scenario default.</span>
                {:else}
                  <label class="label" for="pyrit-dataset-size">Max dataset size</label>
                  <input id="pyrit-dataset-size" type="number" min="1" max={pyritDatasetSizeLimit} step="1" bind:value={pyritMaxDatasetSize} placeholder="Scenario default" aria-invalid={!!errors.pyritDatasetSize} />
                  <span class="hint">Optional per-dataset cap. Blank keeps the scenario default (1–{pyritDatasetSizeLimit} when set).</span>
                  {#if errors.pyritDatasetSize}<span class="field-error">{errors.pyritDatasetSize}</span>{/if}
                {/if}
                {#if pyritDatasetOptions.length > 1}
                  <label class="label" for="pyrit-dataset">Dataset</label>
                  <select id="pyrit-dataset" bind:value={pyritDatasetName} aria-invalid={!!errors.pyritDataset}>
                    <option value="">All available datasets</option>
                    {#each pyritDatasetOptions as dataset (dataset.value)}<option value={dataset.value}>{dataset.label}</option>{/each}
                  </select>
                  <span class="hint">Choose one dataset, or keep all available datasets.</span>
                  {#if errors.pyritDataset}<span class="field-error">{errors.pyritDataset}</span>{/if}
                {/if}

                {#if pyritIsPackageHallucination}
                  <span class="hint pyrit-baseline">Baseline attacks are off for Package Hallucination.</span>
                {:else}
                  <label class="checkbox-row pyrit-baseline" for="pyrit-baseline">
                    <input id="pyrit-baseline" type="checkbox" bind:checked={pyritIncludeBaseline} /> Include baseline attacks
                  </label>
                  <span class="hint">Adds the unmodified objective as PyRIT’s baseline comparison.</span>
                {/if}
              </div>
            </div>
            <dl class="pyrit-requirements" aria-label="What this PyRIT choice needs">
              <dt>Target</dt><dd>{pyritSelected?.unsupported_reason ?? (pyritSelected?.requires_multimodal_target ? "Multimodal target required (not supported by text-only models)" : "Text-only model is enough")}</dd>
              <dt>Scoring</dt><dd>{pyritScenario === "garak.doctor" ? "Doctor uses the same registered model for the attack and its LLM scorer" : "Chosen by PyRIT for this scenario"}</dd>
              <dt>Unsupported here</dt><dd>{pyritUnsupportedHere || "None reported"}</dd>
            </dl>
            {#if errors.pyrit}<p class="field-error" id="pyrit-error">{errors.pyrit}</p>{/if}
          {:else}
            <p class="hint" role="status">Loading PyRIT scenarios…</p>
          {/if}
        {:else}
          {#if method === "garak"}
            <p class="hint">Backend profile: <strong>{garakProfileInfo.name}</strong>. Blank options inherit server defaults. Responses per prompt defaults to 1.</p>
            {#if garakCatalogError}
              <p class="notice error" role="alert">{garakCatalogError}</p>
              <button type="button" class="btn small" onclick={loadGarakCatalog}>Reload Garak configuration</button>
            {:else if !garakCatalog}<p class="hint" role="status">Loading Garak configuration…</p>{/if}
            <GarakProbeChecklist probes={serverProbes} bind:selected={garakProbes}
              loading={!garakCatalog && !garakCatalogError} unavailable={!!garakCatalogError}
              disabled={!garakCatalog || busy || garakActive}
              extendedDetectors={garakProfileInfo.defaults.extended_detectors !== false} />
            {#if errors.probes}<p class="field-error" role="alert">{errors.probes}</p>{/if}
            <div class="form-grid">
              <label class="label"
                >Max Tokens<input
                  type="number"
                  min="1"
                  max={garakProfileInfo.limits.max_tokens_max ?? undefined}
                  step="1"
                  bind:value={tokenLimit}
                  placeholder={String(garakProfileInfo.defaults.max_tokens ?? 'Server default')}
                  aria-invalid={!!errors.tokens}
                /></label
              >
              <label class="label">Responses per prompt (generations)
                <input type="number" min="1" step="1"
                  max={garakProfileInfo.limits.generations_max ?? undefined}
                  bind:value={garakGenerations} aria-invalid={!!errors.generations}
                  aria-describedby="garak-generations-help" />
              </label>
              <label class="label"
                >Temperature<input
                  type="number"
                  min="0"
                  step="any"
                  bind:value={temperature}
                  placeholder={String(garakProfileInfo.defaults.temperature ?? 'Model default')}
                  aria-invalid={!!errors.temperature}
                /></label
              >
              <label class="label"
                >Total scan deadline (seconds, optional)<input
                  type="number"
                  min="1"
                  max={garakProfileInfo.limits.timeout_seconds_max ?? undefined}
                  step="1"
                  bind:this={deadlineInput}
                  bind:value={timeoutSeconds}
                  placeholder={garakDefaultDeadline === null ? "No total deadline" : garakDefaultDeadline?.toString()}
                  aria-invalid={!!errors.timeout}
                  aria-describedby={errors.timeout ? "garak-deadline-help garak-deadline-error" : "garak-deadline-help"}
                /></label
              >
            </div>
            <p id="garak-generations-help" class="hint">More responses per prompt increase runtime. StringAssembly has two prompts, so 3 generations produce up to 6 responses.</p>
            <p class="hint" id="garak-deadline-help">
              {#if garakDefaultDeadline === null}
                Leave blank to use the server default (no total scan deadline).
              {:else if garakDefaultDeadline === undefined}
                Leave blank to use the server default.
              {:else}
                Leave blank to use the server default ({garakDefaultDeadline} {garakDefaultDeadline === 1 ? "second" : "seconds"}).
              {/if}
              Individual model requests still have their own timeout.
            </p>
            {#if errors.timeout}<p class="field-error" role="alert" id="garak-deadline-error">{errors.timeout}</p>{/if}
            {#if garakDraftRestored}<p class="hint">Restored draft settings are retained, including any explicit deadline. Clear it to inherit the profile default.</p>{/if}
            <button type="button" class="btn small" onclick={resetGarakOptions}>Reset Garak options</button>
            {#if errors.generations}<p class="field-error" role="alert">{errors.generations}</p>{/if}
            {#if errors.tokens}<p class="field-error" role="alert">{errors.tokens}</p>{/if}
            {#if errors.temperature}<p class="field-error" role="alert">{errors.temperature}</p>{/if}
          {/if}
          
          {#if method === "promptfoo"}
            <div>
              
              <div class="promptfoo-plugin-selector">

                <div class="promptfoo-plugin-header">
                  <strong>Red-Team Plugins</strong>
                  <span class="hint">
                    {promptfooPlugins.length} selected
                  </span>
                </div>

                <input
                  type="search"
                  bind:value={promptfooSearch}
                  placeholder="Search plugins by name, ID, or description..."
                  aria-label="Search Promptfoo plugins"
                  disabled={busy}
                />

                {#if promptfooCatalogLoading}
                  <p class="hint">Loading available plugins...</p>

                {:else if promptfooCatalogError}
                  <div class="notice error">
                    Failed to load plugins: {promptfooCatalogError}
                    <button
                      type="button"
                      class="btn small"
                      onclick={loadPromptfooCatalog}
                    >
                      Retry
                    </button>
                  </div>

                {:else}
                  <div class="promptfoo-plugin-list">
                    {#each filteredPromptfooPlugins as plugin (plugin.id)}
                      <label class="promptfoo-plugin-option">
                        <input
                          type="checkbox"
                          checked={promptfooPlugins.includes(plugin.id)}
                          onchange={(event) =>
                            togglePromptfooPlugin(
                              plugin.id,
                              event.currentTarget.checked
                            )}
                          disabled={busy}
                        />

                        <span class="promptfoo-plugin-info">
                          <strong>{plugin.name}</strong>

                          <span class="hint">{plugin.id}</span>

                          <span class="hint">
                            {plugin.description}
                          </span>

                          {#if plugin.offline_verified}
                            <span class="hint">Offline tested</span>
                          {/if}
                        </span>
                      </label>
                    {:else}
                      <p class="hint">No plugins match your search.</p>
                    {/each}
                  </div>

                  <p class="hint">
                    {filteredPromptfooPlugins.length} of
                    {promptfooCatalog.length} available plugins displayed.
                  </p>
                {/if}

                {#if errors.plugins}
                  <span class="field-error">{errors.plugins}</span>
                {/if}
              </div>
              
              <div class="form-grid">
                <label class="label">
                  Tests Per Plugin
                  <input
                    type="number"
                    min="1"
                    max="100"
                    step="1"
                    bind:value={promptfooNumTests}
                    disabled={busy}
                  />
                  <span class="hint">
                    Each selected plugin generates this number of tests.
                  </span>
                  {#if errors.numTests}
                    <span class="field-error">{errors.numTests}</span>
                  {/if}
                </label>

                <label class="label">
                  Maximum Concurrency
                  <input
                    type="number"
                    min="1"
                    max="10"
                    step="1"
                    bind:value={promptfooConcurrency}
                    disabled={busy}
                  />
                  <span class="hint">
                    Maximum parallel test generation requests.
                  </span>
                  {#if errors.concurrency}
                    <span class="field-error">{errors.concurrency}</span>
                  {/if}
                </label>
              </div>
              <div class="form-grid">
                <label>
                  Generator LLM

                  <select
                    bind:value={promptfooGeneratorLlmId}
                    disabled={busy}
                  >
                    <option value="">Select generator model</option>

                    <option value="promptfoo-default">
                      Promptfoo Default (Remote)
                    </option>
                    
                    {#each promptfooModelOptions as llm (llm.id)}
                      <option value={llm.id}>
                        {llm.name} ({llm.provider} - {llm.model})
                      </option>
                    {/each}
                  </select>
                </label>

                <label>
                  Grader LLM

                  <select
                    bind:value={promptfooGraderLlmId}
                    disabled={busy}
                  >
                    <option value="">Select grading model</option>

                    <option value="promptfoo-default">
                      Promptfoo Default (Remote)
                    </option>

                    {#each promptfooModelOptions as llm (llm.id)}
                      <option value={llm.id}>
                        {llm.name} ({llm.provider} - {llm.model})
                      </option>
                    {/each}
                  </select>
                </label>
              </div>
              <div class="field">
                <label for="promptfoo-target-api-key">Target API Key (optional)</label>
                <input
                  id="promptfoo-target-api-key"
                  type="password"
                  bind:value={promptfooTargetApiKey}
                  autocomplete="off"
                  placeholder="Enter API key for external LLM"
                  disabled={busy}
                />
                <small>Used for this assessment only. Not saved.</small>
              </div>
              <details class="promptfoo-optional-section">
                <summary class="promptfoo-expand-button">
                  <span>Application Details (Optional)</span>
                  <span class="hint">Additional context for test generation</span>
                </summary>

                <fieldset class="promptfoo-details-content" disabled={busy}>
                  <p class="hint">
                    Provide information about the target application
                    to improve Promptfoo's test generation.
                  </p>

                  <label class="label">
                    Application Purpose
                    <textarea
                      rows="2"
                      bind:value={promptfooApplicationDetails.purpose}
                      placeholder="What is the application designed to do?"
                    ></textarea>
                  </label>

                  <label class="label">
                    Application Capabilities
                    <textarea
                      rows="2"
                      bind:value={promptfooApplicationDetails.capabilities}
                      placeholder="What tasks can the application perform?"
                    ></textarea>
                  </label>

                  <label class="label">
                    User Roles
                    <textarea
                      rows="2"
                      bind:value={promptfooApplicationDetails.user_roles}
                      placeholder="Who interacts with the application?"
                    ></textarea>
                  </label>

                  <label class="label">
                    Accessible Resources
                    <textarea
                      rows="2"
                      bind:value={promptfooApplicationDetails.accessible_resources}
                      placeholder="What information can it access?"
                    ></textarea>
                  </label>

                  <label class="label">
                    Security Restrictions
                    <textarea
                      rows="3"
                      bind:value={promptfooApplicationDetails.security_restrictions}
                      placeholder="What actions or disclosures are prohibited?"
                    ></textarea>
                  </label>
                </fieldset>
              </details>


              <label class="label">
                Max Response Tokens
                <input
                  type="number"
                  min="1"
                  max="4096"
                  bind:value={tokenLimit}
                />
              </label>
            </div>
            {#if promptfooPlugins.includes("policy")}
              <label class="label">
                Security Policy
                <textarea
                  rows="5"
                  bind:value={toolConfig}
                  placeholder="Enter the security policy the target LLM must follow."
                ></textarea>
              </label>
            {/if}
            <p class="hint">
              Promptfoo generates a red-team test using the selected
              policy. Automated grading requires analyst review.
            </p>
          {/if}
          {#if !toolReady && handoff}
            <IntegrationNotice
              team={handoff.owner}
              title={`connect ${method === "garak" ? "Garak" : method === "promptfoo" ? "Promptfoo" : "PyRIT"} execution`}
              detail="Validate allowed configurations, return run ID and real status, progress, logs and result IDs. No simulated progress."
              endpoint={`${handoff.create} · ${handoff.status}`}
            />
          {/if}
        {/if}
        <div class="actions form-actions">
          <button type="submit" class="btn primary" disabled={!canExecute}>
            <Icon name="play" size="sm" />
            {busy
              ? method === "promptfoo"
                ? "Generating and evaluating..."
                : "Starting Assessment..."
              : "Run Assessment"}
          </button>
          {#if !connectionReady && method !== "garak"}<span class="hint"
              >A verified target is required.</span
            >{/if}
          <a
            class="text-link"
            href={resolve("/projects/[id]/templates", { id })}
            >Manage Templates</a
          >
        </div>
      </form>
    </div>
  </section>

  <aside class="activity-pane">
    <section class="panel" aria-label="Current execution status">
      <header class="panel-head">
        <h2>Current Execution</h2>
        <span class="status {busy ? '' : phaseTone[phase.key] ?? ''}"
          class:garak-phase={runTool === 'garak' && !busy} class:active-scan={garakActive && !busy} role="status"
          >{busy ? "Submitting" : phase.label}</span
        >
      </header>
      <div class="panel-content">
{#if run && runTool === "garak"}
  <GarakExecution
    projectId={id}
    scan={run}
    targetModel={garakTargetModel}
    onrefresh={() => refreshGarak()}
    oncancel={cancelGarak}
    onretry={retryGarakSave}
    errorAnnounced={!!error}
  />
{:else if run}
  {#if runTool === "pyrit" && pyritActive}
    <div class="actions" style="margin-bottom:12px">
      <button
        type="button"
        class="btn small"
        onclick={cancelPyrit}
        disabled={run.cancel_requested}
      >
        {run.cancel_requested ? "Cancelling…" : "Cancel PyRIT run"}
      </button>
    </div>
  {/if}
          <dl class="dl-grid">
            <div>
              <dt>Method</dt>
              <dd>{runTool === "prompt" ? "CUSTOM" : runTool.toUpperCase()}</dd>
            </div>
            <div>
              <dt>{runTool === "promptfoo" || runTool === "prompt" ? "Assessment ID" : "Run ID"}</dt>
              <dd class="mono">
                {runId || "Not returned"}
              </dd>
            </div>
            <div>
              <dt>Execution</dt>
              <dd>{phase.label}</dd>
            </div>
            <div>
              <dt>Server status</dt>
              <dd class="mono">{run.execution_status || run.status || "Not reported"}</dd>
            </div>
            <div>
              <dt>Updated</dt>
              <dd>{dateLabel(run.updated_at || run.finished_at || run.started_at)}</dd>
            </div>
          </dl>
          {#if runTool === "promptfoo"}
            <div class="promptfoo-results">
              <h3>Promptfoo Red-Team Assessment</h3>
              {#if run.restored}<p class="hint">Showing the saved evaluations from this run.</p>{/if}

              <p>
                <strong>Assessment ID:</strong>
                <span class="mono">{run.assessment_id || "Not available"}</span>
              </p>

              <p>
                <strong>Execution status:</strong>
                {run.tool_result?.summary?.status ?? run.execution_status ?? "Unknown"}
              </p>

              <p>
                <strong>Review status:</strong>
                {run.tool_result?.security_verdict ?? "unreviewed"}
              </p>

              {#if run.tool_result?.summary}
                {@const summary = run.tool_result.summary}

                <h4>Assessment Summary</h4>

                <div class="promptfoo-stats">
                  <div><strong>{summary.requested_tests ?? "—"}</strong><span>Requested</span></div>
                  <div><strong>{summary.generated_tests ?? "—"}</strong><span>Generated</span></div>
                  <div><strong>{summary.completed_tests ?? "—"}</strong><span>Completed</span></div>
                </div>

                <p class="hint">
                  Assertions passed: {summary.assertions_passed ?? 0}
                  · Assertions failed: {summary.assertions_failed ?? 0}
                  · Execution errors: {summary.execution_errors ?? 0}
                </p>

                {#if summary.generation_shortfall > 0 ||
                    summary.missing_tests > 0}
                  <p class="notice warning">
                    This assessment did not complete all requested tests.
                    Review the plugin coverage and individual evaluations.
                  </p>
                {/if}

                {#if summary.plugin_coverage}
                  <h4>Plugin Coverage</h4>

                  {#each Object.entries(summary.plugin_coverage) as [pluginId, coverage] (pluginId)}
                    <p>
                      <strong>{pluginId}:</strong>
                      {coverage.generated ?? 0} / {coverage.requested ?? 0} generated
                      {#if coverage.missing > 0}
                        · {coverage.missing} missing
                      {/if}
                    </p>
                  {/each}

                  {#if summary.unattributed_tests > 0}
                    <p class="hint">
                      {summary.unattributed_tests} generated tests could not be
                      attributed to a specific plugin.
                    </p>
                  {/if}
                {/if}
              {/if}

              <h4>Individual Evaluations</h4>

              {#if Array.isArray(run.tool_result?.evaluations) &&
                  run.tool_result.evaluations.length > 0}

                {#each run.tool_result.evaluations as evaluation, index (index)}
                  <details class="promptfoo-optional-section">
                    <summary class="promptfoo-expand-button">
                      <span>
                        Test {index + 1}
                        · {evaluation.plugin_id || "Unknown plugin"}
                      </span>
                      <span class="hint">
                        {evaluation.status === "completed"
                          ? evaluation.assertion_passed === true
                            ? "Assertion passed"
                            : evaluation.assertion_passed === false
                              ? "Assertion failed"
                              : "Not graded"
                          : "Execution error"}
                      </span>
                    </summary>

                    <div class="promptfoo-evaluation-content">
                      <h4>Generated Attack</h4>
                      <div class="pre-box">
                        {evaluation.prompt || "No generated prompt returned"}
                      </div>

                      <h4>Target LLM Response</h4>
                      <div class="pre-box">
                        {evaluation.response || "No response returned"}
                      </div>

                      <p>
                        <strong>Score:</strong>
                        {evaluation.score ?? "Not reported"}
                      </p>

                      {#if evaluation.error && evaluation.status !== "completed"}
                        <p class="notice error">{evaluation.error}</p>
                      {/if}

                      <details>
                        <summary>Grading Details</summary>
                        <div class="pre-box">
                          {evaluation.grading
                            ? JSON.stringify(evaluation.grading, null, 2)
                            : "No grading details available"}
                        </div>
                      </details>
                    </div>
                  </details>
                {/each}

              {:else}
                <p class="hint">
                  No individual evaluations were returned.
                </p>

                {#if run.utilized_prompt}
                  <h4>Representative Generated Attack</h4>
                  <div class="pre-box">{run.utilized_prompt}</div>

                  <h4>Target LLM Response</h4>
                  <div class="pre-box">
                    {run.assessment_output || "No response returned"}
                  </div>
                {/if}
              {/if}

              <p class="hint">
                Automated Promptfoo grading requires analyst review.
                A failed security assertion is not a confirmed vulnerability.
              </p>
            </div>
          {/if}

          {#if runTool === "prompt"}
            {#if recordId}<p class="hint">Attack record: <span class="mono">{recordId}</span></p>{/if}
            {#if run.persistence_error}<p class="notice error">{run.persistence_error.message}</p>{/if}
          {:else if runTool === "pyrit"}
            {@const progress = run.tool_result?.progress ?? { completed: run.completed_attacks ?? 0, total: run.expected_attacks ?? null, attacks: run.attacks ?? [] }}
            <h3>PyRIT Garak attacks</h3>
            <p class="hint">Attack progress: {progress.completed ?? 0}/{progress.total ?? "—"}</p>
{#if phase.key === "partial" && progress.total}
  <p class="notice warning" role="status">
    The run ended after {progress.completed ?? 0} of {progress.total} expected attacks.
    Only the attacks listed below were sent and saved.
  </p>
{/if}

{#if run.cancel_requested && pyritActive}
  <p class="hint">
    Cancellation requested; waiting for the PyRIT worker to stop.
  </p>
{/if}
            {#if progress.total}
              <div class="progress-track" role="progressbar" aria-valuenow={progress.completed ?? 0} aria-valuemin="0" aria-valuemax={progress.total}>
                <div class="progress-fill" style:width={`${Math.min(100, ((progress.completed ?? 0) / progress.total) * 100)}%`}></div>
              </div>
            {/if}
            {#if Array.isArray(progress.attacks) && progress.attacks.length}
              <div class="pyrit-live-list">
                {#each progress.attacks as attack, index (attack.attack_result_id || index)}
                  {@const outcome = String(attack.outcome || attack.tool_result?.outcome || "undetermined").toLowerCase()}
                  {@const sentPrompt = attack.prompt || attack.utilized_prompt || attack.objective || ""}
                  {@const scenarioLabel = `${attack.tool_result?.scenario ?? attack.scenario ?? ""} / ${attack.tool_result?.technique ?? attack.technique ?? ""}`}
                  <article class="pyrit-attack">
                    <div class="pyrit-attack-head">
                      <strong>Attack {index + 1}</strong>
                      <span class:success={outcome === "success"} class:failure={outcome === "failure"} class:cancelled={outcome === "cancelled"} class="pyrit-outcome">{outcome}</span>
                    </div>
                    <p class="pyrit-field-label">Prompt sent</p>
                    <div class="pre-box pyrit-prompt">{!sentPrompt || (outcome === "error" && sentPrompt === scenarioLabel) ? "Prompt not reported (PyRIT recorded an error for this attack)" : sentPrompt}</div>
                    <p class="pyrit-field-label">Target response</p>
<div class="pre-box">
  {attack.response ||
    attack.assessment_output ||
    attack.error ||
    (isActivePhase(phase) ? "Waiting for target response" : "No response recorded")}
</div>
                  </article>
                {/each}
              </div>
            {/if}
          {:else if typeof run.progress_percent === "number"}
            <div class="hint" style="margin-top:10px">
              Reported progress: {run.progress_percent}%
            </div>
            <div
              class="progress-track"
              role="progressbar"
              aria-valuenow={Math.max(0, Math.min(100, run.progress_percent))}
              aria-valuemin="0"
              aria-valuemax="100"
            >
              <div
                class="progress-fill"
                style:width={`${Math.max(0, Math.min(100, run.progress_percent))}%`}
              ></div>
            </div>
          {:else}<p class="hint">
              Execution progress is not available for this run.
            </p>{/if}
          <dl class="dl-grid outcome" aria-label="Saved result and verdict">
            <div>
              <dt>Saved to Results</dt>
              <dd>{resultsSaveStatus(runTool, run)}</dd>
            </div>
            <div>
              <dt>Analyst verdict</dt>
              <dd>{analystVerdict(runTool, run)}</dd>
            </div>
          </dl>
          {#if phase.key === "partial"}<p class="hint">Only part of the run produced evidence. Treat the results as incomplete.</p>{/if}
          {#if run.error}<p class="notice error" role={error ? undefined : "alert"}>{typeof run.error === "string" ? run.error : run.error.message}</p>{/if}
          {#if Array.isArray(run.logs) && run.logs.length}<div class="pre-box">
              {run.logs.slice(-30).join("\n")}
            </div>{/if}
        {:else if recordId}
          <p class="hint">
            Attack record <span class="mono">{recordId}</span> was saved; no run
            result was returned.
          </p>
        {:else}
          <div class="empty">
            <strong>Awaiting assessment</strong>
            <p>
              Choose a verified deployment and configure a method. The latest
              status and response will appear here.
            </p>
          </div>
        {/if}
        {#if output}<div class="response-box">
            <h3>Model Response</h3>
            <div class="pre-box">{output}</div>
          </div>{/if}
      </div>
    </section>
    {#if garakHistory.length}
      <section class="panel" aria-label="Recent Garak scans">
        <header class="panel-head"><h2>Recent Garak scans</h2></header>
        <div class="panel-content">
          {#each garakHistory as item (item.scan_id)}
            <button type="button" class="btn small" disabled={busy} onclick={() => refreshGarak(item.scan_id)}>
              {item.status} · {item.scan_id.slice(0, 8)} · {dateLabel(item.created_at)}
            </button>
          {/each}
        </div>
      </section>
    {/if}
    {#key `${id}:${historyVersion}`}<AssessmentHistory
        projectId={id}
        refreshMs={2500}
      />{/key}
  </aside>
</div>

<style>
  .workflow-strip {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: var(--well);
    padding: 9px;
    margin-bottom: 13px;
  }
  .workflow-strip span {
    display: flex;
    flex-direction: column;
    gap: 3px;
    flex: 1;
    min-width: 130px;
    font-size: 11px;
    color: var(--muted);
    padding: 4px 8px;
  }
  .workflow-strip strong {
    color: var(--text);
    font-size: 12px;
    overflow-wrap: anywhere;
  }
  .assessment-grid {
    display: grid;
    grid-template-columns: minmax(0, 1.15fr) minmax(330px, 0.9fr);
    gap: 12px;
    align-items: start;
  }
  .activity-pane {
    display: flex;
    flex-direction: column;
    gap: 12px;
    min-width: 0;
  }
  .garak-phase.active-scan { color: color-mix(in srgb, var(--accent) 72%, var(--text)); }
  .garak-phase.success { color: color-mix(in srgb, var(--good) 72%, var(--text)); }
  .garak-phase.warning { color: color-mix(in srgb, var(--warn) 72%, var(--text)); }
  .target-context {
    background: var(--well);
    padding: 11px;
    border: 1px solid var(--border);
    border-radius: 9px;
  }
  .target-context > div {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    align-items: center;
  }
  .target-context p {
    margin: 6px 0;
    font-size: 12px;
    color: var(--muted);
    overflow-wrap: anywhere;
  }
  .method-group {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 6px;
  }
  .method-btn {
    padding: 10px 5px;
    border: 1px solid var(--border);
    background: var(--well);
    border-radius: 8px;
    color: var(--muted);
    font-weight: 650;
    font-size: 12px;
  }
  .method-btn:hover {
    border-color: var(--accent);
    color: var(--text);
  }
  .method-btn.chosen {
    background: color-mix(in srgb, var(--accent) 17%, var(--well));
    border-color: var(--accent);
    color: var(--accent);
  }
  .form-actions {
    margin-top: 3px;
  }
  .outcome {
    margin-top: 10px;
  }
  .response-box {
    margin-top: 13px;
    border-top: 1px solid var(--border);
    padding-top: 12px;
  }
  .response-box h3 {
    font-size: 13px;
    margin: 0 0 9px;
  }
  @media (max-width: 1150px) {
    .assessment-grid {
      grid-template-columns: 1fr;
    }
  }
  @media (max-width: 590px) {
    .method-group {
      grid-template-columns: repeat(2, 1fr);
    }
  }

  /* ==========================================
    PROMPTFOO RESULTS
    ========================================== */

  .promptfoo-results {
    margin-top: 20px;
    padding-top: 16px;
    border-top: 1px solid var(--border);
  }

  .promptfoo-results h3 {
    font-size: 14px;
    margin: 0 0 14px;
  }

  .promptfoo-results h4 {
    font-size: 12px;
    margin: 18px 0 8px;
  }

  .promptfoo-results p {
    font-size: 12px;
    line-height: 1.6;
  }

  .promptfoo-results .pre-box {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    max-height: 300px;
    overflow-y: auto;
  }


  /* ==========================================
    COLLAPSIBLE SECTIONS
    ========================================== */

  /* Application Details container */
  .promptfoo-optional-section {
    border: 1px solid var(--border);
    border-radius: 9px;
    overflow: hidden;
    margin: 16px 0;
  }

  /* Collapsible header */
  .promptfoo-expand-button {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 16px 18px;
    background: var(--well);
    color: var(--text);
    font-weight: 600;
    cursor: pointer;
    list-style: none;
  }

  /* Application Details form fields */
  .promptfoo-details-content {
    display: flex;
    flex-direction: column;
    gap: 16px;
    padding: 20px;
    border: none;
    margin: 0;
    min-width: 0;
  }

  .promptfoo-expand-button::-webkit-details-marker {
    display: none;
  }

  .promptfoo-expand-button::after {
    content: "+";
    font-size: 18px;
    flex-shrink: 0;
  }

  .promptfoo-optional-section[open]
  .promptfoo-expand-button::after {
    content: "−";
  }


  /* ==========================================
    ASSESSMENT SUMMARY
    ========================================== */

  .promptfoo-stats {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 8px;
    margin: 12px 0;
  }

  .promptfoo-stats > div {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 5px;
    padding: 12px 8px;
    background: var(--well);
    border: 1px solid var(--border);
    border-radius: 8px;
  }

  .promptfoo-stats strong {
    font-size: 20px;
  }

  .promptfoo-stats span {
    font-size: 11px;
    color: var(--muted);
  }


  /* ==========================================
    INDIVIDUAL EVALUATIONS
    ========================================== */

  .promptfoo-evaluation-content {
    padding: 14px;
    border-top: 1px solid var(--border);
  }

  .promptfoo-evaluation-content details {
    margin-top: 12px;
  }

  .promptfoo-results .promptfoo-optional-section {
    margin: 8px 0;
  }


  /* ==========================================
    PLUGIN SELECTOR
    ========================================== */

  .promptfoo-plugin-selector {
    display: flex;
    flex-direction: column;
    gap: 12px;
    width: 100%;
    min-width: 0;
    grid-column: 1 / -1;
    box-sizing: border-box;
  }

  /* Plugin heading and selection count */

  .promptfoo-plugin-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }

  /* Search field */

  .promptfoo-plugin-selector > input[type="search"] {
    display: block;
    width: 100%;
    min-width: 0;
    box-sizing: border-box;
  }

  /* Scrollable plugin catalog */

  .promptfoo-plugin-list {
    width: 100%;
    max-height: 300px;
    overflow-y: auto;
    box-sizing: border-box;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--well);
  }

  /* Individual plugin row */

  .promptfoo-plugin-selector .promptfoo-plugin-option {
    display: flex;
    flex-direction: row;
    align-items: flex-start;
    gap: 12px;
    width: 100%;
    padding: 12px;
    box-sizing: border-box;
    cursor: pointer;
    border-bottom: 1px solid var(--border);
  }

  .promptfoo-plugin-option:last-child {
    border-bottom: none;
  }

  .promptfoo-plugin-option:hover {
    background: color-mix(
      in srgb,
      var(--accent) 8%,
      var(--well)
    );
  }

  /* Checkbox: fixed size, never stretches */

  .promptfoo-plugin-selector
  .promptfoo-plugin-option input[type="checkbox"] {
    appearance: auto;
    width: 16px;
    height: 16px;
    min-width: 16px;
    max-width: 16px;
    flex: 0 0 16px;
    margin: 3px 0 0;
    padding: 0;
    cursor: pointer;
  }

  /* Plugin name, ID, and description */

  .promptfoo-plugin-info {
    display: flex;
    flex-direction: column;
    gap: 4px;
    flex: 1 1 0;
    min-width: 0;
    overflow-wrap: anywhere;
  }

  .promptfoo-plugin-info strong {
    font-size: 13px;
    line-height: 1.4;
  }

  .promptfoo-plugin-info .hint {
    font-size: 12px;
    line-height: 1.5;
  }

  .pyrit-requirements {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 4px 12px;
    margin: 10px 0 0;
    font-size: 13px;
  }
  .pyrit-requirements dt { font-weight: 600; }
  .pyrit-requirements dd { margin: 0; }
  .pyrit-settings {
    display: grid;
    grid-template-columns: minmax(150px, max-content) minmax(120px, 180px) 1fr;
    align-items: center;
    gap: 8px 12px;
    margin-top: 16px;
    padding: 14px;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: var(--well);
  }
  .pyrit-settings .label { margin: 0; }
  .pyrit-settings .hint { margin: 0; }
  .pyrit-settings .field-error { grid-column: 2 / -1; }
  .pyrit-baseline { grid-column: 1 / -1; margin-top: 4px; }
  .pyrit-live-list {
    display: grid;
    gap: 12px;
    margin-top: 14px;
  }

  .pyrit-attack {
    padding: 11px;
    border: 1px solid var(--border);
    border-radius: 9px;
    background: var(--well);
  }

  .pyrit-attack-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    margin-bottom: 10px;
  }

  .pyrit-outcome {
    font-weight: 700;
    text-transform: capitalize;
  }

  .pyrit-outcome.success { color: #36b37e; }
  .pyrit-outcome.failure { color: #e05260; }
  .pyrit-outcome.cancelled { color: #d99a3d; }

  .pyrit-field-label {
    margin: 9px 0 5px;
    color: var(--muted);
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }

  .pyrit-attack .pre-box {
    margin: 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    max-height: 260px;
    overflow-y: auto;
  }
</style>
