import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

import { DEFAULT_THEME_ID, THEMES, THEME_LIST } from '../src/data/themes.js';
import {
  ACTIVE_JOB_STATUSES,
  BackendClient,
  HOST_STATE_LABELS,
  NARRATION_LANGUAGES,
  NARRATION_PROFILES,
  PROTOCOL_VERSION,
  RELEASE_VERSION,
  VOXTRAL_ENGINE_ID,
  categorizeJobs,
  evaluateBackendCompatibility,
  formatDuration,
  formatFileSize,
  getNarrationProfile,
  jobIdentityKey,
  selectStartupAutoRestoreJob,
} from '../src/api/backendAdapter.js';
import { DESKTOP_ICONS, DESKTOP_WALLPAPERS, renderDesktopPixelIcon } from '../src/components/desktop.js';
import { RECYCLE_BIN_ITEMS, VIRTUAL_FILES, getVirtualFileById } from '../src/data/virtualFiles.js';
import { DREAM_SCENES } from '../src/components/dreamMode.js';
import { MEDIA_FORMATS } from '../src/components/physicalMedia.js';
import { ORACLE_MESSAGES } from '../src/data/oracleLines.js';
import {
  ARCHIVE_DOCUMENTS,
  CATALOG_PRODUCTS,
  renderAbandonedMallHtml,
  renderArchivesHtml,
  renderCatalogHtml,
  renderLastWebsiteHtml,
} from '../src/components/secrets.js';
import {
  GENERATED_ASSETS,
  SLOGANS,
  renderAppIconSvg,
  renderBannerSvg,
  renderIcon,
  renderMonogramSvg,
} from '../src/assets/artwork.js';

const UI_DIR = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');

test('Six required themes exist and Dream Corporation is default', () => {
  assert.equal(DEFAULT_THEME_ID, 'dream-corporation');
  assert.equal(THEME_LIST.length, 6);
  const expectedNames = [
    'Dream Corporation',
    'Miami 1989',
    'Midnight Tokyo',
    'Digital Paradise',
    'After Hours',
    'Mallsoft 1997',
  ];
  for (const name of expectedNames) {
    assert.ok(THEME_LIST.some((t) => t.name === name), `Missing theme: ${name}`);
  }
  for (const theme of Object.values(THEMES)) {
    assert.ok(theme.vars['--bevel-light'], `${theme.id} missing bevel-light`);
    assert.ok(theme.vars['--bevel-black'], `${theme.id} missing bevel-black`);
    assert.ok(theme.vars['--title-start'], `${theme.id} missing title-start`);
  }
});

test('Application is exclusively Voxtral TTS with Voxtral Italiano and Voxtral English profiles', () => {
  assert.equal(VOXTRAL_ENGINE_ID, 'voxtral-tts-mlx');
  assert.equal(NARRATION_LANGUAGES.length, 2);
  assert.equal(NARRATION_PROFILES.it.name, 'Voxtral Italiano');
  assert.equal(NARRATION_PROFILES.en.name, 'Voxtral English');
  assert.equal(getNarrationProfile('it').id, 'voxtral-it');
  assert.equal(getNarrationProfile('en').id, 'voxtral-en');

  const client = new BackendClient();
  assert.equal(client.getNarratorPreviewUrl('it'), null);
  assert.equal(formatDuration(3665), '1h 01m 05s');
  assert.equal(formatDuration(125), '2m 05s');
  assert.equal(formatFileSize(176840000), '168.6 MB');
  assert.equal(formatFileSize(0), 'Not Available');

  // Verify no obsolete Kokoro/Reverb/multi-engine selectors remain in frontend JS
  const mainJs = fs.readFileSync(path.join(UI_DIR, 'src/main.js'), 'utf8');
  const adapterJs = fs.readFileSync(path.join(UI_DIR, 'src/api/backendAdapter.js'), 'utf8');
  for (const forbidden of [/\bkokoro\b/i, /\breverb\b/i, /\bengine-select\b/i, /(?<!chapter-)profile-select\b/i]) {
    assert.equal(forbidden.test(mainJs), false, `Unexpected ${forbidden} in main.js`);
    assert.equal(forbidden.test(adapterJs), false, `Unexpected ${forbidden} in backendAdapter.js`);
  }
});

