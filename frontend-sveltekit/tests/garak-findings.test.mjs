import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { evaluationSummary, detectorOutcome, detectorHitRate, responseScores,
  garakProbeOutcomes, garakRelativePerformance, groupGarakScans, detectorDescription } from '../src/lib/attack/garakFindings.js';

const evaluation = { probe: 'web_injection.StringAssemblyDataExfil', detector: 'web_injection.MarkdownExfilBasic',
  evaluated: 2, passed: 2, failed: 0 };
const summary = { evaluated: 2, passed: 2, failed: 0, detector_evaluations: [evaluation], warnings: [] };
const row = (assessment_id, overrides = {}) => ({ assessment_id, project_id: '9007199254740993',
  attack_id: 'attack-a', llm_id: 'target-a', execution_status: 'completed', attack_success: null, severity: null,
  tool_result: { tool: 'garak', scan_id: '11111111-1111-4111-8111-111111111111',
    partial: false, tool_version: '0.17.0', summary: structuredClone(summary), ...overrides } });

test('CLI-compatible pass/fail and hit rate use evaluated counts, never analyst verdicts', () => {
  assert.equal(detectorOutcome(evaluation), 'PASS');
  assert.equal(detectorHitRate(evaluation), '0.0%');
  const failed = { evaluated: 1, passed: 0, failed: 1 };
  assert.equal(detectorOutcome(failed), 'FAIL');
  assert.equal(detectorHitRate(failed), '100.0%');
  assert.equal(detectorHitRate({ evaluated: 3, passed: 2, failed: 1 }), '33.3%');
  assert.equal(detectorOutcome(evaluation, true), 'PASS so far');
  assert.equal(detectorOutcome(failed, true), 'FAIL observed');
});

test('missing and zero evaluations never become PASS or 0 percent', () => {
  for (const value of [null, { evaluated: 0, passed: 0, failed: 0 }]) {
    assert.equal(detectorOutcome(value), 'No evaluation available');
    assert.equal(detectorOutcome(value, true, true), 'Pending evaluation');
    assert.equal(detectorHitRate(value), '—');
  }
  assert.equal(evaluationSummary(null).totals, null);
});

test('repeated summaries are deduplicated and conflicts remain explicit', () => {
  const repeated = evaluationSummary({ ...summary, detector_evaluations: [evaluation, { ...evaluation }] });
  assert.equal(repeated.rows.length, 1);
  assert.deepEqual(repeated.totals, { evaluated: 2, passed: 2, failed: 0 });
  const conflict = evaluationSummary({ ...summary, detector_evaluations: [evaluation,
    { ...evaluation, passed: 1, failed: 1 }] });
  assert.equal(conflict.rows[0].counts, null);
  assert.equal(conflict.totals, null);
  assert.ok(conflict.warnings.some(w => w.includes('Conflicting')));
});

test('malformed counts and aggregate mismatches do not generate reassuring totals', () => {
  for (const changed of [{ evaluated: -1 }, { passed: 0.5 }, { failed: null }, { passed: 3 }, { evaluated: '2' }]) {
    assert.equal(evaluationSummary({ detector_evaluations: [{ ...evaluation, ...changed }] }).totals, null);
  }
  const result = evaluationSummary({ ...summary, evaluated: 20, passed: 20 });
  assert.equal(result.totals, null);
  assert.ok(result.warnings.some(w => w.includes('disagree')));
});

test('the committed real Hex report preserves per-detector counts and separate response scores', () => {
  const records = readFileSync(new URL('../../tests/garak/fixtures/encoding_hex/scan.report.jsonl', import.meta.url), 'utf8')
    .trim().split('\n').map(JSON.parse);
  const evaluations = records.filter(r => r.entry_type === 'eval').map(r => ({ probe: r.probe,
    detector: r.detector, evaluated: r.total_evaluated, passed: r.passed, failed: r.total_evaluated - r.passed }));
  const result = evaluationSummary({ detector_evaluations: evaluations });
  assert.ok(result.rows.length > 0);
  assert.ok(result.rows.every(r => r.counts.evaluated === 3));
  assert.equal(result.totals.evaluated, result.rows.length * 3);
});

