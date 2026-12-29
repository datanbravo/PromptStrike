import { test, expect, sampleProject } from './fixtures.js';

const project = sampleProject.project_id;
const root = `/api/projects/${project}`;
const spec = { paths: {
  '/api/projects': { get: {} },
  '/api/projects/{project_id}/attacks': { get: {} },
  '/api/projects/{project_id}/garak/scans': { get: {} },
  '/api/projects/{project_id}/garak/scans/{scan_id}/cancel': { post: {} }
} };

async function mockActivity(page) {
  const calls = [];
  const definitions = [{ attack_id: 'a', attack_name: 'Running fixture' }, { attack_id: 'b', attack_name: 'Finished fixture' }];
  const runs = [
    { project_id: project, scan_id: 's1', attack_id: 'a', status: 'running', progress: { percent: 25, completed_probes: 1, total_probes: 4 } },
    { project_id: project, scan_id: 's2', attack_id: 'b', status: 'finished', progress: { percent: 100 } }
  ];
  await page.route(u => u.pathname === '/openapi.json', r => r.fulfill({ json: spec }));
  await page.route(u => u.pathname === `${root}/attacks`, r => r.fulfill({ json: definitions }));
  await page.route(u => u.pathname === `${root}/garak/scans`, r => r.fulfill({ json: { items: runs } }));
  await page.route(u => u.pathname === `${root}/garak/scans/s1/cancel`, r => {
    calls.push(r.request().method());
    runs[0].cancel_requested = true;
    return r.fulfill({ json: runs[0] });
  });
  return { calls, runs };
}

test('dashboard shows real active progress and confirms a scoped Garak cancellation', async ({ page }) => {
  const { calls } = await mockActivity(page);
  await page.goto('/svelte/');
  await expect(page.getByText('Running fixture', { exact: true })).toBeVisible();
  await expect(page.getByText('Finished fixture', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('progressbar', { name: 'Progress for Running fixture' })).toHaveAttribute('aria-valuenow', '25');
  await expect(page.getByRole('button', { name: 'Pause', exact: true })).toBeDisabled();
  await page.getByRole('button', { name: 'Kill', exact: true }).click();
  await expect(page.getByText('Scan ID', { exact: true })).toBeVisible();
  expect(calls).toEqual([]);
  await page.getByRole('button', { name: 'Kill Attack', exact: true }).click();
  await expect(page.getByText('Execution state: Cancellation requested')).toBeVisible();
  expect(calls).toEqual(['POST']);
});

test('monitor refresh removes a scan after the server reports completion', async ({ page }) => {
  const { runs } = await mockActivity(page);
  await page.goto(`/svelte/projects/${project}/monitor`);
  await expect(page.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '25');
  await expect(page.getByText('Finished fixture', { exact: true })).toHaveCount(0);
  runs[0].status = 'finished';
  await page.getByRole('button', { name: 'Refresh Status' }).click();
  await expect(page.getByText('No active Garak scans reported in this project.')).toBeVisible();
  await expect(page.getByRole('progressbar')).toHaveCount(0);
});

test('an unavailable history endpoint is reported as an error rather than zero activity', async ({ page }) => {
  await mockActivity(page);
  await page.route(u => u.pathname === `${root}/garak/scans`, r => r.fulfill({ status: 503, json: { detail: 'Fixture history unavailable' } }));
  await page.goto('/svelte/');
  await expect(page.getByText('Fixture history unavailable', { exact: true })).toBeVisible();
  await expect(page.getByText('No active Garak scans reported.', { exact: true })).toHaveCount(0);
});