test('Oracle pool has at least 100 unique curated original lines', () => {
  assert.ok(ORACLE_MESSAGES.length >= 100, `Expected >= 100 Oracle lines, got ${ORACLE_MESSAGES.length}`);
  const unique = new Set(ORACLE_MESSAGES.map((line) => line.trim()));
  assert.equal(unique.size, ORACLE_MESSAGES.length, 'Oracle lines must be unique');
  assert.ok(ORACLE_MESSAGES.every((line) => line.trim().length >= 12), 'All Oracle lines should be substantial');
});

test('Physical Media Generator supports all four required formats', () => {
  const ids = MEDIA_FORMATS.map((f) => f.id);
  assert.deepEqual(ids.sort(), ['cassette', 'compact-disc', 'jewel-case', 'minidisc']);
});

test('Dream Mode includes all sixteen approved contemplative scenes', () => {
  assert.equal(DREAM_SCENES.length, 16);
});

test('All curated offline Easter eggs and sub-pages render cleanly', () => {
  assert.ok(ARCHIVE_DOCUMENTS.length >= 5);
  assert.ok(CATALOG_PRODUCTS.length >= 6);
  assert.ok(renderArchivesHtml('memo-98-04').includes('IMC-MEMO-98-0414'));
  assert.ok(renderArchivesHtml('memo-98-04').includes('Luca Alberti'));
  assert.ok(renderCatalogHtml().includes('Memory Recorder 2000'));
  assert.ok(
    renderAbandonedMallHtml([
      { title: 'Test Book', author: 'Test Author', language: 'it', durationSeconds: 3600 },
    ]).includes('Test Book')
  );
  assert.ok(renderLastWebsiteHtml(2001, [], 'home').includes('002001'));
  assert.ok(renderLastWebsiteHtml(2001, [], 'specs').includes('Luca Alberti Edition'));
  assert.ok(renderLastWebsiteHtml(2001, [], 'webring').includes('WEBRING'));
});

test('Original Nano Banana 3 raster assets, direction boards, icons, and LA emblem exist locally', () => {
  assert.ok(SLOGANS.includes('Literature for a future that never happened.'));
  assert.ok(renderAppIconSvg().includes('app-icon.png'));
  assert.ok(renderMonogramSvg().includes('la-emblem.png'));
  assert.ok(renderIcon('book').includes('<svg'));
  assert.ok(renderIcon('chapters').includes('<svg'));
  assert.ok(renderBannerSvg().includes('AUDIOBOOK STUDIO 98'));
  assert.ok(renderBannerSvg().includes('hero-banner.webp'));
  assert.ok(renderBannerSvg().includes('oracle-bust-trigger'));

  for (const [key, relPath] of Object.entries(GENERATED_ASSETS)) {
    const abs = path.resolve(UI_DIR, relPath);
    assert.ok(fs.existsSync(abs), `Missing generated asset ${key}: ${abs}`);
    assert.ok(fs.statSync(abs).size > 1000, `Asset ${key} looks unexpectedly small`);
  }

  for (const board of [
    'src/assets/boards/board-a-japanese-hifi.webp',
    'src/assets/boards/board-b-digital-paradise.webp',
    'src/assets/boards/board-c-mallsoft-memories.webp',
  ]) {
    const abs = path.resolve(UI_DIR, board);
    assert.ok(fs.existsSync(abs), `Missing direction board: ${board}`);
  }
});

test('Virtual desktop icons, wallpapers, and hidden 1998 documents are complete and offline', () => {
  assert.equal(DESKTOP_ICONS.length, 10);
  for (const icon of DESKTOP_ICONS) {
    assert.ok(renderDesktopPixelIcon(icon.icon).length > 40, `Missing pixel icon for ${icon.id}`);
  }
  assert.ok(DESKTOP_WALLPAPERS.length >= 5);

  const expectedFiles = [
    'README_1998.TXT',
    'DO_NOT_DELETE.TXT',
    'MEMORIES.DAT',
    'LETTER_FROM_1998.TXT',
    'Y2K_REPORT.TXT',
    'LUCA_ALBERTI_EDITION.NFO',
    'DREAMS_BACKUP.ZIP',
    'LAST_TRANSMISSION.TXT',
  ];
  for (const name of expectedFiles) {
    assert.ok(VIRTUAL_FILES.some((f) => f.filename === name), `Missing virtual file: ${name}`);
  }
  assert.ok(VIRTUAL_FILES.some((f) => f.hidden === true), 'Expected hidden virtual files');
  assert.ok(getVirtualFileById('letter-1998').content.includes('Dear Luca'));
  assert.ok(RECYCLE_BIN_ITEMS.length >= 2);
});

