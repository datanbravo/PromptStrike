// One vocabulary for every assessment tool's execution status. Execution,
// saving to Results and the analyst's verdict are reported separately so a
// finished scan is never shown as a successful attack.
const QUEUED = ['queued', 'pending', 'accepted', 'starting', 'awaiting_execution'];
const RUNNING = ['running', 'in_progress', 'started'];
const FINISHED = ['completed', 'complete', 'finished', 'done', 'succeeded'];
const FAILED = ['failed', 'error', 'timed_out', 'timeout', 'execution_failed'];
const CANCELLED = ['cancelled', 'canceled', 'stopped'];

// A run that reports how many attacks it expected and finished with fewer is
// partial, even when the server calls it completed (PyRIT reports both counts).
function endedEarly(run) {
  const progress = run.tool_result?.progress;
  const done = progress?.completed ?? run.completed_attacks;
  const total = progress?.total ?? run.expected_attacks;
  return Number.isInteger(done) && Number.isInteger(total) && total > 0 && done < total;
}

const rawStatus = (run) => String(run?.execution_status ?? run?.status ?? '').toLowerCase();

export function executionEvidencePartial(run) {
  const publication = run?.publication;
  // A legacy receipt also marks filtered rows as partial, so it cannot report scan completeness in that case.
  return run?.partial ?? (publication?.skipped_count > 0 ? null : publication?.partial ?? null);
}

export function executionPhase(run) {
  if (!run) return { key: 'idle', label: 'No active run' };
  const status = rawStatus(run);
  if (status === 'partial') return { key: 'partial', label: 'Partial' };
  if (QUEUED.includes(status)) return { key: 'queued', label: 'Queued' };
  if (RUNNING.includes(status)) return { key: 'running', label: 'Running' };
  if (FINISHED.includes(status)) {
    return executionEvidencePartial(run) === true || endedEarly(run)
      ? { key: 'partial', label: 'Partial' }
      : { key: 'finished', label: 'Finished' };
  }
  if (status === 'timed_out' || status === 'timeout') return { key: 'error', label: 'Timed out' };
  if (FAILED.includes(status)) {
    if (run.error?.code === 'scan_timeout') return { key: 'error', label: 'Scan timed out' };
    if (run.error?.code === 'target_timeout') return { key: 'error', label: 'Model request timed out' };
    return { key: 'error', label: 'Failed' };
  }
  if (CANCELLED.includes(status)) return { key: 'error', label: 'Cancelled' };
  if (status === 'unavailable') return { key: 'unknown', label: 'Status unavailable' };
  return { key: 'unknown', label: status ? `Unrecognized (${status})` : 'Not reported' };
}

export const isActivePhase = (phase) => phase.key === 'queued' || phase.key === 'running';

const publicationLabels = {
  not_ready: 'Not yet (waiting for execution)', pending: 'Waiting to save', publishing: 'Saving',
  saved: 'Yes', failed: 'No, saving failed', no_evidence: 'No, nothing to save'
};

export function resultsSaveStatus(tool, run) {
  if (!run) return 'No';
  if (tool === 'garak') {
    const publication = run.publication;
    if (!publication) return 'No, this server returns detector totals only';
    const label = publicationLabels[publication.state] ?? 'Unknown';
    return typeof publication.saved_count === 'number' && typeof publication.eligible_count === 'number'
      ? `${label} (${publication.saved_count} of ${publication.eligible_count} rows)` : label;
  }
  if (run.assessment_status === 'recorded') return 'Yes';
  if (run.assessment_status === 'not_saved') return 'No, saving failed';
  // PyRIT creates its assessment row before the scan starts.
  if (tool === 'pyrit' && run.assessment_id) return 'Yes';
  return 'No';
}

export function analystVerdict(tool, run) {
  if (tool === 'garak') return 'Not reviewed (set per saved result in Results)';
  if (run?.attack_success === true) return 'Successful attack';
  if (run?.attack_success === false) return 'Unsuccessful attack';
  return 'Not reviewed';
}
