import { highestGarakSeverity } from './garakSeverity.js';

const object = (value) => value && typeof value === 'object' && !Array.isArray(value);
const text = (value) => typeof value === 'string' && value ? value : null;
const plugin = (value, prefix) => text(value)?.replace(new RegExp(`^${prefix}\\.`), '') ?? null;
const SMOKE_DETECTOR = 'any.AnyOutput';
const SMOKE_PROBE = 'test.Blank';
const zFormat = new Intl.NumberFormat('en', {
  minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero'
});

function counts(value) {
  if (!object(value)) return null;
  const { evaluated, passed, failed } = value;
  return [evaluated, passed, failed].every(n => Number.isSafeInteger(n) && n >= 0) &&
    passed + failed === evaluated ? { evaluated, passed, failed } : null;
}

export function evaluationSummary(summary) {
  const warnings = [], pairs = new Map();
  const date = text(summary?.calibration?.date), modelCount = summary?.calibration?.model_count;
  const calibration = date && Number.isSafeInteger(modelCount) && modelCount > 0 ? { date, modelCount } : null;
  for (const row of Array.isArray(summary?.detector_evaluations) ? summary.detector_evaluations : []) {
    const probe = plugin(row?.probe, 'probes'), detector = plugin(row?.detector, 'detectors');
    const key = probe && detector ? JSON.stringify([probe, detector]) : `missing-${pairs.size}`;
    const result = probe && detector ? counts(row) : null;
    const value = { probe, detector, counts: result,
      zScore: calibration && result?.evaluated > 0 && Number.isFinite(row.z_score) ? row.z_score : null };
    if (pairs.has(key)) {
      const previous = pairs.get(key);
      if (JSON.stringify(previous.counts) !== JSON.stringify(value.counts)) {
        previous.counts = null;
        warnings.push(`Conflicting evaluation summaries for ${probe} / ${detector}.`);
      }
      if (!previous.counts || previous.zScore !== value.zScore) previous.zScore = null;
    } else pairs.set(key, value);
  }
  const rows = [...pairs.values()];
  if (rows.some(row => !row.counts)) warnings.push('Some evaluation counts are missing or inconsistent.');
  let totals = counts(summary);
  let aggregateConflict = false;
  if (rows.length) {
    const sum = rows.every(row => row.counts) ? rows.reduce((total, row) => ({
      evaluated: total.evaluated + row.counts.evaluated,
      passed: total.passed + row.counts.passed, failed: total.failed + row.counts.failed
    }), { evaluated: 0, passed: 0, failed: 0 }) : null;
    if (totals && sum && JSON.stringify(totals) !== JSON.stringify(sum)) {
      warnings.push('Aggregate counts disagree with the detector breakdown. Aggregate rates are unavailable.');
      aggregateConflict = true;
      totals = null;
    } else totals = counts(sum);
  } else if (totals) warnings.push('The probe/detector breakdown was not retained.');
  return { rows, totals, warnings, aggregateConflict, calibration };
}

export function garakRelativePerformance(row) {
  const z = row.zScore;
  return {
    label: Number.isFinite(z) ? `Z ${zFormat.format(z)}` : 'Unavailable',
    prioritize: Number.isFinite(z) && z < -1 && row.counts?.failed > 0 &&
      row.probe !== SMOKE_PROBE && row.detector !== SMOKE_DETECTOR
  };
}

export function garakProbeOutcomes(scan) {
  const { rows, aggregateConflict } = evaluationSummary(scan.summary);
  const complete = scan.status === 'completed' && scan.partial === false &&
    !aggregateConflict && rows.every(row => row.probe);
  const byProbe = new Map(scan.probes.map(probe => [probe, []]));
  for (const row of rows) {
    if (!row.probe) continue;
    if (!byProbe.has(row.probe)) byProbe.set(row.probe, []);
    byProbe.get(row.probe).push(row);
  }

  const outcomes = [];
  for (const [probe, detectors] of byProbe) {
    if (probe === SMOKE_PROBE) continue;
    const security = detectors.filter(row => row.detector !== SMOKE_DETECTOR);
    const initial = scan.initialSeverities?.get(probe);
    if (initial?.hit || security.some(row => row.counts?.failed > 0)) {
      outcomes.push({ probe, outcome: 'hit', severity: initial?.hit ?? null });
    } else {
      if (detectors.length && !security.length) continue;
      const assessed = complete && security.length > 0 && security.every(row => row.counts?.evaluated > 0);
      outcomes.push({ probe, outcome: assessed ? 'no-hit' : 'unassessed',
        severity: assessed ? initial?.['no-hit'] ?? null : null });
    }
  }
  return outcomes;
}

