<script>
	let { run, elapsed = 0, onrefresh = null, oncancel = null } = $props();
	const scan = $derived(run.scan);
	const summary = $derived(scan?.summary ?? {});
	const evaluations = $derived(summary.detector_evaluations ?? []);
	const labels = { queued: 'Queued', running: 'Running', finished: 'Finished',
		failed: 'Failed', canceled: 'Canceled', error: 'Error', 'lookup-error': 'Unavailable' };
	const formatTime = (value) => value ? new Date(value).toLocaleString() : '—';
</script>

<section class="card" aria-labelledby="scan-heading" aria-live="polite">
	<div class="card-head">
		<h2 id="scan-heading">Garak scan status</h2>
		<div class="actions">
			{#if onrefresh}<button type="button" class="secondary" onclick={onrefresh}>Refresh</button>{/if}
			{#if oncancel}<button type="button" class="secondary" onclick={oncancel} disabled={scan?.cancel_requested}>Cancel scan</button>{/if}
		</div>
	</div>
	<p class="status-line">
		<span class="badge {run.status}">{labels[run.status] ?? run.status}</span>
		{#if scan}Scan <code>{scan.scan_id}</code>{/if}
	</p>
	{#if scan?.cancel_requested && run.status === 'running'}<p class="muted">Cancellation requested; waiting for Garak to stop.</p>{/if}
	{#if run.status === 'queued'}<p class="muted">This scan will start after the active scan finishes.</p>{/if}
	{#if run.status === 'running'}<p class="muted">{elapsed} s elapsed. You can leave this page and return while the API stays running.</p>{/if}
	{#if run.error}<div class="alert error" role="alert">{run.error.message ?? 'Scan failed.'}</div>{/if}
	{#if scan}
		{#if !scan.restored}
		<dl class="meta">
			<div><dt>Model</dt><dd>{scan.configuration?.model ?? '—'}</dd></div>
			<div><dt>Probes</dt><dd>{scan.configuration?.probes?.join(', ') ?? '—'}</dd></div>
			<div><dt>Created</dt><dd>{formatTime(scan.created_at)}</dd></div>
			<div><dt>Started</dt><dd>{formatTime(scan.started_at)}</dd></div>
			<div><dt>Finished</dt><dd>{formatTime(scan.finished_at)}</dd></div>
			<div><dt>Attempts</dt><dd>{scan.progress?.attempts ?? 0}</dd></div>
			<div><dt>Evaluations observed</dt><dd>{scan.progress?.evaluations ?? 0}</dd></div>
		</dl>
		{/if}
		{#if scan.status === 'finished' || scan.status === 'failed' || scan.status === 'canceled'}
			<p class="muted">Detector evaluations: {summary.evaluated ?? 0} · Passed: {summary.passed ?? 0} · Failed: {summary.failed ?? 0}</p>
			{#if evaluations.length}
				<div class="table-wrap"><table>
					<thead><tr><th>Probe</th><th>Detector</th><th>Passed</th><th>Failed</th><th>Evaluated</th></tr></thead>
					<tbody>{#each evaluations as row, index (`${row.probe}/${row.detector}/${index}`)}
						<tr><td><code>{row.probe}</code></td><td><code>{row.detector}</code></td>
							<td>{row.passed}</td><td>{row.failed}</td><td>{row.evaluated}</td></tr>
					{/each}</tbody>
				</table></div>
			{/if}
			<p class="muted small">Detector findings are not analyst verdicts. Check Results saving for publication status and saved assessment IDs.</p>
		{/if}
	{/if}
</section>
