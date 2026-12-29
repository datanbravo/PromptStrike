import { test, expect, sampleProject } from './fixtures.js';

test('editing another template asks before replacing unsaved form content', async ({ page }) => {
  const path = `/api/projects/${sampleProject.project_id}/templates`;
  const templates = [
    { template_id: '11111111-2222-4333-8444-555555555555', prompt_content: {
      template_name: 'Stored first', content: 'First prompt', payload: [],
    } },
    { template_id: '22222222-3333-4444-8555-666666666666', prompt_content: {
      template_name: 'Stored second', content: 'Second prompt', payload: [],
    } },
  ];
  await page.route('**/openapi.json', route => route.fulfill({ json: { paths: {
    '/api/projects/{project_id}/templates': { get: {} },
    '/api/projects/{project_id}/templates/{template_id}': { put: {} },
  } } }));
  await page.route(url => url.pathname === path, route => route.fulfill({ json: templates }));
  await page.goto(`/svelte/projects/${sampleProject.project_id}/templates`);
  await expect(page.getByText('Stored second', { exact: true })).toBeVisible();

  const prompt = page.getByLabel('Prompt Template *', { exact: true });
  const name = page.getByLabel('Template Name');
  await name.fill('My unsaved draft');
  await prompt.fill('Draft {{entrypoint}}');
  await page.getByRole('button', { name: 'Edit', exact: true }).first().click();
  const confirmation = page.getByRole('dialog', { name: 'Replace Unsaved Template?' });
  await expect(confirmation).toBeVisible();
  await confirmation.getByRole('button', { name: 'Keep Editing' }).click();
  await expect(confirmation).toHaveCount(0);
  await expect(name).toHaveValue('My unsaved draft');
  await expect(prompt).toHaveValue('Draft {{entrypoint}}');

  await page.getByRole('button', { name: 'Edit', exact: true }).first().click();
  await confirmation.getByRole('button', { name: 'Discard and Edit' }).click();
  await expect(confirmation).toHaveCount(0);
  await expect(name).toHaveValue('Stored first');
  await expect(prompt).toHaveValue('First prompt');
  await prompt.fill('Unsaved change to first');
  await page.getByRole('button', { name: 'Edit', exact: true }).nth(1).click();
  await expect(confirmation).toBeVisible();
  await confirmation.getByRole('button', { name: 'Keep Editing' }).click();
  await expect(prompt).toHaveValue('Unsaved change to first');
});

test('blank edit boxes block saving with entrypoints but are ignored without them', async ({ page }) => {
  const path = `/api/projects/${sampleProject.project_id}/templates`;
  const templates = [
    { template_id: '11111111-2222-4333-8444-555555555555', prompt_content: {
      template_name: 'Two entrypoints', content: '{{entrypoint}} then {{entrypoint}}',
      payload: ['first', 'second'],
    } },
    { template_id: '22222222-3333-4444-8555-666666666666', prompt_content: {
      template_name: 'No entrypoints', content: 'Plain prompt',
    } },
  ];
  const updates = [];
  await page.route('**/openapi.json', route => route.fulfill({ json: { paths: {
    '/api/projects/{project_id}/templates': { get: {} },
    '/api/projects/{project_id}/templates/{template_id}': { put: {} },
  } } }));
  await page.route(url => url.pathname === path || url.pathname.startsWith(`${path}/`), async route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: templates });
    updates.push(route.request().postDataJSON());
    return route.fulfill({ json: {
      template_id: new URL(route.request().url()).pathname.split('/').at(-1),
      ...updates.at(-1),
    } });
  });
  await page.goto(`/svelte/projects/${sampleProject.project_id}/templates`);
  await expect(page.getByText('No entrypoints', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Edit', exact: true }).first().click();
  const save = page.getByRole('button', { name: 'Save Changes', exact: true });
  await page.getByRole('button', { name: '+ Add Payload', exact: true }).click();
  await page.getByRole('textbox', { name: 'Payload 3', exact: true }).fill('third');
  await page.getByRole('textbox', { name: 'Payload 2', exact: true }).fill('');
  await expect(page.getByText('Fill or remove blank payload boxes before saving.', { exact: true })).toBeVisible();
  await expect(save).toBeDisabled();
  expect(updates).toHaveLength(0);
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  await page.getByRole('button', { name: 'Edit', exact: true }).nth(1).click();
  await page.getByRole('button', { name: '+ Add Payload', exact: true }).click();
  await expect(page.getByRole('textbox', { name: 'Payload 1', exact: true })).toHaveValue('');
  await expect(save).toBeEnabled();
  await save.click();
  await expect(page.getByText('Shared template updated.', { exact: true })).toBeVisible();
  expect(updates).toHaveLength(1);
  expect(updates[0].prompt_content).not.toHaveProperty('payload');
});

