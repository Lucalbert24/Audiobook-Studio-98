import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

import { ORACLE_MESSAGES } from '../src/data/oracleLines.js';
import { createOracleDeck, createSeededRng, shuffleWithSeed } from '../src/data/oracleDeck.js';
import {
  MEDIA_EDITIONS,
  MEDIA_FORMATS,
  MEDIA_FORMAT_LAYOUTS,
  getMediaCanvasDimensions,
} from '../src/components/physicalMedia.js';

const UI_DIR = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');

test('Oracle deck preserves all 108 phrases and never uses Math.random()', () => {
  assert.equal(ORACLE_MESSAGES.length, 108);
  const deckSrc = fs.readFileSync(path.join(UI_DIR, 'src/data/oracleDeck.js'), 'utf8');
  assert.equal(deckSrc.includes('Math.random'), false, 'oracleDeck.js must not use Math.random()');
});

test('Oracle deterministic shuffle produces identical sequence for identical seeds', () => {
  const seed = 1735400000123;
  const seqA = shuffleWithSeed(ORACLE_MESSAGES, seed);
  const seqB = shuffleWithSeed(ORACLE_MESSAGES, seed);
  assert.deepEqual(seqA, seqB);
  assert.equal(seqA.length, ORACLE_MESSAGES.length);
  // Seeded PRNG is deterministic
  const r1 = createSeededRng(seed);
  const r2 = createSeededRng(seed);
  for (let i = 0; i < 20; i += 1) {
    assert.equal(r1(), r2());
  }
});

test('Oracle deterministic shuffle produces different sequences for different seeds', () => {
  const seqA = shuffleWithSeed(ORACLE_MESSAGES, 1735400000123);
  const seqB = shuffleWithSeed(ORACLE_MESSAGES, 1735400000124);
  assert.notDeepEqual(seqA, seqB);
});

test('Oracle deck yields zero repeated phrases across a full 108-entry cycle and continues cleanly', () => {
  const deck = createOracleDeck(ORACLE_MESSAGES, 1735400000999);
  const firstCycle = [];
  for (let i = 0; i < ORACLE_MESSAGES.length; i += 1) {
    const draw = deck.next();
    assert.equal(draw.cycle, 0);
    firstCycle.push(draw.message);
  }
  assert.equal(new Set(firstCycle).size, ORACLE_MESSAGES.length, 'All 108 phrases must appear once per cycle');

  // Cycle 2 should reshuffle deterministically with zero repeats across its 108 entries
  const secondCycle = [];
  for (let i = 0; i < ORACLE_MESSAGES.length; i += 1) {
    const draw = deck.next();
    assert.equal(draw.cycle, 1);
    secondCycle.push(draw.message);
  }
  assert.equal(new Set(secondCycle).size, ORACLE_MESSAGES.length);
  assert.notDeepEqual(firstCycle, secondCycle);
});

test('Physical Media format layouts preserve natural aspect ratios (square vs horizontal cassette)', () => {
  for (const sqFormat of ['jewel-case', 'compact-disc', 'minidisc']) {
    const layout = getMediaCanvasDimensions(sqFormat);
    assert.equal(layout.orientation, 'square', `${sqFormat} must be square`);
    assert.equal(layout.artBox.w, layout.artBox.h, `${sqFormat} artBox must be 1:1 square`);
  }
  const casLayout = getMediaCanvasDimensions('cassette');
  assert.equal(casLayout.orientation, 'horizontal', 'cassette must be horizontal');
  assert.ok(casLayout.artBox.w > casLayout.artBox.h, 'cassette artBox must be wider than tall');
  const ratio = casLayout.artBox.w / casLayout.artBox.h;
  assert.ok(Math.abs(ratio - 16 / 9) < 0.01, `cassette artBox ratio should match 16:9, got ${ratio}`);
});

test('Every physical media format and approved edition exists on disk', () => {
  for (const fmt of MEDIA_FORMATS) {
    assert.ok(MEDIA_FORMAT_LAYOUTS[fmt.id], `Missing layout for ${fmt.id}`);
    const editions = MEDIA_EDITIONS[fmt.id];
    assert.ok(Array.isArray(editions) && editions.length >= 3, `Expected editions for ${fmt.id}`);
    for (const ed of editions) {
      if (!ed.asset) continue;
      const abs = path.resolve(UI_DIR, ed.asset);
      assert.ok(fs.existsSync(abs), `Missing physical media asset ${ed.id}: ${abs}`);
    }
  }
});

test('Fixed Win98 main window CSS enforces no vertical page scroll and bounded book cover', () => {
  const css = fs.readFileSync(path.join(UI_DIR, 'src/styles/win98-vaporwave.css'), 'utf8');
  assert.ok(css.includes('.win98-window.main-app-window'), 'Expected .main-app-window fixed geometry class');
  assert.ok(css.includes('overflow: hidden;'), 'Expected overflow: hidden on root desktop shell');
  assert.ok(css.includes('-webkit-line-clamp: 3'), 'Expected line-clamp on book cover title');
  assert.ok(css.includes('.oracle-portrait-frame'), 'Expected dedicated .oracle-portrait-frame');
});

test('Win98 Vaporwave scrollbar CSS styles vertical, horizontal, buttons, tracks, and pressed states for WKWebView', () => {
  const css = fs.readFileSync(path.join(UI_DIR, 'src/styles/win98-vaporwave.css'), 'utf8');
  const requiredSelectors = [
    '*::-webkit-scrollbar',
    '*::-webkit-scrollbar-track',
    '*::-webkit-scrollbar-track-piece:active',
    '*::-webkit-scrollbar-thumb',
    '*::-webkit-scrollbar-thumb:active',
    '*::-webkit-scrollbar-button',
    '*::-webkit-scrollbar-button:start:increment',
    '*::-webkit-scrollbar-button:end:decrement',
    '*::-webkit-scrollbar-button:active',
    '*::-webkit-scrollbar-button:vertical:start:decrement',
    '*::-webkit-scrollbar-button:vertical:end:increment',
    '*::-webkit-scrollbar-button:horizontal:start:decrement',
    '*::-webkit-scrollbar-button:horizontal:end:increment',
    '*::-webkit-scrollbar-corner',
  ];
  for (const selector of requiredSelectors) {
    assert.ok(css.includes(selector), `Expected scrollbar selector: ${selector}`);
  }
  assert.ok(
    css.includes(":root[data-theme='midnight-tokyo']") && css.includes(":root[data-theme='after-hours']"),
    'Expected dark-theme scrollbar arrow overrides'
  );
  assert.equal(
    /\bscrollbar-(width|color)\s*:/.test(css),
    false,
    'Must not set standard scrollbar-width/scrollbar-color, which disables ::-webkit-scrollbar in modern WKWebView'
  );
});
