import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { endOfDayForDateChange } from '../src/lib/util.js';

const view = (path) => readFileSync(join(import.meta.dirname, '../src', path), 'utf8');

test('new end date defaults to 11:59 PM, without changing its calendar day', () => {
  assert.equal(endOfDayForDateChange('', '2026-12-03T00:00'), '2026-12-03T23:59');
  assert.equal(endOfDayForDateChange('2026-12-01T09:30', '2026-12-03T09:30'), '2026-12-03T23:59');
});

test('editing only the time preserves the exact selected value', () => {
  assert.equal(endOfDayForDateChange('2026-12-03T23:59', '2026-12-03T17:45'), '2026-12-03T17:45');
  assert.equal(endOfDayForDateChange('2026-12-03T17:45', '2026-12-03T11:00'), '2026-12-03T11:00');
});

test('partial dates are never fabricated', () => {
  assert.equal(endOfDayForDateChange('2026-12-03T23:59', ''), '');
  assert.equal(endOfDayForDateChange('2026-12-03T23:59', '2026-12-04'), '2026-12-04');
  assert.equal(endOfDayForDateChange(null, 'invalid'), 'invalid');
});

test('project form keeps date validation, accessible error feedback, and save contracts', () => {
  const form = view('lib/components/ProjectForm.svelte');
  for (const marker of ['endDateChanged', 'endOfDayForDateChange', '11:59 PM', 'aria-invalid={Boolean(errors.end_date)}', 'End date must be after the start date.', 'projectPayload(form', 'await createProject(data)', 'await updateProject(project.project_id, data)']) {
    assert.ok(form.includes(marker), marker);
  }
});


test('dashboard, model inventory, and results offer filter recovery', () => {
  for (const path of ['routes/+page.svelte', 'routes/projects/[id]/llms/+page.svelte', 'routes/projects/[id]/results/+page.svelte']) {
    const source = view(path);
    assert.ok(source.includes('Clear filters'), path);
  }
});

test('results remain independent of review, and report exports use official source', () => {
  const results = view('routes/projects/[id]/results/+page.svelte');
  const report = view('routes/projects/[id]/report/+page.svelte');
  assert.ok(results.includes('Analyst Verdict'));
  assert.ok(report.includes('getOfficialReport'));
  assert.ok(report.includes('exportOfficialReport'));
  assert.ok(report.includes('Try Again'));
});

test('monitor is explicit about refresh cadence and supported operations', () => {
  const monitor = view('routes/projects/[id]/monitor/+page.svelte');
  assert.ok(monitor.includes('Auto-refreshes every 9 seconds'));
  assert.ok(monitor.includes('Refresh Status'));
  assert.ok(monitor.includes('canPause'));
  assert.ok(monitor.includes('canKill'));
});