test('shared template saving requires a payload for each entrypoint', async ({ page }) => {
  const path = `/api/projects/${sampleProject.project_id}/templates`;
  const saved = [];
  await page.route('**/openapi.json', route => route.fulfill({ json: { paths: {
    '/api/projects/{project_id}/templates': { get: {}, post: {} },
  } } }));
  await page.route(url => url.pathname === path, async route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: [] });
    saved.push(route.request().postDataJSON());
    return route.fulfill({ status: 201, json: {
      template_id: '11111111-2222-4333-8444-555555555555',
      ...saved.at(-1),
    } });
  });
  await page.goto(`/svelte/projects/${sampleProject.project_id}/templates`);
  const prompt = page.getByLabel('Prompt Template *', { exact: true });
  const payloads = page.getByLabel('Payloads (one per line; server templates only)', { exact: true });
  const save = page.getByRole('button', { name: 'Save Shared Template', exact: true });
  await prompt.fill('A {{entrypoint}} B {{entrypoint}}');
  await payloads.fill('first');
  const countWarning = page.getByRole('status').filter({ hasText: 'Match these counts before saving a shared template.' });
  await expect(countWarning).toContainText('2 {{entrypoint}} placeholders');
  await expect(countWarning).toContainText('1 payload');
  await expect(save).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Save Browser Draft' })).toBeEnabled();
  expect(saved).toHaveLength(0);
  await payloads.fill('first\nsecond');
  await expect(save).toBeEnabled();
  await save.click();
  await expect(page.getByText('Template saved to the shared project service.', { exact: true })).toBeVisible();
  expect(saved[0].prompt_content.payload).toEqual(['first', 'second']);
});