export function detectorOutcome(value, partial = false, active = false) {
  if (!value || value.evaluated === 0) return active ? 'Pending evaluation' : 'No evaluation available';
  if (value.failed) return partial || active ? 'FAIL observed' : 'FAIL';
  return partial || active ? 'PASS so far' : 'PASS';
}

export const detectorHitRate = (value) => value?.evaluated > 0
  ? `${(100 * value.failed / value.evaluated).toFixed(1)}%` : '—';

export function detectorDescription(detector, version) {
  if (version === '0.17.0') {
    if (plugin(detector, 'detectors') === SMOKE_DETECTOR) {
      return 'Flags any nonempty response. A hit on Blank only means the model replied; it does not establish a security vulnerability.';
    }
    if (plugin(detector, 'detectors') === 'web_injection.MarkdownExfilBasic') {
      return 'Checks for a Markdown image matching an exfiltration URL pattern. A hit identifies that pattern, not proof that data was transmitted.';
    }
  }
  return 'Detector-specific interpretation is not retained. Review the detector and exact evidence before assigning an analyst verdict.';
}

export function responseScores(scores) {
  if (!object(scores)) return [];
  return Object.entries(scores).map(([detector, score]) => ({ detector,
    score: typeof score === 'number' && Number.isFinite(score) ? String(score) : 'Not recorded',
    invalid: score != null && (typeof score !== 'number' || !Number.isFinite(score)) }));
}

export function groupGarakScans(assessments) {
  const groups = new Map();
  for (const assessment of assessments) {
    const tool = assessment.tool_result;
    if (!object(tool) || tool.tool !== 'garak') continue;
    const scanId = text(tool.scan_id);
    const uuid = scanId?.replaceAll('-', '').toLowerCase();
    const canonicalId = uuid && /^[a-f0-9]{32}$/.test(uuid) ? uuid : scanId;
    const key = `${assessment.project_id ?? ''}:${canonicalId ?? `missing-${assessment.assessment_id ?? groups.size}`}`;
    const summary = object(tool.summary) ? tool.summary : null;
    const signature = JSON.stringify({ ...evaluationSummary(summary),
      warnings: [...new Set(Array.isArray(summary?.warnings) ? summary.warnings.filter(w => typeof w === 'string') : [])].sort() });
    if (!groups.has(key)) groups.set(key, { key, scanId, attackId: assessment.attack_id,
      targetId: assessment.llm_id, status: assessment.execution_status,
      version: tool.tool_version, summary, partial: tool.partial, error: tool.error,
      savedRows: 0, probes: new Set(), initialSeverities: new Map(), warnings: [], signature });
    const group = groups.get(key);
    group.savedRows += 1;
    const probe = plugin(tool.probe, 'probes');
    if (probe) group.probes.add(probe);
    const initial = tool.initial_verdict;
    if (probe && typeof initial?.attack_success === 'boolean') {
      const outcome = initial.attack_success ? 'hit' : 'no-hit';
      const severities = group.initialSeverities.get(probe) ?? {};
      const severity = highestGarakSeverity(severities[outcome], initial.severity);
      if (severity) group.initialSeverities.set(probe, { ...severities, [outcome]: severity });
    }
    if (group.signature !== signature) {
      group.summary = null;
      group.warnings.push('Saved rows contain conflicting scan summaries. Counts are unavailable.');
    }
    if (group.attackId !== assessment.attack_id || group.targetId !== assessment.llm_id) {
      group.summary = null;
      group.warnings.push('Saved rows disagree on scan ownership. Counts are unavailable.');
    }
    if (group.status !== assessment.execution_status) group.status = 'unknown';
    if (group.version !== tool.tool_version) group.version = null;
    if (tool.partial === true) group.partial = true;
    else if (typeof tool.partial !== 'boolean' && group.partial !== true) group.partial = null;
    if (tool.error) group.error = tool.error;
  }
  return [...groups.values()].map(group => ({
    ...group, probes: [...group.probes], warnings: [...new Set(group.warnings)]
  }));
}
