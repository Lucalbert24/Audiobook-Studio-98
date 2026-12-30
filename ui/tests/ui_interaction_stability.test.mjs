import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

import { createRegionPatcher } from '../src/utils/domPatch.js';

const UI_DIR = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');

/**
 * Minimal in-memory DOM shim for testing createRegionPatcher() view-key
 * navigation resets and no-op elision in pure Node without external deps.
 */
function createMockContainer() {
  let _html = '';
  let _mutations = 0;
  return {
    scrollTop: 0,
    scrollLeft: 0,
    childNodes: [],
    get mutations() { return _mutations; },
    get innerHTML() { return _html; },
    set innerHTML(v) {
      _html = String(v);
      _mutations += 1;
    },
    replaceChildren() {
      _html = '';
      _mutations += 1;
    },
  };
}

test('createRegionPatcher skips DOM writes when HTML and viewKey are unchanged', () => {
  const patcher = createRegionPatcher();
  const tabPanel = createMockContainer();
  const oracleLayer = createMockContainer();

  const first = patcher.patch('tab-panel', tabPanel, '<p>Display tab</p>', {
    viewKey: 'display',
    resetScrollOnViewChange: true,
  });
  assert.equal(first.changed, true);
  assert.equal(tabPanel.mutations, 1);

  tabPanel.scrollTop = 240;

  // Dismissing Oracle toast updates only oracle-toast; tab-panel HTML is unchanged.
  const oracleOpen = patcher.patch('oracle-toast', oracleLayer, '<div class="oracle-toast">Hi</div>');
  assert.equal(oracleOpen.changed, true);

  const tabAgain = patcher.patch('tab-panel', tabPanel, '<p>Display tab</p>', {
    viewKey: 'display',
    resetScrollOnViewChange: true,
  });
  assert.equal(tabAgain.changed, false);
  assert.equal(tabPanel.mutations, 1, 'tab-panel must not be mutated on unrelated overlay updates');
  assert.equal(tabPanel.scrollTop, 240, 'tab-panel scrollTop must remain intact');

  const oracleClose = patcher.patch('oracle-toast', oracleLayer, '');
  assert.equal(oracleClose.changed, true);
  assert.equal(tabPanel.scrollTop, 240);
});

test('createRegionPatcher resets scroll only on explicit viewKey navigation', () => {
  const patcher = createRegionPatcher();
  const tabPanel = createMockContainer();

  patcher.patch('tab-panel', tabPanel, '<p>Convert</p>', {
    viewKey: 'convert',
    resetScrollOnViewChange: true,
  });
  tabPanel.scrollTop = 185;
  tabPanel.scrollLeft = 24;

  // Explicit tab navigation from convert -> display resets scroll to 0
  const nav = patcher.patch('tab-panel', tabPanel, '<p>Display</p>', {
    viewKey: 'display',
    resetScrollOnViewChange: true,
  });
  assert.equal(nav.changed, true);
  assert.equal(nav.viewChanged, true);
  assert.equal(tabPanel.scrollTop, 0);
  assert.equal(tabPanel.scrollLeft, 0);
});

test('main.js uses persistent layered regions, AbortController event binding, and poll change guards', () => {
  const mainSrc = fs.readFileSync(path.join(UI_DIR, 'src/main.js'), 'utf8');

  assert.ok(mainSrc.includes('ensureAppShell(app)'), 'render() must mount persistent layered shell');
  assert.ok(mainSrc.includes("regionPatcher.patch('oracle-toast'"), 'Oracle toast must render in its own independent layer');
  assert.ok(mainSrc.includes("regionPatcher.patch('context-menu'"), 'Context menu must render in its own independent layer');
  assert.ok(mainSrc.includes("regionPatcher.patch('tab-panel'"), 'Main tab panel must be patched independently with viewKey');
  assert.ok(mainSrc.includes('bindAbortController?.abort()'), 'bindEvents() must abort previous AbortController to avoid duplicate listeners');
  assert.ok(mainSrc.includes('hostPollSignature() !== prevSignature'), 'refreshHostsAndHealth() must skip render() when state is unchanged');
  assert.ok(mainSrc.includes("e.target?.tagName === 'SELECT'"), 'Global listeners must preserve active native <select> dropdowns');
  assert.ok(mainSrc.includes('focus({ preventScroll: true })'), 'Programmatic focus calls must pass preventScroll: true');

  // wallpaper-select change handler must not trigger full render()
  const wpBlock = mainSrc.match(/getElementById\('wallpaper-select'\)\?\.addEventListener\('change',[\s\S]*?\}\s*,\s*\{\s*signal:\s*bindSignal\s*\}\);/);
  assert.ok(wpBlock, 'Expected wallpaper-select change handler with AbortController signal');
  assert.equal(wpBlock[0].includes('render()'), false, 'wallpaper-select change must not trigger full render()');
});
