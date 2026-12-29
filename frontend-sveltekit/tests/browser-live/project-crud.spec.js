import { test, expect } from '@playwright/test';

test('project create, read, update and delete persist through reloads', async ({ page, request }, testInfo) => {
  const name = `Browser CRUD ${Date.now()}`;
  const updatedName = `${name} updated`;
  let id;
  async function capture(name) {
    const path = testInfo.outputPath(`${name}.png`);
    await page.screenshot({ path, fullPage: true });
    await testInfo.attach(name, { path, contentType: 'image/png' });
  }
  try {
    await test.step('Create through the project form', async () => {
      await page.goto('/svelte/');
      await page.getByRole('button', { name: 'Create Project', exact: true }).click();
      const dialog = page.getByRole('dialog', { name: 'Create Project', exact: true });
      await dialog.getByLabel('Project Name', { exact: false }).fill(name);
      await dialog.getByLabel('Assessment Name', { exact: false }).fill('Browser CRUD assessment');
      await dialog.getByLabel('Analyst Initials', { exact: false }).fill('QA');
      await dialog.getByLabel('Start Date', { exact: false }).fill('2026-10-01T09:00');
      await dialog.getByLabel('End Date', { exact: false }).fill('2026-10-02T09:00');
      const saved = page.waitForResponse(response =>
        new URL(response.url()).pathname === '/api/projects' && response.request().method() === 'POST');
      await dialog.getByRole('button', { name: 'Create Project', exact: true }).click();
      const response = await saved;
      expect(response.status()).toBe(201);
      id = (await response.json()).project_id;
      expect(id).toMatch(/^[1-9][0-9]*$/);
      await expect(dialog).not.toBeVisible();
    });

    await test.step('Read the saved project after a browser reload', async () => {
      await page.reload();
      await page.getByRole('link', { name: new RegExp(name) }).click();
      await expect(page).toHaveURL(new RegExp(`/projects/${id}$`));
      await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();
      const response = await request.get(`/api/projects/${id}`);
      expect(response.status()).toBe(200);
      expect(await response.json()).toMatchObject({ project_id: id, project_name: name });
      await capture('01-created-project');
    });

    await test.step('Edit the project and verify persistence after reload', async () => {
      await page.getByRole('button', { name: 'Edit Project', exact: true }).click();
      const dialog = page.getByRole('dialog', { name: 'Edit Project', exact: true });
      await dialog.getByLabel('Project Name', { exact: false }).fill(updatedName);
      const saved = page.waitForResponse(response =>
        new URL(response.url()).pathname === `/api/projects/${id}` && response.request().method() === 'PUT');
      await dialog.getByRole('button', { name: 'Save Project Changes', exact: true }).click();
      expect((await saved).status()).toBe(200);
      await expect(dialog).not.toBeVisible();
      await page.reload();
      await expect(page.getByRole('heading', { name: updatedName, exact: true })).toBeVisible();
      const response = await request.get(`/api/projects/${id}`);
      expect(await response.json()).toMatchObject({ project_id: id, project_name: updatedName });
      await capture('02-updated-project');
    });

    await test.step('Delete the project and verify it remains absent after reload', async () => {
      await page.getByRole('button', { name: 'Delete Project', exact: true }).click();
      const dialog = page.getByRole('dialog', { name: 'Delete Project?', exact: true });
      const deleted = page.waitForResponse(response =>
        new URL(response.url()).pathname === `/api/projects/${id}` && response.request().method() === 'DELETE');
      await dialog.getByRole('button', { name: 'Delete Project', exact: true }).click();
      expect((await deleted).status()).toBe(204);
      await expect(page).toHaveURL(/\/svelte\/?$/);
      await page.reload();
      await expect(page.getByText('No projects yet')).toBeVisible();
      expect((await request.get(`/api/projects/${id}`)).status()).toBe(404);
      const projects = await request.get('/api/projects');
      expect(await projects.json()).toEqual([]);
      await capture('03-deleted-project');
    });
  } finally {
    if (id) await request.delete(`/api/projects/${id}`);
  }
});
