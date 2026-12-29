// Scoped browser evidence for V-222608 / PS-222608. Server parser behavior is tested in Python.
import { test, expect, sampleProject } from './fixtures.js';

const metadata = '<project_name>Imported project fixture</project_name><assessment_name>Example</assessment_name>'
  + '<assessment_type>CVI</assessment_type><analyst_initials>QA</analyst_initials>'
  + '<start_date>2026-11-01T00:00:00Z</start_date><end_date>2026-11-02T00:00:00Z</end_date>';
const legacy = `<promptstrike-project version="1.0" scope="metadata-only">${metadata}</promptstrike-project>`;
const full = '<promptstrike-project version="2.0" scope="project">'
  + `<metadata>${metadata}</metadata>`
  + '<llms/><attacks/><assessments/></promptstrike-project>';
const upload = (page, xml) => page.locator('#project-xml-file').setInputFiles({
  name: 'project.xml', mimeType: 'application/xml', buffer: Buffer.from(xml)
});

test('Dashboard downloads project XML and imports a new active project', async ({ page }) => {
  const imported = {...sampleProject, project_id: '9007199254740994', project_name: 'Imported project fixture'};
  let saved = false;
  await page.route('**/api/projects', async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    return route.fulfill({json: saved ? [sampleProject, imported] : [sampleProject]});
  });
  await page.route(`**/api/projects/${imported.project_id}`, route => route.fulfill({json: imported}));
  await page.route(`**/api/projects/${sampleProject.project_id}/export-xml`, route =>
    route.fulfill({contentType: 'application/xml', body: full}));
  await page.route('**/api/projects/import-xml', async (route) => {
    expect(route.request().headers()['content-type']).toBe('application/xml');
    const body = route.request().postData();
    if (body !== legacy && body !== full) return route.fulfill({status: 400, json: {detail: 'Malformed project XML'}});
    saved = true;
    return route.fulfill({status: 201, json: imported});
  });

  await page.goto('/svelte/');
  const pending = page.waitForEvent('download');
  await page.getByRole('button', {name: `Download project XML for ${sampleProject.project_name}`}).click();
  expect((await pending).suggestedFilename()).toBe(`PromptStrike-${sampleProject.project_id}-Project.xml`);
  await upload(page, '<bad>');
  await expect(page.getByText('Malformed project XML')).toBeVisible();
  expect(saved).toBe(false);
  for (const xml of [full, legacy]) {
    await upload(page, xml);
    await expect(page.getByText('Imported project “Imported project fixture”.')).toBeVisible();
    await expect(page.locator('#project-xml-file')).toHaveValue('');
  }
  await expect(page.locator('.project-row.selected').getByRole('link', {name: /Imported project fixture/}))
    .toHaveAttribute('href', new RegExp(imported.project_id));
});
