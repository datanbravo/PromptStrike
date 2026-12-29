import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const root = join(import.meta.dirname, '..', 'src');
const read = path => readFileSync(join(root, path), 'utf8');

test('Header uses the provided image artwork instead of the PS badge', () => {
  const layout = read('routes/+layout.svelte');
  const logo = readFileSync(join(root, 'lib/assets/promptstrike-mark.png'));
  assert.match(layout, /import brandMark from ["']\.\.\/lib\/assets\/promptstrike-mark\.png["']/);
  assert.match(layout, /<img\s+class="brand-logo-image"\s+src=\{brandMark\}/);
  assert.doesNotMatch(layout, /<span class="brand-logo">PS<\/span>/);
  assert.equal(logo.subarray(1, 4).toString(), 'PNG');
});

test('User menu groups theme options inside a collapsed Appearance section', () => {
  const layout = read('routes/+layout.svelte');
  assert.match(layout, /<details class="analyst-menu">/);
  assert.match(layout, /<details class="appearance-section">/);
  assert.match(layout, /<summary class="appearance-trigger">/);
  assert.match(layout, /Appearance/);
  assert.match(layout, /Light mode/);
  assert.match(layout, /Dark mode/);
  assert.match(layout, /closest\(["']\.analyst-menu["']\)/);
});

test('Desktop sidebar fits its grid track and preserves workspace padding', () => {
  const css = read('lib/layout-refinements.css');
  assert.match(css, /grid-template-columns: 215px minmax\(0, 1fr\)/);
  assert.match(css, /\.workspace-side\s*\{\s*width: auto;\s*min-width: 0/);
  assert.match(css, /\.workspace-main\s*\{ padding: 18px 22px 22px/);
  assert.match(css, /\.workspace-shell \{ min-height: 0; \}/);
});

test('Dashboard uses document scroll instead of a second forced scroll pane', () => {
  const css = read('lib/layout-refinements.css');
  assert.match(css, /\.app-frame:has\(\.dashboard-grid\) > \.content\s*\{/);
  assert.match(css, /overflow-y: visible/);
});