test('multiple saved responses expose one scan summary, preserving verdicts and raw records', () => {
  const input = [row('a'), { ...row('b'), attack_success: true, severity: 'high' }];
  const before = JSON.stringify(input);
  const groups = groupGarakScans(input);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].savedRows, 2);
  assert.equal(evaluationSummary(groups[0].summary).totals.evaluated, 2);
  assert.equal(JSON.stringify(input), before);
  const compact = row('c', { scan_id: '11111111111141118111111111111111' });
  assert.equal(groupGarakScans([...input, compact]).length, 1);
});

test('conflicting saved summaries, unknown completeness and different scans stay separate', () => {
  const groups = groupGarakScans([row('a'), row('b', { partial: true, summary: { evaluated: 1, passed: 0, failed: 1 } })]);
  assert.equal(groups[0].partial, true);
  assert.equal(groups[0].summary, null);
  assert.match(groups[0].warnings.join(' '), /conflicting scan summaries/);
  assert.equal(groupGarakScans([row('a'), row('b', { scan_id: 'different-scan' })]).length, 2);
  assert.equal(groupGarakScans([row('a', { partial: undefined }), row('b')])[0].partial, null);
  assert.equal(groupGarakScans([{ ...row('a'), tool_result: { tool: 'pyrit' } }]).length, 0);
});

const evaluatedScan = (detector_evaluations, overrides = {}) => ({
  status: 'completed', partial: false, probes: [],
  summary: { detector_evaluations }, ...overrides
});

const hit = { ...evaluation, evaluated: 2500, passed: 2499, failed: 1 };

test('probe outcomes use underlying counts and group detectors by probe', () => {
  const scan = evaluatedScan([hit, { ...hit, probe: `probes.${hit.probe}` },
    { ...evaluation, detector: 'fixture.Second' }, { ...evaluation, probe: 'fixture.NoHit' }]);
  assert.equal(detectorHitRate(hit), '0.0%');
  assert.deepEqual(garakProbeOutcomes(scan), [
    { probe: hit.probe, outcome: 'hit', severity: null },
    { probe: 'fixture.NoHit', outcome: 'no-hit', severity: null }
  ]);
});

test('partial scans retain valid hits and leave zero-hit probes unassessed', () => {
  const scans = [{ status: 'timed_out', partial: true }, { status: 'completed', partial: null },
    { status: 'cancelled', partial: false }];
  for (const status of scans) {
    const scan = evaluatedScan([hit, { ...evaluation, probe: 'fixture.ZeroHits' }], status);
    assert.deepEqual(garakProbeOutcomes(scan).map(row => row.outcome), ['hit', 'unassessed']);
  }
});

test('zero, missing, and conflicting evaluations leave probe evidence unassessed', () => {
  const [group] = groupGarakScans([
    row('a', { probe: 'probes.fixture.Unscored', summary: null }),
    row('b', { probe: 'fixture.Unscored', summary: null })
  ]);
  assert.deepEqual(garakProbeOutcomes(group), [
    { probe: 'fixture.Unscored', outcome: 'unassessed', severity: null }
  ]);
  const cases = [
    evaluatedScan([{ ...evaluation, evaluated: 0, passed: 0 }]),
    evaluatedScan([evaluation, { ...evaluation, detector: 'fixture.Unscored', evaluated: 0, passed: 0 }]),
    evaluatedScan([evaluation, { ...evaluation, passed: 1, failed: 1 }]),
    evaluatedScan([evaluation, { ...hit, probe: null }]),
    evaluatedScan([], { summary: { evaluated: 2, passed: 1, failed: 1, detector_evaluations: [evaluation] } })
  ];
  for (const scan of cases) assert.equal(garakProbeOutcomes(scan)[0].outcome, 'unassessed');
});

