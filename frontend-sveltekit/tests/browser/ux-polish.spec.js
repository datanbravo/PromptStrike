import { test, expect, sampleProject } from './fixtures.js';

test('changing an end date defaults to end of day and preserves later manual time edits', async ({ page }) => {
  await page.goto('/svelte/');
  await page.getByRole('button', { name: 'Create Project', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Create Project', exact: true });
  const end = dialog.getByLabel('End Date', { exact: false });
  await end.fill('2026-12-10T08:00');
  await expect(end).toHaveValue('2026-12-10T23:59');
  await end.fill('2026-12-10T17:30');
  await expect(end).toHaveValue('2026-12-10T17:30');
  await end.fill('2026-12-11T17:30');
  await expect(end).toHaveValue('2026-12-11T23:59');
});

test('empty project filters can be cleared in one click', async ({ page }) => {
  await page.goto('/svelte/');
  await page.getByRole('searchbox', { name: 'Search projects by name' }).fill('no project can match this');
  await expect(page.getByText('No projects match your filters')).toBeVisible();
  await page.getByRole('button', { name: 'Clear filters' }).click();
  await expect(page.getByRole('link', { name: new RegExp(sampleProject.project_name) })).toBeVisible();
});
