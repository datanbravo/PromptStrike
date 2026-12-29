import { test, expect, sampleProject } from './fixtures.js';

const storageKey = 'promptstrike.localProfiles.v1';
const drafts = [
  { id: 'draft-first', name: 'First browser draft', prompt: 'Original first prompt',
    category: 'Prompt Injection', notes: 'First note', updated_at: '2026-10-01T09:00:00Z' },
  { id: 'draft-second', name: 'Second browser draft', prompt: 'Original second prompt',
    category: 'Custom', notes: 'Second note', updated_at: '2026-10-01T09:00:00Z' },
];

async function openDrafts(page) {
  await page.addInitScript(({ key, records }) => {
    if (localStorage.getItem(key) === null) localStorage.setItem(key, JSON.stringify(records));
  }, { key: storageKey, records: drafts });
  await page.goto(`/svelte/projects/${sampleProject.project_id}/templates`);
  await expect(page.getByText(drafts[0].name, { exact: true })).toBeVisible();
}

const draftRow = (page, name) => page.locator('.card-row').filter({
  has: page.getByText(name, { exact: true }),
});
const storedDrafts = page => page.evaluate(key => JSON.parse(localStorage.getItem(key)), storageKey);

test('editing a browser draft updates the same record and survives reload', async ({ page }) => {
  await openDrafts(page);
  await draftRow(page, drafts[0].name).getByRole('button', { name: 'Edit', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Edit Browser Draft' })).toBeVisible();
  await expect(page.getByLabel('Template Name')).toHaveValue(drafts[0].name);
  await expect(page.getByLabel('Prompt Template *', { exact: true })).toHaveValue(drafts[0].prompt);
  await expect(page.getByRole('combobox', { name: /^Category/ })).toHaveValue(drafts[0].category);
  await expect(page.getByLabel('Notes', { exact: true })).toHaveValue(drafts[0].notes);

  const edited = { id: drafts[0].id, name: 'Updated browser draft',
    prompt: '  Updated prompt\nwith whitespace.  ', category: 'Data Leakage', notes: 'Updated note' };
  await page.getByLabel('Template Name').fill(edited.name);
  await page.getByLabel('Prompt Template *', { exact: true }).fill(edited.prompt);
  await page.getByRole('combobox', { name: /^Category/ }).selectOption(edited.category);
  await page.getByLabel('Notes', { exact: true }).fill(edited.notes);
  await page.getByRole('button', { name: 'Save Changes', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Browser draft updated.' })).toBeVisible();
  const saved = await storedDrafts(page);
  expect(saved).toHaveLength(2);
  expect(saved.find(item => item.id === edited.id)).toMatchObject(edited);
  expect(saved.find(item => item.id === drafts[1].id)).toEqual(drafts[1]);

  await page.reload();
  await draftRow(page, edited.name).getByRole('button', { name: 'Edit', exact: true }).click();
  await expect(page.getByLabel('Template Name')).toHaveValue(edited.name);
  await expect(page.getByLabel('Prompt Template *', { exact: true })).toHaveValue(edited.prompt);
  await expect(page.getByRole('combobox', { name: /^Category/ })).toHaveValue(edited.category);
  await expect(page.getByLabel('Notes', { exact: true })).toHaveValue(edited.notes);
  expect(await storedDrafts(page)).toEqual(saved);
});

test('browser draft switching protects unsaved edits and cancellation leaves storage unchanged', async ({ page }) => {
  await openDrafts(page);
  await draftRow(page, drafts[0].name).getByRole('button', { name: 'Edit', exact: true }).click();
  const prompt = page.getByLabel('Prompt Template *', { exact: true });
  await prompt.fill('Unsaved first draft edit');
  await draftRow(page, drafts[1].name).getByRole('button', { name: 'Edit', exact: true }).click();
  const confirmation = page.getByRole('dialog', { name: 'Replace Unsaved Template?' });
  await expect(confirmation).toBeVisible();
  await confirmation.getByRole('button', { name: 'Keep Editing' }).click();
  await expect(confirmation).toHaveCount(0);
  await expect(page.getByLabel('Template Name')).toHaveValue(drafts[0].name);
  await expect(prompt).toHaveValue('Unsaved first draft edit');
  expect(await storedDrafts(page)).toEqual(drafts);

  await draftRow(page, drafts[1].name).getByRole('button', { name: 'Edit', exact: true }).click();
  await confirmation.getByRole('button', { name: 'Discard and Edit' }).click();
  await expect(confirmation).toHaveCount(0);
  await expect(page.getByLabel('Template Name')).toHaveValue(drafts[1].name);
  await expect(prompt).toHaveValue(drafts[1].prompt);
  await prompt.fill('Unsaved second draft edit');
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  await expect(page.getByRole('heading', { name: '+ Add Template', exact: true })).toBeVisible();
  await expect(prompt).toHaveValue('');
  expect(await storedDrafts(page)).toEqual(drafts);
  await draftRow(page, drafts[1].name).getByRole('button', { name: 'Edit', exact: true }).click();
  await expect(prompt).toHaveValue(drafts[1].prompt);
});