import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

import {
  TASKBAR_HEIGHT,
  computeAdaptiveWindowLayout,
} from '../src/utils/windowLayout.js';

const UI_DIR = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');

test('Adaptive window layout matches visual targets across all key desktop resolutions', () => {
  const targets = [
    { vw: 1024, vh: 768, w: 700, h: 680 },
    { vw: 1280, vh: 800, w: 780, h: 720 },
    { vw: 1440, vh: 900, w: 880, h: 790 },
    { vw: 1920, vh: 1080, w: 1050, h: 920 },
    { vw: 2560, vh: 1440, w: 1200, h: 1050 },
  ];

  for (const t of targets) {
    const layout = computeAdaptiveWindowLayout(t.vw, t.vh);
    assert.equal(layout.width, t.w, `width at ${t.vw}x${t.vh}`);
    assert.equal(layout.height, t.h, `height at ${t.vw}x${t.vh}`);
    assert.ok(layout.top + layout.height <= t.vh - TASKBAR_HEIGHT, `must not overlap taskbar at ${t.vw}x${t.vh}`);
    assert.ok(layout.left >= 214, `must clear left desktop icons at ${t.vw}x${t.vh}`);
    assert.ok(layout.left + layout.width <= t.vw - 24, `must preserve right desktop margin at ${t.vw}x${t.vh}`);
  }
});

test('Adaptive window sizing is continuous and strictly monotonic without abrupt jumps', () => {
  let prevW = 0;
  let prevH = 0;
  for (let vw = 820; vw <= 2560; vw += 40) {
    const vh = Math.round(vw * 0.625);
    const layout = computeAdaptiveWindowLayout(vw, vh);
    assert.ok(layout.width >= prevW, `width decreased at vw=${vw}: ${layout.width} < ${prevW}`);
    assert.ok(layout.height >= prevH, `height decreased at vh=${vh}: ${layout.height} < ${prevH}`);
    if (prevW > 0) {
      assert.ok(layout.width - prevW <= 40, `abrupt width jump at vw=${vw}: +${layout.width - prevW}`);
      assert.ok(layout.height - prevH <= 40, `abrupt height jump at vh=${vh}: +${layout.height - prevH}`);
    }
    prevW = layout.width;
    prevH = layout.height;
  }
});

test('Maximized mode fills work area without overlapping taskbar, and drag offset stays clamped in viewport', () => {
  const maxLayout = computeAdaptiveWindowLayout(1920, 1080, { mode: 'maximized' });
  assert.equal(maxLayout.left, 8);
  assert.equal(maxLayout.top, 6);
  assert.equal(maxLayout.width, 1920 - 16);
  assert.ok(maxLayout.top + maxLayout.height <= 1080 - TASKBAR_HEIGHT);

  // Extreme drag offset must stay strictly accessible inside the virtual desktop above taskbar
  const dragged = computeAdaptiveWindowLayout(1440, 900, {
    mode: 'normal',
    dragOffset: { dx: 9999, dy: 9999 },
  });
  assert.ok(dragged.left + dragged.width <= 1440 - 8);
  assert.ok(dragged.top + dragged.height <= 900 - TASKBAR_HEIGHT - 4);

  const draggedNeg = computeAdaptiveWindowLayout(1440, 900, {
    mode: 'normal',
    dragOffset: { dx: -9999, dy: -9999 },
  });
  assert.ok(draggedNeg.left >= 8);
  assert.ok(draggedNeg.top >= 4);
});

test('Narrow native window (820x680) fits cleanly with no horizontal overflow or taskbar overlap', () => {
  const layout = computeAdaptiveWindowLayout(820, 680);
  assert.equal(layout.railVisible, false);
  assert.ok(layout.left >= 16);
  assert.ok(layout.left + layout.width <= 820 - 16);
  assert.ok(layout.top + layout.height <= 680 - TASKBAR_HEIGHT);
});

test('CSS uses genuine responsive layout variables without transform: scale() or zoom on main window', () => {
  const css = fs.readFileSync(path.join(UI_DIR, 'src/styles/win98-vaporwave.css'), 'utf8');
  assert.ok(css.includes('--app-win-width'), 'Expected adaptive CSS custom properties');
  assert.ok(css.includes('--ui-density'), 'Expected continuous responsive density variable');
  assert.equal(/\bzoom\s*:/.test(css), false, 'Must not use CSS zoom');
  assert.equal(/\.main-app-window[\s\S]{0,400}transform\s*:\s*scale/.test(css), false, 'Must not use transform: scale() on main window');
});