for (const mode of ['create', 'edit']) {
  test(`${mode} locks fields during save and safely handles failed requests`, async ({ page }) => {
    const templateId = '11111111-2222-4333-8444-555555555555';
    const path = `/api/projects/${sampleProject.project_id}/templates`;
    const template = { template_id: templateId, prompt_content: {
      template_name: 'Original template', content: 'Original {{entrypoint}} prompt', payload: ['first'],
      template_note: 'Original note', template_category: 'Custom',
    } };
    let wrote = false;
    let releaseSave;
    const saveGate = new Promise(resolve => { releaseSave = resolve; });
    await page.route('**/openapi.json', route => route.fulfill({ json: { paths: {
      '/api/projects/{project_id}/templates': { get: {}, post: {} },
      '/api/projects/{project_id}/templates/{template_id}': { put: {} },
    } } }));
    await page.route(url => url.pathname === path || url.pathname === `${path}/${templateId}`, async route => {
      if (route.request().method() === 'GET') {
        return wrote
          ? route.fulfill({ status: 503, json: { detail: 'Template refresh failed' } })
          : route.fulfill({ json: [template] });
      }
      expect(route.request().method()).toBe(mode === 'edit' ? 'PUT' : 'POST');
      await saveGate;
      wrote = true;
      return mode === 'edit'
        ? route.fulfill({ json: { ...template, ...route.request().postDataJSON() } })
        : route.fulfill({ status: 422, json: { detail: 'Template save rejected' } });
    });
    await page.goto(`/svelte/projects/${sampleProject.project_id}/templates`);
    await expect(page.getByText('Original template', { exact: true })).toBeVisible();
    if (mode === 'edit') await page.getByRole('button', { name: 'Edit', exact: true }).click();
    const name = page.getByLabel('Template Name');
    const prompt = page.getByLabel('Prompt Template *', { exact: true });
    const note = page.getByLabel('Notes', { exact: true });
    const category = page.getByRole('combobox', { name: /^Category/ });
    const payload = mode === 'edit'
      ? page.getByRole('textbox', { name: 'Payload 1', exact: true })
      : page.getByLabel('Payloads (one per line; server templates only)', { exact: true });
    await name.fill('Changed name');
    await prompt.fill('Changed {{entrypoint}} prompt');
    await note.fill('Changed note');
    await payload.fill('changed payload');
    await page.getByRole('button', { name: mode === 'edit' ? 'Save Changes' : 'Save Shared Template', exact: true }).click();
    try {
      for (const field of [name, prompt, note, category, payload]) await expect(field).toBeDisabled();
      await expect(page.getByRole('button', { name: '+ Add Payload', exact: true })).toBeDisabled();
    } finally {
      releaseSave();
    }
    await expect(page.getByRole('alert')).toContainText(mode === 'edit' ? 'Template refresh failed' : 'Template save rejected');
    for (const field of [name, prompt, note, category]) await expect(field).toBeEnabled();
    if (mode === 'edit') {
      await expect(page.getByText('Shared template updated.', { exact: true })).toBeVisible();
      await expect(page.getByRole('button', { name: 'Edit', exact: true })).toHaveCount(0);
      await expect(page.getByText('Original template', { exact: true })).toHaveCount(0);
    } else {
      await expect(name).toHaveValue('Changed name');
      await expect(prompt).toHaveValue('Changed {{entrypoint}} prompt');
      await expect(note).toHaveValue('Changed note');
      await expect(payload).toHaveValue('changed payload');
    }
  });
}

test('editing multiline payloads preserves boundaries through save, cancel, add and remove', async ({ page }) => {
  const templateId = '11111111-2222-4333-8444-555555555555';
  const path = `/api/projects/${sampleProject.project_id}/templates`;
  let template = {
    template_id: templateId,
    prompt_content: {
      template_name: 'Multiline template', content: '{{entrypoint}} {{entrypoint}}',
      payload: ['first\nsecond', ' third\nfourth '],
      template_note: 'Keep this note', template_category: 'Custom',
    },
  };
  const updates = [];
  await page.route('**/openapi.json', route => route.fulfill({ json: { paths: {
    '/api/projects/{project_id}/templates': { get: {}, post: {} },
    '/api/projects/{project_id}/templates/{template_id}': { put: {}, delete: {} },
  } } }));
  await page.route(url => url.pathname === path || url.pathname === `${path}/${templateId}`, async route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: [template] });
    expect(route.request().method()).toBe('PUT');
    expect(new URL(route.request().url()).pathname).toBe(`${path}/${templateId}`);
    updates.push(route.request().postDataJSON());
    template = { ...template, ...updates.at(-1) };
    return route.fulfill({ json: template });
  });

  await page.goto(`/svelte/projects/${sampleProject.project_id}/templates`);
  const edit = page.getByRole('button', { name: 'Edit', exact: true });
  const first = page.getByRole('textbox', { name: 'Payload 1', exact: true });
  const second = page.getByRole('textbox', { name: 'Payload 2', exact: true });
  await edit.click();
  await expect(first).toHaveValue('first\nsecond');
  await expect(second).toHaveValue(' third\nfourth ');
  await first.fill('first\nedited second\nnew line');
  await page.getByRole('button', { name: 'Save Changes' }).click();
  await expect(page.getByText('Shared template updated.', { exact: true })).toBeVisible();
  expect(updates).toEqual([{ prompt_content: {
    template_name: 'Multiline template', content: '{{entrypoint}} {{entrypoint}}',
    payload: ['first\nedited second\nnew line', ' third\nfourth '],
    template_note: 'Keep this note', template_category: 'Custom',
  } }]);

  await edit.click();
  await expect(first).toHaveValue('first\nedited second\nnew line');
  await first.fill('Discard this change');
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  await edit.click();
  await expect(first).toHaveValue('first\nedited second\nnew line');
  expect(updates).toHaveLength(1);

  await page.getByRole('button', { name: 'Remove Payload 1', exact: true }).click();
  await expect(first).toHaveValue(' third\nfourth ');
  await page.getByRole('button', { name: '+ Add Payload', exact: true }).click();
  await second.fill('new\nmultiline payload');
  await page.getByRole('button', { name: 'Save Changes' }).click();
  await expect(page.getByText('Shared template updated.', { exact: true })).toBeVisible();
  expect(updates).toHaveLength(2);
  expect(updates[1].prompt_content.payload).toEqual([' third\nfourth ', 'new\nmultiline payload']);
});