test('Frontend source makes zero external CDN or asset network requests', () => {
  const files = [
    path.join(UI_DIR, 'index.html'),
    path.join(UI_DIR, 'src/styles/win98-vaporwave.css'),
    path.join(UI_DIR, 'src/main.js'),
    path.join(UI_DIR, 'src/i18n/locales.js'),
    path.join(UI_DIR, 'src/i18n/index.js'),
    path.join(UI_DIR, 'src/data/oracleLines.js'),
    path.join(UI_DIR, 'src/data/virtualFiles.js'),
    path.join(UI_DIR, 'src/components/desktop.js'),
    path.join(UI_DIR, 'src/assets/artwork.js'),
    path.join(UI_DIR, 'src/components/dreamMode.js'),
    path.join(UI_DIR, 'src/components/physicalMedia.js'),
    path.join(UI_DIR, 'src/components/secrets.js'),
  ];
  for (const file of files) {
    const content = fs.readFileSync(file, 'utf8');
    const stripped = content
      .replaceAll('http://www.w3.org/2000/svg', '')
      .replaceAll('http://www.imaginary-multimedia.co.jp/~studio98/', '');
    assert.equal(
      /https?:\/\//i.test(stripped),
      false,
      `Found unexpected external URL in ${path.relative(UI_DIR, file)}`
    );
  }
});

test('RC11 narrator selector, relaunch conversion eligibility, and blocked reason UI exist', () => {
  const mainJs = fs.readFileSync(path.join(UI_DIR, 'src/main.js'), 'utf8');
  assert.ok(mainJs.includes('id="narrator-select"'), 'Missing narrator selector in main.js');
  assert.ok(mainJs.includes('state.selectedFile || state.bookAnalysis?.jobId'), 'Relaunched jobs must allow conversion without selectedFile');
  assert.ok(mainJs.includes('id="convert-blocked-reason"'), 'Missing explicit blocked conversion reason UI');
});

test('Legacy backend, obsolete RC versions, and unmanaged dev checkouts are flagged update_required', () => {
  const legacyRepo = evaluateBackendCompatibility({
    version: '1.0.0-rc18',
    remoteRepo: '~/Projects/Audiobook-Studio-98-Public',
    capabilities: { narrators: true, narratorPreview: true, protocolVersion: PROTOCOL_VERSION },
  });
  assert.equal(legacyRepo.compatible, false);
  assert.equal(legacyRepo.updateRequired, true);
  assert.match(legacyRepo.reason, /Audiobook-Studio-98-Public/);

  const unmanagedDev = evaluateBackendCompatibility({
    version: '1.0.0-rc18',
    remoteRepo: '/Users/dev/Projects/Audiobook-Studio-98',
    capabilities: { narrators: true, narratorPreview: true, protocolVersion: PROTOCOL_VERSION },
  });
  assert.equal(unmanagedDev.compatible, false);
  assert.equal(unmanagedDev.updateRequired, true);

  const obsoleteRc13 = evaluateBackendCompatibility({
    version: '1.0.0-rc13',
    remoteRepo: '/Users/demo/Library/Application Support/Studio98 Public/backend/1.0.0-rc13-abc',
    capabilities: { narrators: true, narratorPreview: true },
  });
  assert.equal(obsoleteRc13.compatible, false);
  assert.equal(obsoleteRc13.updateRequired, true);

  const obsoleteRc18 = evaluateBackendCompatibility({
    version: '1.0.0-rc18',
    remoteRepo: '/Users/demo/Library/Application Support/Studio98 Public/backends/1.0.0-rc18',
    capabilities: { narrators: true, narratorPreview: true, protocolVersion: 18 },
  });
  assert.equal(obsoleteRc18.compatible, false);
  assert.equal(obsoleteRc18.updateRequired, true);

  const currentBeta = evaluateBackendCompatibility({
    version: RELEASE_VERSION,
    backendPath: `/Users/demo/Library/Application Support/Studio98 Public/backends/${RELEASE_VERSION}`,
    capabilities: { narrators: true, narratorPreview: true, protocolVersion: PROTOCOL_VERSION },
  });
  assert.equal(currentBeta.compatible, true);
  assert.equal(currentBeta.updateRequired, false);
});

