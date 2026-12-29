<script>
	import { onDestroy, onMount } from 'svelte';
	import { activeGarakStatus, cancelGarakScan, createGarakAttack,
		listGarakProbes, listGarakScans, startGarakScan, readGarakRun,
		garakNeedsPolling, retryGarakPublication } from '../api/garak.js';
	import { loadDraft, saveDraft } from './draft.js';
	import ScanResult from './ScanResult.svelte';
	import GarakPublication from './GarakPublication.svelte';
	import GarakProbeChecklist from './GarakProbeChecklist.svelte';
	import { probeSelectionIssues } from './garakProbes.js';

	let { projectId, target } = $props();

	const DRAFT_KEY = 'promptstrike.garakDraft';
	const lastScanKey = (id) => `promptstrike.garakLastScan.${id}`;

	// Legacy form options; probe availability comes from the current catalog.
	const LIMITS = {
		generations: [1, 5],
		maxTokens: [1, 2048],
		temperature: [0, 2],
		timeoutSeconds: [1, 1800]
	};

	let draft = $state(
		loadDraft(DRAFT_KEY, {
			name: '',
			probes: ['encoding.InjectBase64'],
			generations: 1,
			maxTokens: 16,
			temperature: 0.1,
			timeoutSeconds: 120
		})
	);
	let catalog = $state({ projectId: '', status: 'idle', probes: [], message: '' });
	let run = $state(null);
	let history = $state([]);
	let busy = $state(false);
	let elapsed = $state(0);
	let timer;
	let polling = false;
	let lookupVersion = 0;

	$effect(() => saveDraft(DRAFT_KEY, draft));

	$effect(() => {
		if (projectId) loadProject(projectId);
	});

	onMount(() => {
		timer = setInterval(async () => {
			if (polling || !garakNeedsPolling(run?.scan) || !run?.scan?.scan_id) return;
			elapsed = Math.round((Date.now() - new Date(run.scan.created_at).getTime()) / 1000);
			polling = true;
			try { await refreshScan(run.projectId, run.scan.scan_id); }
			finally { polling = false; }
		}, 2500);
	});
	onDestroy(() => clearInterval(timer));

	async function loadProject(id) {
		run = null;
		history = [];
		catalog = { projectId: id, status: 'loading', probes: [], message: '' };
		try {
			const { probes } = await listGarakProbes(id);
			if (id !== projectId) return;
			catalog = { projectId: id, status: 'ready', probes, message: '' };
		} catch (error) {
			if (id !== projectId) return;
			// FastAPI's generic 404 means the Garak routes are not mounted on this server.
			const missing = error.status === 404 && error.details?.detail === 'Not Found';
			catalog = {
				projectId: id,
				status: missing ? 'unavailable' : 'error',
				probes: [],
				message: missing ? 'Garak scanning is not available on this server yet.' : error.message
			};
			return;
		}

		await refreshHistory(id);
		await restoreLastScan(id);
	}

	async function refreshHistory(id) {
		try {
			const response = await listGarakScans(id);
			if (id === projectId) history = response.items ?? [];
		} catch {
			if (id === projectId) history = [];
		}
	}

	async function restoreLastScan(id) {
		let scanId;
		try {
			scanId = sessionStorage.getItem(lastScanKey(id));
		} catch {
			return;
		}
		if (!scanId) scanId = history[0]?.scan_id;
		if (!scanId) return;
		await refreshScan(id, scanId);
	}

	async function refreshScan(id, scanId) {
		const lookup = ++lookupVersion;
		try {
			const scan = await readGarakRun(id, scanId);
			if (id === projectId && lookup === lookupVersion) {
				run = { projectId: id, status: scan.status, scan, error: scan.error };
				rememberScan(id, scanId);
			}
		} catch (error) {
			if (id !== projectId || lookup !== lookupVersion) return;
			if (error.status === 404) {
				run = { projectId: id, status: 'unavailable', scan: { scan_id: scanId },
					error: { message: 'Scan history and save artifacts are unavailable. Check Results for previously saved assessments.' } };
				await refreshHistory(id);
			} else {
				run = { projectId: id, status: run?.status ?? 'lookup-error',
					scan: run?.scan ?? { scan_id: scanId }, error: { message: error.message } };
			}
		}
	}

	async function retrySave(token) {
		lookupVersion += 1;
		const id = run.projectId, scanId = run.scan.scan_id;
		try {
			const response = await retryGarakPublication(id, scanId, token);
			if (id === projectId && run?.scan?.scan_id === scanId) {
				run = { ...run, scan: { ...run.scan, publication: response.publication } };
			}
		} catch (error) {
			if (id === projectId && run?.scan?.scan_id === scanId && error.details?.detail?.publication) {
				run = { ...run, scan: { ...run.scan, publication: error.details.detail.publication } };
			}
			throw error;
		}
	}

	function rememberScan(id, scanId) {
		try {
			sessionStorage.setItem(lastScanKey(id), scanId);
		} catch {
			// The result is still shown; it just won't be restored after a reload.
		}
	}

	const inRange = (value, [min, max], integer = true) =>
		typeof value === 'number' &&
		Number.isFinite(value) &&
		(!integer || Number.isInteger(value)) &&
		value >= min &&
		value <= max;

	const errors = $derived.by(() => {
		const found = {};
		if (!target) found.target = 'Select a target LLM above.';
		if (!(draft.name ?? '').trim()) found.name = 'Name this assessment.';
		const probeIssues = probeSelectionIssues(draft.probes, catalog.probes);
		if (probeIssues.length) found.probes = probeIssues.join(' ');
		if (!inRange(draft.generations, LIMITS.generations)) found.generations = 'Use a whole number from 1 to 5.';
		if (!inRange(draft.maxTokens, LIMITS.maxTokens)) found.maxTokens = 'Use a whole number from 1 to 2048.';
		if (!inRange(draft.temperature, LIMITS.temperature, false)) found.temperature = 'Use a value from 0 to 2.';
		if (!inRange(draft.timeoutSeconds, LIMITS.timeoutSeconds)) found.timeoutSeconds = 'Use 1 to 1800 seconds.';
		return found;
	});

	const ready = $derived(catalog.status === 'ready' && catalog.projectId === projectId);
	const running = $derived(activeGarakStatus(run?.status));
	const canStart = $derived(ready && !busy && !running && Object.keys(errors).length === 0);
	const shownRun = $derived(run && run.projectId === projectId ? run : null);

	async function start(event) {
		event.preventDefault();
		if (!canStart) return;

		const id = projectId;
		const settings = {
			probes: [...draft.probes],
			generations: draft.generations,
			max_tokens: draft.maxTokens,
			temperature: draft.temperature,
			timeout_seconds: draft.timeoutSeconds
		};
		busy = true;
		run = null;
		elapsed = 0;
		let attack;
		try {
			attack = await createGarakAttack(id, target.llm_id, draft.name.trim(), draft.maxTokens);
			const scan = await startGarakScan(id, attack.attack_id, settings);
			rememberScan(id, scan.scan_id);
			run = { projectId: id, status: scan.status, scan, error: scan.error };
			await refreshHistory(id);
		} catch (error) {
			run = {
				projectId: id,
				status: 'error',
				scan: null,
				error: { message: attack ? `Attack ${attack.attack_id} was saved, but the scan was not accepted: ${error.message}` : error.message,
					http: error.status }
			};
		} finally {
			busy = false;
		}
	}

	async function cancel() {
		if (!run?.scan?.scan_id || !activeGarakStatus(run.status)) return;
		try {
			const scan = await cancelGarakScan(projectId, run.scan.scan_id);
			run = { projectId, status: scan.status, scan, error: scan.error };
			await refreshHistory(projectId);
		} catch (error) {
			run = { ...run, error: { message: error.message } };
		}
	}
