import test from 'node:test';
import assert from 'node:assert/strict';
import { catalogProbeRows, probeReadiness, probeSelectionIssues,
  filterProbeRows, toggleProbeSelection } from '../src/lib/attack/garakProbes.js';

const probes = [
  { id: 'test.Blank', description: 'Blank prompt', compatible: true, active_by_default: false },
  { id: 'encoding.InjectHex', description: 'Hexadecimal transformation', compatible: true },
  { id: 'encoding.InjectBase64', description: 'Base64 transformation', compatible: true },
  { id: 'web_injection.StringAssemblyDataExfil', description: 'Concatenate strings', compatible: true }
];

test('searching and selected filtering never change the selection', () => {
  const selected = ['test.Blank', 'encoding.InjectHex'];
  const before = JSON.stringify(selected);
  const rows = catalogProbeRows(probes, selected);
  assert.equal(filterProbeRows(rows, 'HEXADECIMAL', false, selected)[0].id, 'encoding.InjectHex');
  assert.equal(filterProbeRows(rows, '  test.blank  ', false, selected).length, 1);
  assert.equal(filterProbeRows(rows, '', true, selected).length, 2);
  assert.equal(filterProbeRows(rows, 'does not exist', true, selected).length, 0);
  assert.equal(JSON.stringify(selected), before);
});

test('more than three exact probe IDs can be selected without duplicates', () => {
  let selected = [];
  for (const row of probes) selected = toggleProbeSelection(selected, row.id, true);
  assert.equal(selected.length, 4);
  assert.deepEqual(probeSelectionIssues(selected, probes), []);
  assert.deepEqual(toggleProbeSelection(selected, 'test.Blank', true), selected);
  assert.equal(toggleProbeSelection(selected, 'test.Blank', false).length, 3);
});

test('explicit inactive probes remain selectable; unknown metadata is not readiness proof', () => {
  assert.equal(probeReadiness(probes[0]).blocked, false);
  const unknown = probeReadiness({ id: 'test.Blank', prerequisites: [{ name: 'asset', available: null }] });
  assert.equal(unknown.compatibility, 'Compatibility not reported');
  assert.equal(unknown.unverified, true);
  assert.equal(unknown.blocked, false);
});

test('compatibility and profile-aware prerequisite checks match the catalog contract', () => {
  const incompatible = probeReadiness({ id: 'image.Probe', compatible: false, compatibility_reason: 'Image input required.' });
  assert.equal(incompatible.blocked, true);
  assert.match(incompatible.reason, /Image input/);
  const row = { id: 'test.Probe', compatible: true, prerequisites: [
    { name: 'extended-model', available: false, scope: 'extended' },
    { name: 'unknown-asset', available: null, scope: 'probe' }
  ] };
  assert.equal(probeReadiness(row, true).blocked, true);
  const diagnostic = probeReadiness(row, false);
  assert.equal(diagnostic.blocked, false);
  assert.equal(diagnostic.requirements[0].applies, false);
  assert.equal(diagnostic.requirements[0].label, 'Missing');
  assert.equal(diagnostic.requirements[1].label, 'Not verified');
});

test('missing selected entries remain visible and block launch until explicitly deselected', () => {
  const selected = ['retired.Probe'];
  const rows = catalogProbeRows(probes, selected);
  assert.equal(rows.at(-1).id, 'retired.Probe');
  assert.match(probeSelectionIssues(selected, probes)[0], /No longer in the server catalog/);
  assert.equal(filterProbeRows(rows, '', true, selected).length, 1);
  assert.match(probeSelectionIssues([], probes)[0], /Select at least one/);
});

test('legacy IDs and absent descriptions remain honest; invalid catalog IDs cannot launch', () => {
  const rows = catalogProbeRows(['test.Blank', 'test.Blank']);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].description, '');
  assert.equal(probeReadiness(rows[0]).compatibility, 'Compatibility not reported');
  assert.equal(probeReadiness({ id: 'encoding.*' }).blocked, true);
});
