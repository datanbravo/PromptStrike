import test from 'node:test';
import assert from 'node:assert/strict';
import { executionPhase, resultsSaveStatus, analystVerdict, isActivePhase } from '../src/lib/api/runStatus.js';

test('every tool status maps to one execution phase', () => {
  const cases = {
    queued: 'queued', pending: 'queued', awaiting_execution: 'queued',
    running: 'running', in_progress: 'running',
    completed: 'finished', finished: 'finished', complete: 'finished',
    partial: 'partial',
    failed: 'error', timed_out: 'error', execution_failed: 'error', canceled: 'error', cancelled: 'error',
    unavailable: 'unknown', mystery: 'unknown'
  };
  for (const [status, key] of Object.entries(cases)) {
    assert.equal(executionPhase({ status }).key, key, status);
    assert.equal(executionPhase({ execution_status: status.toUpperCase() }).key, key, `${status} upper`);
  }
  assert.deepEqual(executionPhase(null), { key: 'idle', label: 'No active run' });
  assert.equal(executionPhase({ status: 'timed_out' }).label, 'Timed out');
  assert.equal(executionPhase({ status: 'canceled' }).label, 'Cancelled');
  assert.equal(executionPhase({ status: 'mystery' }).label, 'Unrecognized (mystery)');
});

test('a finished run with partial evidence is reported as partial', () => {
  assert.equal(executionPhase({ status: 'finished', publication: { partial: true } }).key, 'partial');
  assert.equal(executionPhase({ execution_status: 'completed', partial: true }).key, 'partial');
  assert.equal(executionPhase({ status: 'finished', publication: { partial: false } }).key, 'finished');
  const publication = { partial: true, skipped_count: 1 };
  assert.equal(executionPhase({ status: 'finished', partial: false, publication }).key, 'finished');
  assert.equal(executionPhase({ status: 'finished', partial: true, publication }).key, 'partial');
});

test('only queued and running phases are active', () => {
  assert.deepEqual(['queued', 'running', 'finished', 'partial', 'error', 'unknown']
    .filter((key) => isActivePhase({ key })), ['queued', 'running']);
});

test('saved state comes from the server, never from execution success', () => {
  assert.equal(resultsSaveStatus('prompt', { execution_status: 'completed', assessment_status: 'recorded' }), 'Yes');
  assert.equal(resultsSaveStatus('prompt', { execution_status: 'completed', assessment_status: 'not_saved' }), 'No, saving failed');
  assert.equal(resultsSaveStatus('prompt', { execution_status: 'completed' }), 'No');
  assert.equal(resultsSaveStatus('pyrit', { execution_status: 'pending', assessment_id: 'a1' }), 'Yes');
  assert.equal(resultsSaveStatus('garak', { status: 'finished' }), 'No, this server returns detector totals only');
  assert.equal(resultsSaveStatus('garak', { status: 'finished', publication: { state: 'saved', saved_count: 3, eligible_count: 3 } }), 'Yes (3 of 3 rows)');
  assert.equal(resultsSaveStatus('garak', { status: 'finished', publication: { state: 'failed', saved_count: 1, eligible_count: 3 } }), 'No, saving failed (1 of 3 rows)');
  assert.equal(resultsSaveStatus('garak', { status: 'running', publication: { state: 'not_ready' } }), 'Not yet (waiting for execution)');
});

test('the analyst verdict is separate from tool outcome', () => {
  assert.equal(analystVerdict('prompt', { execution_status: 'completed', attack_success: null }), 'Not reviewed');
  assert.equal(analystVerdict('pyrit', { execution_status: 'completed', attack_success: true }), 'Successful attack');
  assert.equal(analystVerdict('promptfoo', { attack_success: false, tool_result: { assertion_passed: false } }), 'Unsuccessful attack');
  assert.equal(analystVerdict('garak', { status: 'finished', summary: { failed: 4 } }), 'Not reviewed (set per saved result in Results)');
});

test('a completed run that reports fewer attacks than expected is partial', () => {
  assert.equal(executionPhase({ execution_status: 'completed', completed_attacks: 3, expected_attacks: 220 }).key, 'partial');
  assert.equal(executionPhase({ execution_status: 'completed',
    tool_result: { progress: { completed: 2, total: 5 } } }).key, 'partial');
  assert.equal(executionPhase({ execution_status: 'completed', completed_attacks: 5, expected_attacks: 5 }).key, 'finished');
  assert.equal(executionPhase({ execution_status: 'completed', completed_attacks: 0, expected_attacks: null }).key, 'finished');
  assert.equal(executionPhase({ execution_status: 'running', completed_attacks: 1, expected_attacks: 5 }).key, 'running');
});