test('RC14 removes Preview Mode, mock SEED_LIBRARY, and exposes all 12 canonical host lifecycle states', () => {
  const expectedStates = [
    'not_configured',
    'connecting',
    'installation_required',
    'installing',
    'downloading_models',
    'validating',
    'qualification_required',
    'qualifying',
    'ready',
    'offline',
    'update_required',
    'failed',
  ];
  assert.deepEqual(Object.keys(HOST_STATE_LABELS), expectedStates);

  const mainJs = fs.readFileSync(path.join(UI_DIR, 'src/main.js'), 'utf8');
  const adapterJs = fs.readFileSync(path.join(UI_DIR, 'src/api/backendAdapter.js'), 'utf8');
  for (const forbidden of [
    'SEED_LIBRARY',
    '_startPreviewJob',
    'Use Offline Preview Mode',
    'Local Preview Mode',
    'preview progression',
    "'PREVIEW'",
    'Il Giardino delle Lanterne',
    'messageHandlers?.studio98?.postMessage',
    'window.confirm(',
  ]) {
    assert.equal(mainJs.includes(forbidden), false, `Forbidden string "${forbidden}" found in main.js`);
    assert.equal(adapterJs.includes(forbidden), false, `Forbidden string "${forbidden}" found in backendAdapter.js`);
  }
});

test('Phase 23: historical needs_review/failed jobs never auto-open at startup and use hostId::jobId identity', () => {
  const jobs = [
    {
      jobId: 'b3c2cdd20bd8a330',
      hostId: 'local',
      hostLabel: 'This Mac',
      title: 'Lezioni americane',
      status: 'completed_verified',
      delivery: { verified: true },
    },
    {
      jobId: '2f65435d4cd34ffb',
      hostId: 'local',
      hostLabel: 'This Mac',
      title: 'Lezioni americane',
      status: 'needs_review',
      error: { code: 'manual_review_required', message: 'Chunk needs review' },
    },
    {
      jobId: 'failed999',
      hostId: 'mac-mini',
      hostLabel: 'Mac mini',
      title: 'Lezioni americane',
      status: 'failed',
      error: { code: 'recognizer_failed', verificationResumable: true },
    },
  ];

  // Must NEVER auto-open needs_review, failed, or completed_verified on startup
  assert.equal(selectStartupAutoRestoreJob(jobs), null);

  // Identity keys disambiguate identical titles across jobs and hosts
  assert.equal(jobIdentityKey(jobs[0]), 'local::b3c2cdd20bd8a330');
  assert.equal(jobIdentityKey(jobs[1]), 'local::2f65435d4cd34ffb');
  assert.equal(jobIdentityKey(jobs[2]), 'mac-mini::failed999');

  // Categorization separates completed, attention (needs_review/failed), and archived non-destructively
  const cat1 = categorizeJobs(jobs, []);
  assert.equal(cat1.active.length, 0);
  assert.equal(cat1.completed.length, 1);
  assert.equal(cat1.completed[0].jobId, 'b3c2cdd20bd8a330');
  assert.equal(cat1.attention.length, 2);
  assert.equal(cat1.archived.length, 0);

  const cat2 = categorizeJobs(jobs, ['local::2f65435d4cd34ffb']);
  assert.equal(cat2.attention.length, 1);
  assert.equal(cat2.archived.length, 1);
  assert.equal(cat2.archived[0].jobId, '2f65435d4cd34ffb');

  // Genuinely active job IS selected for startup restore
  const withRunning = [
    ...jobs,
    { jobId: 'active123', hostId: 'mac-mini', title: 'New Book', status: 'synthesizing' },
  ];
  assert.equal(ACTIVE_JOB_STATUSES.has('synthesizing'), true);
  assert.equal(ACTIVE_JOB_STATUSES.has('needs_review'), false);
  assert.equal(selectStartupAutoRestoreJob(withRunning)?.jobId, 'active123');
});