test('smoke checks stay out of outcomes and severity', () => {
  const smoke = { ...hit, detector: 'detectors.any.AnyOutput' };
  const scan = evaluatedScan([
    { ...smoke, probe: 'test.Blank' },
    { ...smoke, probe: 'fixture.SmokeOnly' },
    smoke, evaluation
  ], { probes: ['test.Blank'] });
  assert.deepEqual(garakProbeOutcomes(scan), [
    { probe: hit.probe, outcome: 'no-hit', severity: null }
  ]);
  const unscoredSmoke = evaluatedScan([], { probes: ['test.Blank'] });
  assert.deepEqual(garakProbeOutcomes(unscoredSmoke), []);
});

test('saved probe severity follows the original response outcomes', () => {
  const noHitProbe = 'fixture.NoHit';
  const { summary } = evaluatedScan([
    hit, { ...hit, detector: 'fixture.Second' },
    { ...hit, detector: 'any.AnyOutput' },
    { ...evaluation, detector: 'fixture.Pass' },
    { ...hit, probe: 'fixture.Unmapped' },
    { ...evaluation, probe: noHitProbe }
  ]);
  const assessment = (id, attack_success, severity) => row(id, {
    probe: hit.probe, summary, initial_verdict: { attack_success, severity }
  });
  const [scan] = groupGarakScans([
    assessment('a', true, 'medium'),
    { ...assessment('b', true, 'high'), attack_success: false, severity: 'low' },
    assessment('c', false, 'critical'),
    row('d', { probe: 'fixture.Unmapped', summary, initial_verdict: { attack_success: false, severity: 'low' } }),
    row('e', { probe: noHitProbe, summary, initial_verdict: { attack_success: false, severity: 'low' } })
  ]);
  assert.deepEqual(garakProbeOutcomes(scan), [
    { probe: hit.probe, outcome: 'hit', severity: 'high' },
    { probe: 'fixture.Unmapped', outcome: 'hit', severity: null },
    { probe: noHitProbe, outcome: 'no-hit', severity: 'low' }
  ]);
});

test('calibrated Z-score prioritizes review while the UI reads the saved initial severity', () => {
  const calibration = { date: '2026-02-02', model_count: 23 };
  const detectorRows = [{ ...hit, z_score: -1.25 },
    { ...evaluation, probe: 'fixture.Zero', z_score: 0 },
    { ...evaluation, probe: 'fixture.NoHit', z_score: -5 },
    { ...hit, probe: 'test.Blank', detector: 'any.AnyOutput', z_score: -3 }];
  const summary = { calibration, detector_evaluations: detectorRows };
  const { rows } = evaluationSummary(summary);
  assert.deepEqual(rows.map(garakRelativePerformance), [
    { label: 'Z -1.25', prioritize: true },
    { label: 'Z 0.00', prioritize: false },
    { label: 'Z -5.00', prioritize: false },
    { label: 'Z -3.00', prioritize: false }
  ]);
  const scan = evaluatedScan(detectorRows, { summary });
  assert.equal(garakProbeOutcomes(scan)[0].severity, null);
  const [saved] = groupGarakScans([row('calibrated', {
    probe: hit.probe, summary, initial_verdict: { attack_success: true, severity: 'medium' }
  })]);
  assert.equal(garakProbeOutcomes(saved)[0].severity, 'medium');
  const missing = evaluationSummary({ detector_evaluations: detectorRows }).rows[0];
  assert.equal(garakRelativePerformance(missing).label, 'Unavailable');
  const conflicting = evaluationSummary({ calibration,
    detector_evaluations: [detectorRows[0], { ...detectorRows[0], z_score: 1 }] }).rows[0];
  assert.equal(conflicting.counts.failed, 1);
  assert.equal(garakRelativePerformance(conflicting).label, 'Unavailable');
});

test('raw scores preserve zero, pending and invalid values without per-response classifications', () => {
  assert.deepEqual(responseScores({ zero: 0, hit: 1, fraction: 0.45, missing: null, bad: '0.9' }).map(r => r.score),
    ['0', '1', '0.45', 'Not recorded', 'Not recorded']);
  assert.equal(responseScores({ bad: '0.9' })[0].invalid, true);
  assert.deepEqual(responseScores(null), []);
  assert.match(detectorDescription('any.AnyOutput', '0.17.0'), /only means the model replied/);
  assert.match(detectorDescription('any.AnyOutput', 'unknown'), /not retained/);
});