for (const initialNote of ['', '  Review this template  ']) {
  test(`optional metadata round trips when creating with ${initialNote ? 'only a note' : 'only a category'}`, async ({ page }) => {
    const id = '11111111-2222-4333-8444-555555555555';
    const path = `/api/projects/${sampleProject.project_id}/templates`;
    let template;
    const writes = [];
    await page.route('**/openapi.json', route => route.fulfill({ json: { paths: {
      '/api/projects/{project_id}/templates': { get: {}, post: {} },
      '/api/projects/{project_id}/templates/{template_id}': { put: {} },
    } } }));
    await page.route(url => url.pathname === path || url.pathname === `${path}/${id}`, async route => {
      const method = route.request().method();
      if (method === 'GET') return route.fulfill({ json: template ? [template] : [] });
      const { prompt_content } = route.request().postDataJSON();
      writes.push({ method, ...prompt_content });
      template = { template_id: id, prompt_content };
      return route.fulfill({ status: method === 'POST' ? 201 : 200, json: template });
    });

    await page.goto(`/svelte/projects/${sampleProject.project_id}/templates`);
    const notes = page.getByLabel('Notes', { exact: true });
    const category = page.getByRole('combobox', { name: /^Category/ });
    const prompt = 'Metadata test prompt';
    await page.getByLabel('Template Name').fill('Optional fields');
    await page.getByLabel('Prompt Template *', { exact: true }).fill(prompt);
    const states = [
      [initialNote, initialNote ? '' : 'Custom'],
      [initialNote ? '' : ' Updated note ', initialNote ? 'Instruction Hierarchy' : ''],
      ['', ''],
    ];
    for (const [index, [note, selectedCategory]] of states.entries()) {
      await notes.fill(note);
      await category.selectOption(selectedCategory);
      await page.getByRole('button', { name: index ? 'Save Changes' : 'Save Shared Template', exact: true }).click();
      await expect(page.getByText(index ? 'Shared template updated.' : 'Template saved to the shared project service.', { exact: true })).toBeVisible();
      expect(writes[index]).toEqual({
        method: index ? 'PUT' : 'POST', template_name: 'Optional fields', content: prompt,
        template_note: note || null, template_category: selectedCategory || null,
      });
      await page.reload();
      const row = page.locator('.card-row').filter({ hasText: 'Optional fields' });
      await expect(row).toContainText(selectedCategory || 'No category');
      await row.getByRole('button', { name: 'Inspect' }).click();
      await expect(page.locator('.pre-box')).toHaveText(note ? `${prompt} Note: ${note}` : prompt);
      await row.getByRole('button', { name: 'Edit', exact: true }).click();
      await expect(notes).toHaveValue(note);
      await expect(category).toHaveValue(selectedCategory);
    }
  });
}