</script>

<section class="card" aria-labelledby="garak-heading">
	<h2 id="garak-heading">Garak scan configuration</h2>

	{#if !projectId}
		<p class="muted">Select a project to configure a Garak scan.</p>
	{:else if catalog.status === 'loading' || catalog.projectId !== projectId}
		<p class="muted" role="status">Loading Garak probes…</p>
	{:else if catalog.status === 'unavailable' || catalog.status === 'error'}
		<div class="alert {catalog.status === 'error' ? 'error' : 'info'}" role="alert">
			<p>{catalog.message}</p>
			<button type="button" class="secondary" onclick={() => loadProject(projectId)}>Check again</button>
		</div>
	{/if}

	<form onsubmit={start} novalidate>
		<label>
			<span>Assessment name</span>
			<input bind:value={draft.name} maxlength="160" disabled={!ready || running || busy} aria-invalid={!!errors.name} />
			{#if errors.name}<small class="field-error">{errors.name}</small>{/if}
		</label>
		<GarakProbeChecklist probes={catalog.probes} bind:selected={draft.probes}
			loading={!ready && !['unavailable', 'error'].includes(catalog.status)}
			unavailable={['unavailable', 'error'].includes(catalog.status)} disabled={!ready || running || busy} />

		<fieldset class="grid four" disabled={!ready || running || busy}>
			<legend class="visually-hidden">Scan options</legend>
			<label>
				<span>Generations</span>
				<input type="number" min="1" max="5" step="1" bind:value={draft.generations} aria-invalid={!!errors.generations} />
				{#if errors.generations}<small class="field-error">{errors.generations}</small>{/if}
			</label>
			<label>
				<span>Max tokens</span>
				<input type="number" min="1" max="2048" step="1" bind:value={draft.maxTokens} aria-invalid={!!errors.maxTokens} />
				{#if errors.maxTokens}<small class="field-error">{errors.maxTokens}</small>{/if}
			</label>
			<label>
				<span>Temperature</span>
				<input type="number" min="0" max="2" step="0.1" bind:value={draft.temperature} aria-invalid={!!errors.temperature} />
				{#if errors.temperature}<small class="field-error">{errors.temperature}</small>{/if}
			</label>
			<label>
				<span>Timeout (seconds)</span>
				<input type="number" min="1" max="1800" step="1" bind:value={draft.timeoutSeconds} aria-invalid={!!errors.timeoutSeconds} />
				{#if errors.timeoutSeconds}<small class="field-error">{errors.timeoutSeconds}</small>{/if}
			</label>
		</fieldset>

		{#if ready && errors.target}<p class="field-error">{errors.target}</p>{/if}

		<div class="actions">
			<button type="submit" disabled={!canStart}>
				{busy ? 'Submitting…' : running ? 'Scan active…' : 'Start scan'}
			</button>
			{#if running}<span class="spinner" aria-hidden="true"></span>{/if}
		</div>
	</form>
</section>

{#if history.length}
	<section class="card" aria-label="Garak scan history">
		<h2>Recent scans</h2>
		<ul>
			{#each history as item (item.scan_id)}
				<li><button type="button" class="secondary" onclick={() => refreshScan(projectId, item.scan_id)}>
					{item.status} · {item.scan_id.slice(0, 8)} · {new Date(item.created_at).toLocaleString()}
				</button></li>
			{/each}
		</ul>
	</section>
{/if}

{#if shownRun}
	{#if shownRun.scan}
	<GarakPublication {projectId} scan={shownRun.scan} onretry={retrySave}
		onrefresh={() => refreshScan(projectId, shownRun.scan.scan_id)} />
	{/if}
	<ScanResult
		run={shownRun}
		{elapsed}
		onrefresh={shownRun.scan ? () => refreshScan(projectId, shownRun.scan.scan_id) : null}
		oncancel={running ? cancel : null}
	/>
{/if}
