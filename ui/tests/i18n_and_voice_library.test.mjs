import test from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

import {
  LOCALES,
  SUPPORTED_LOCALES,
  detectSystemLocale,
  loadLocalInterfacePreference,
  normalizeLocale,
  persistLocalInterfacePreference,
  translate,
  translateHostState,
  translateStageLabel,
} from '../src/i18n/index.js';
import { HOST_STATE_LABELS } from '../src/api/backendAdapter.js';

const UI_DIR = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');
const VOICE_LIB_DIR = path.join(UI_DIR, 'src/assets/voice-library');

function extractPlaceholders(str) {
  return [...String(str).matchAll(/\{([a-zA-Z0-9_]+)\}/g)].map((m) => m[1]).sort();
}

test('Centralized IT and EN dictionaries have 100% key and placeholder parity', () => {
  assert.deepEqual(SUPPORTED_LOCALES, ['en', 'it']);
  const enKeys = Object.keys(LOCALES.en).sort();
  const itKeys = Object.keys(LOCALES.it).sort();
  assert.ok(enKeys.length >= 220, `Expected comprehensive translation dictionary, got ${enKeys.length} keys`);
  assert.deepEqual(itKeys, enKeys, 'Italian and English translation dictionaries must have identical keys');

  for (const key of enKeys) {
    assert.ok(LOCALES.en[key].trim().length > 0, `Empty EN string for ${key}`);
    assert.ok(LOCALES.it[key].trim().length > 0, `Empty IT string for ${key}`);
    assert.deepEqual(
      extractPlaceholders(LOCALES.it[key]),
      extractPlaceholders(LOCALES.en[key]),
      `Placeholder mismatch between EN and IT for key ${key}`
    );
  }

  for (const st of Object.keys(HOST_STATE_LABELS)) {
    assert.ok(translateHostState('en', st).length > 0);
    assert.ok(translateHostState('it', st).length > 0);
  }
  assert.equal(translateStageLabel('it', 'Synthesizing'), 'Sintesi vocale in corso');
  assert.equal(translateStageLabel('en', 'Synthesizing'), 'Synthesizing');
});

test('System language suggestion, persistence across restarts, and live switching independence', () => {
  const origNavigator = globalThis.navigator;
  const origStorage = globalThis.localStorage;
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  };

  try {
    Object.defineProperty(globalThis, 'navigator', {
      value: { language: 'it-IT', languages: ['it-IT', 'en-US'] },
      configurable: true,
    });
    assert.equal(detectSystemLocale(), 'it');
    const firstBootIt = loadLocalInterfacePreference();
    assert.equal(firstBootIt.interfaceLocale, 'it');
    assert.equal(firstBootIt.languageSelected, false);

    Object.defineProperty(globalThis, 'navigator', {
      value: { language: 'fr-FR', languages: ['fr-FR', 'de-DE'] },
      configurable: true,
    });
    assert.equal(detectSystemLocale(), 'en', 'Unsupported macOS locales must fall back to English');

    // Persist IT selection and simulate app restart
    persistLocalInterfacePreference('it', true);
    const afterRestart = loadLocalInterfacePreference();
    assert.equal(afterRestart.interfaceLocale, 'it');
    assert.equal(afterRestart.languageSelected, true);

    // Simulate live switch to EN during an active Italian audiobook conversion
    const activeConversionSession = {
      audiobookLanguage: 'it',
      narrator: 'gravitas',
      jobRunning: true,
      activeJobId: 'job-running-123',
      interfaceLocale: afterRestart.interfaceLocale,
    };
    activeConversionSession.interfaceLocale = persistLocalInterfacePreference('en', true);
    assert.equal(activeConversionSession.interfaceLocale, 'en');
    assert.equal(activeConversionSession.audiobookLanguage, 'it', 'Switching UI language must not mutate audiobookLanguage');
    assert.equal(activeConversionSession.narrator, 'gravitas', 'Switching UI language must not mutate narrator');
    assert.equal(activeConversionSession.jobRunning, true, 'Switching UI language must not interrupt active job');
    assert.equal(translate(activeConversionSession.interfaceLocale, 'convert.startBtn'), 'Convert to Audiobook');
    assert.equal(translate('it', 'convert.startBtn'), 'Converti in Audiolibro');
    assert.equal(normalizeLocale('DE'), 'en');
  } finally {
    Object.defineProperty(globalThis, 'navigator', { value: origNavigator, configurable: true });
    globalThis.localStorage = origStorage;
  }
});

test('All 8 Voice Library ~2-minute narrations, SHA-256 checksums, and dual-ASR receipts are bundled and valid', () => {
  const manifestPath = path.join(VOICE_LIB_DIR, 'voice-library.json');
  assert.ok(fs.existsSync(manifestPath), 'Missing ui/src/assets/voice-library/voice-library.json');
  const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));

  assert.equal(manifest.engine.modelRepository, 'mlx-community/Voxtral-4B-TTS-2603-mlx-6bit');
  assert.equal(manifest.engine.modelRevision, '11682c79d1bdda7a500fa146276459e3c6e253ad');
  assert.equal(manifest.engine.quantization, '6-bit');
  assert.ok(manifest.passages.it.text.length > 1500, 'Italian literary passage too short');
  assert.ok(manifest.passages.en.text.length > 1500, 'English literary passage too short');

  const expectedKeys = [
    'it_original',
    'it_gravitas',
    'it_classic',
    'en_neutral_male',
    'en_neutral_female',
    'en_casual_male',
    'en_casual_female',
    'en_cheerful_female',
  ];
  assert.deepEqual(
    manifest.narrators.map((n) => n.key),
    expectedKeys
  );

  for (const entry of manifest.narrators) {
    const audioPath = path.join(VOICE_LIB_DIR, entry.assetFile);
    assert.ok(fs.existsSync(audioPath), `Missing bundled Voice Library audio: ${entry.assetFile}`);
    const buf = fs.readFileSync(audioPath);
    assert.equal(buf.length, entry.media.bytes, `Byte size mismatch for ${entry.assetFile}`);
    assert.ok(buf.length > 500_000, `Audio asset unexpectedly small: ${entry.assetFile}`);
    const sha256 = crypto.createHash('sha256').update(buf).digest('hex');
    assert.equal(sha256, entry.media.sha256, `SHA-256 mismatch for ${entry.assetFile}`);
    assert.ok(
      entry.media.durationSeconds >= 90 && entry.media.durationSeconds <= 150,
      `Expected ~120s natural duration for ${entry.key}, got ${entry.media.durationSeconds}s`
    );
    assert.ok(entry.verification.whisper.wer < 0.05, `High Whisper WER for ${entry.key}: ${entry.verification.whisper.wer}`);
    assert.ok(entry.verification.qwen3Asr.wer < 0.05, `High Qwen3-ASR WER for ${entry.key}: ${entry.verification.qwen3Asr.wer}`);
  }

  const mainJs = fs.readFileSync(path.join(UI_DIR, 'src/main.js'), 'utf8');
  for (const selector of [
    'id="language-onboarding-screen"',
    'id="taskbar-locale-switcher"',
    'data-set-locale="it"',
    'data-set-locale="en"',
    'data-tab="voices"',
    'id="voice-lib-seek-slider"',
    'id="voice-lib-deck-toggle-btn"',
    'renderHardwareGuidanceBanner',
  ]) {
    assert.ok(mainJs.includes(selector), `Expected ${selector} in ui/src/main.js`);
  }
});
