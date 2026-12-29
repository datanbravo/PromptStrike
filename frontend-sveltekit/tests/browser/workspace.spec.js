import { test, expect, sampleProject } from './fixtures.js';

async function projectForm(page) {
  await page.getByRole('button', { name: 'Create Project', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Create Project', exact: true });
  await dialog.getByLabel('Project Name', { exact: false }).fill('New browser project');
  await dialog.getByLabel('Assessment Name', { exact: false }).fill('Browser assessment');
  await dialog.getByLabel('Analyst Initials', { exact: false }).fill('QA');
  await dialog.getByLabel('Start Date', { exact: false }).fill('2026-10-01T09:00');
  await dialog.getByLabel('End Date', { exact: false }).fill('2026-10-02T09:00');
  return dialog;
}

test('search, direct navigation and reload preserve the exact project ID', async ({ page }) => {
  await page.goto('/svelte/');
  const search = page.getByRole('searchbox', { name: 'Search projects by name' });
  await expect(page.getByRole('link', { name: new RegExp(sampleProject.project_name) })).toBeVisible();
  await search.fill('does not exist');
  await expect(page.getByText('No projects match your filters')).toBeVisible();
  await search.fill('Browser sample');
  await page.getByRole('link', { name: new RegExp(sampleProject.project_name) }).click();
  await expect(page).toHaveURL(new RegExp(`/projects/${sampleProject.project_id}$`));
  await expect(page.getByRole('heading', { name: sampleProject.project_name, exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading', { name: sampleProject.project_name, exact: true })).toBeVisible();
});

test('creating a project submits metadata and refreshes the list', async ({ page }) => {
  await page.goto('/svelte/');
  const dialog = await projectForm(page);
  const submission = page.waitForRequest(request =>
    new URL(request.url()).pathname === '/api/projects' && request.method() === 'POST');
  await dialog.getByRole('button', { name: 'Create Project', exact: true }).click();
  expect((await submission).postDataJSON()).toMatchObject({
    project_name: 'New browser project', analyst_initials: 'QA', assessment_name: 'Browser assessment'
  });
  await expect(dialog).not.toBeVisible();
  await expect(page.getByRole('link', { name: /New browser project/ })).toBeVisible();
});

test('failed saves preserve the form draft', async ({ page }) => {
  await page.route('**/api/projects', async route => {
    if (route.request().method() !== 'POST') return route.fallback();
    return route.fulfill({ status: 503, json: { detail: 'Controlled save failure' } });
  });
  await page.goto('/svelte/');
  const dialog = await projectForm(page);
  await dialog.getByRole('button', { name: 'Create Project', exact: true }).click();
  await expect(dialog.getByText('Controlled save failure')).toBeVisible();
  await expect(dialog.getByLabel('Project Name', { exact: false })).toHaveValue('New browser project');
  await expect(dialog.getByRole('button', { name: 'Create Project', exact: true })).toBeEnabled();
});

test('themes survive reload and the dashboard fits the viewport', async ({ page }) => {
  await page.goto('/svelte/');
  await expect(page.getByRole('heading', { name: 'Project Management' })).toBeVisible();
  await page.getByLabel('Analyst options and display preferences').click();
  await page.getByText('Appearance', { exact: true }).click();
  await page.getByRole('button', { name: 'Light mode' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test('required metadata is validated before a project is submitted', async ({ page }) => {
  const submissions = [];
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/projects' && request.method() === 'POST') {
      submissions.push(request);
    }
  });
  await page.goto('/svelte/');
  await page.getByRole('button', { name: 'Create Project', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Create Project', exact: true });
  await dialog.getByRole('button', { name: 'Create Project', exact: true }).click();
  await expect(dialog.getByLabel('Project Name', { exact: false })).toHaveAttribute('aria-invalid', 'true');
  expect(submissions).toHaveLength(0);
  await expect(dialog).toBeVisible();
});
