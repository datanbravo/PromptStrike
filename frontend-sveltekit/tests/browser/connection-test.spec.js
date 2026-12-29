import { test, expect, sampleProject } from './fixtures.js';

test('project tests use and clear temporary keys on success and authentication failure', async ({ page }) => {
  const models = ['one', 'two'].map(id => ({
    llm_id: id, name: `Hosted ${id}`, provider: 'OpenAI', model: 'fixture-model',
    connection_url: 'https://models.example.test/v1', connection_status: 'unknown'
  }));
  const project = { ...sampleProject, llms: models };
  await page.route('**/openapi.json', route => route.fulfill({ json: { paths: {
    '/api/projects/{project_id}/llms/{llm_id}/test': { post: {} }
  } } }));
  await page.route(`**/api/projects/${project.project_id}`, route => route.fulfill({ json: project }));
  const requests = [];
  let reject = false;
  await page.route(`**/api/projects/${project.project_id}/llms/*/test`, route => {
    requests.push({ url: route.request().url(), body: route.request().postDataJSON() });
    return route.fulfill({ status: reject ? 401 : 200, json: reject
      ? { detail: 'Authentication failed.' } : { status: 'connected', message: 'Connection verified.' } });
  });
  await page.goto(`/svelte/projects/${project.project_id}/llms`);
  const first = page.getByRole('article').filter({ hasText: 'Hosted one' });
  const second = page.getByRole('article').filter({ hasText: 'Hosted two' });
  const key = first.getByLabel('Temporary API key (optional)', { exact: false });
  await expect(key).toHaveAttribute('type', 'password');
  await key.fill('fixture-key');
  await second.getByLabel('Temporary API key (optional)', { exact: false }).fill('other-fixture-key');
  await first.getByRole('button', { name: 'Test Connection', exact: true }).click();
  await expect(first.getByRole('status')).toContainText('Connection established');
  expect(requests).toEqual([{ url: `http://127.0.0.1:5174/api/projects/${project.project_id}/llms/one/test`, body: { api_key: 'fixture-key' } }]);
  await expect(key).toHaveValue('');
  await expect(second.getByLabel('Temporary API key (optional)', { exact: false })).toHaveValue('');

  reject = true;
  await key.fill('invalid-fixture-key');
  await first.getByRole('button', { name: 'Test Connection', exact: true }).click();
  await expect(first.getByRole('status')).toContainText('Authentication failed');
  await expect(key).toHaveValue('');
  expect(requests[1].body).toEqual({ api_key: 'invalid-fixture-key' });

  reject = false;
  await first.getByRole('button', { name: 'Test Connection', exact: true }).click();
  await expect(first.getByRole('status')).toContainText('Connection established');
  expect(requests[2].body).toBeNull();
  const stored = await page.evaluate(() => JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage)]));
  expect(stored).not.toContain('fixture-key');
  await key.fill('unsent-fixture-key');
  await page.reload();
  await expect(key).toHaveValue('');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});
