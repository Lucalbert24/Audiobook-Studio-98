import { THEMES, THEME_LIST, applyTheme, loadSavedTheme } from './data/themes.js';
import {
  BackendClient,
  FRONTEND_BUILD_ID,
  HOST_STATE_LABELS,
  NARRATION_LANGUAGES,
  RELEASE_VERSION,
  categorizeJobs,
  formatDuration,
  formatFileSize,
  getDefaultNarrator,
  getNarrationProfile,
  getNarratorsForLanguage,
  jobIdentityKey,
  selectStartupAutoRestoreJob,
} from './api/backendAdapter.js';
import {
  GENERATED_ASSETS,
  SLOGANS,
  renderAppIconSvg,
  renderBannerSvg,
  renderDiscSpinnerSvg,
  renderIcon,
  renderMonogramSvg,
} from './assets/artwork.js';
import { ORACLE_MESSAGES } from './data/oracleLines.js';
import { createOracleDeck } from './data/oracleDeck.js';
import {
  RECYCLE_BIN_ITEMS,
  VIRTUAL_FILES,
  getVirtualFileById,
} from './data/virtualFiles.js';
import {
  DESKTOP_ICONS,
  DESKTOP_WALLPAPERS,
  applyWallpaper,
  loadSavedWallpaper,
  renderDesktopPixelIcon,
} from './components/desktop.js';
import { DREAM_SCENES, DreamModeRenderer } from './components/dreamMode.js';
import { createRegionPatcher } from './utils/domPatch.js';
import {
  applyAdaptiveWindowLayout,
  computeAdaptiveWindowLayout,
} from './utils/windowLayout.js';
import {
  MEDIA_FORMATS,
  getMediaCanvasDimensions,
  getMediaEditions,
  exportCanvasAsPng,
  renderPhysicalMediaCanvas,
} from './components/physicalMedia.js';
import {
  renderAbandonedMallHtml,
  renderArchivesHtml,
  renderCatalogHtml,
  renderLastWebsiteHtml,
} from './components/secrets.js';
import {
  detectSystemLocale,
  loadLocalInterfacePreference,
  normalizeLocale,
  persistLocalInterfacePreference,
  translate,
  translateHostLabel,
  translateHostState,
  translateNextActionLabel,
  translateStageLabel,
} from './i18n/index.js';

const backend = new BackendClient();
const params = new URLSearchParams(window.location.search);
let analysisRequest = null;
let hostPollTimer = null;
const initialLocalePref = loadLocalInterfacePreference();

function getPipelineStages(locale) {
  return [
    { key: 'analyze', label: translate(locale, 'job.stage1') },
    { key: 'repair', label: translate(locale, 'job.stage2') },
    { key: 'synthesize', label: translate(locale, 'job.stage3') },
    { key: 'verify', label: translate(locale, 'job.stage4') },
    { key: 'deliver', label: translate(locale, 'job.stage5') },
  ];
}

const state = {
  interfaceLocale: initialLocalePref.interfaceLocale,
  languageSelected: initialLocalePref.languageSelected,
  suggestedSystemLocale: detectSystemLocale(),
  onboardingLocaleDraft: initialLocalePref.interfaceLocale,
  themeId: loadSavedTheme(),
  wallpaperId: loadSavedWallpaper(),
  showHiddenFiles: localStorage.getItem('as98_show_hidden') === '1',
  reduceMotion: localStorage.getItem('as98_reduce_motion') === '1',
  autoCloseAfterDelivery: localStorage.getItem('as98_auto_close') !== '0',
  activeTab: 'convert', // convert | voices | library | display
  selectedDesktopIcon: 'studio',
  contextMenu: null, // null | { x, y, type: 'desktop' | 'icon', iconId? }
  voiceLibrary: {
    manifest: null,
    activeKey: 'it_original',
    playing: false,
    currentTime: 0,
    duration: 0,
    passageLang: 'it',
    error: null,
  },

  health: {
    controllerConnected: false,
    connected: false,
    ready: false,
    hostState: 'connecting',
    hostStateLabel: 'Connecting',
    explanation: 'Connecting to local Audiobook Studio 98 controller…',
    nextStep: { action: 'none', label: '' },
    executionMode: 'local',
    host: 'This Mac',
    hostId: 'local',
    hostLabel: 'This Mac',
    version: RELEASE_VERSION,
    controllerVersion: RELEASE_VERSION,
    gpuStatus: 'Connecting…',
    ttsBackend: null,
    unifiedMemory: null,
    harnessRevision: null,
    narratorPreview: false,
    capabilities: {},
  },
  connectionError: null,
  isStartingBroker: false,
  diagnosticsReport: null,
  inlineDiagnosticsOpen: false,
  hostActionError: null,
  confirm4BitReturnModal: null,
  voiceDspConsent: false,
  voiceDspInstalling: false,
  voiceDspError: null,
  voiceDspStatus: null,
  library: [],
  explorerSelectedBookId: null,
  explorerNotice: null,

  // Book input & Chapter Inspector
  bookLoaded: false,
  selectedFile: null,
  bookFormat: '',
  bookTitle: '',
  bookAuthor: '',
  bookCoverPalette: ['#52658f', '#b88cc9'],
  bookAnalysis: null,
  chapterSelection: { exclude: [], titles: {}, profile: 'recommended' },
  chapterPlan: null,
  chapterEditSelected: [],
  chapterUndoStack: [],
  chapterRedoStack: [],
  chapterModal: null,
  metadataOverrides: {},
  analysisStatus: 'idle',
  analysisError: null,
  language: 'it',
  narrator: 'original',
  remoteNarrators: null,

  // Unified Host Management & Provisioning
  hosts: [],
  selectedHostId: 'local',
  localInspection: null,
  hostModalStatus: null,
  hostDiagnosticsOpenId: null,
  showAddRemoteForm: false,
  sshDiscovery: { aliases: [], pairingPublicKey: '' },
  remoteDraft: {
    sshHost: '',
    sshUser: '',
    sshPort: '',
    label: '',
    checking: false,
    prepared: null,
    error: null,
  },
  previewStatus: null,

  // Active job / conversion dialog
  allJobs: [],
  archivedJobKeys: (() => {
    try {
      const raw = JSON.parse(localStorage.getItem('as98_archived_jobs') || '[]');
      return Array.isArray(raw) ? raw.filter((v) => typeof v === 'string') : [];
    } catch {
      return [];
    }
  })(),
  jobOpen: false,
  jobRunning: false,
  jobStageKey: 'analyze',
  jobSubState: null,
  jobRecoveryInfo: null,
  jobProgress: 0,
  jobStageLabel: 'Ready',
  jobChapter: 0,
  jobTotalChapters: 0,
  jobEtaSeconds: 0,
  jobThroughput: 0,
  jobConnection: 'This Mac',
  jobHostId: 'local',
  jobError: null,
  interruptedJobId: null,
  jobDiagnostics: null,
  jobReview: null,
  jobQuality: null,
  jobReviewId: null,
  jobResult: null,
  jobLogs: [],
  logsExpanded: false,
  dreamModeOpen: false,
  dreamScene: DREAM_SCENES[0].id,
  mallWing: 'wing-a',
  mediaEditionsByFormat: {},
  autoCloseCountdown: null,

  // Modals & Virtual Desktop Windows
  // null | 'about' | 'chapters' | 'media' | 'archives' | 'catalog' | 'mall' | 'website' | 'splash' | 'audiobooks' | 'computer' | 'documents' | 'notepad' | 'recycle' | 'dreamscape'
  modal: null,
  notepadFileId: 'readme-1998',
  websiteSubpage: 'home',
  mediaBookId: null,
  mediaFormat: 'jewel-case',
  archiveDocId: 'memo-98-04',
  oracleMessage: null,
  oracleEntryNumber: 0,
  visitorCount: Number(localStorage.getItem('as98_visitors') || 1998),
  guestbook: [
    { name: 'K. Watanabe', date: '1998-09-12', message: 'Welcome to our new digital narration homepage.' },
    { name: 'M. Rossi', date: '1998-10-04', message: 'Italian prosody sounds remarkably calm on my workstation.' },
  ],
};

// Session-scoped deterministic Oracle deck seeded once at application launch (Unix ms)
const ORACLE_SESSION_SEED = Date.now();
const oracleDeck = createOracleDeck(ORACLE_MESSAGES, ORACLE_SESSION_SEED);

let dreamRenderer = null;
let autoCloseTimer = null;
let previewAudio = null;
let voiceLibraryAudio = null;

function t(key, vars = null) {
  return translate(state.interfaceLocale, key, vars);
}

function setInterfaceLocale(nextLocale, { confirmOnboarding = true, persistBackend = true } = {}) {
  const normalized = normalizeLocale(nextLocale, 'en');
  state.interfaceLocale = normalized;
  state.onboardingLocaleDraft = normalized;
  if (confirmOnboarding) {
    state.languageSelected = true;
  }
  persistLocalInterfacePreference(normalized, state.languageSelected);
  if (persistBackend && state.health.controllerConnected) {
    void backend.saveUiPreferences({
      interfaceLocale: normalized,
      languageSelected: state.languageSelected,
    });
  }
  render();
}

function formatMmSs(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  const mins = Math.floor(s / 60);
  const secs = s % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

function ensureVoiceLibraryAudio() {
  if (voiceLibraryAudio || typeof Audio === 'undefined') return voiceLibraryAudio;
  voiceLibraryAudio = new Audio();
  voiceLibraryAudio.preload = 'metadata';
  voiceLibraryAudio.addEventListener('loadedmetadata', () => {
    state.voiceLibrary.duration = Number.isFinite(voiceLibraryAudio.duration) ? voiceLibraryAudio.duration : 0;
    const slider = document.getElementById('voice-lib-seek-slider');
    const readout = document.getElementById('voice-lib-time-readout');
    if (slider && state.voiceLibrary.duration > 0) {
      slider.max = String(Math.ceil(state.voiceLibrary.duration));
    }
    if (readout) {
      readout.textContent = `${formatMmSs(state.voiceLibrary.currentTime)} / ${formatMmSs(state.voiceLibrary.duration)}`;
    }
  });
  voiceLibraryAudio.addEventListener('timeupdate', () => {
    state.voiceLibrary.currentTime = voiceLibraryAudio.currentTime || 0;
    if (Number.isFinite(voiceLibraryAudio.duration) && voiceLibraryAudio.duration > 0) {
      state.voiceLibrary.duration = voiceLibraryAudio.duration;
    }
    const slider = document.getElementById('voice-lib-seek-slider');
    const readout = document.getElementById('voice-lib-time-readout');
    if (slider && document.activeElement !== slider) {
      if (state.voiceLibrary.duration > 0) slider.max = String(Math.ceil(state.voiceLibrary.duration));
      slider.value = String(Math.floor(state.voiceLibrary.currentTime));
    }
    if (readout) {
      readout.textContent = `${formatMmSs(state.voiceLibrary.currentTime)} / ${formatMmSs(state.voiceLibrary.duration)}`;
    }
  });
  voiceLibraryAudio.addEventListener('play', () => {
    state.voiceLibrary.playing = true;
    state.voiceLibrary.error = null;
    render();
  });
  voiceLibraryAudio.addEventListener('pause', () => {
    state.voiceLibrary.playing = false;
    render();
  });
  voiceLibraryAudio.addEventListener('ended', () => {
    state.voiceLibrary.playing = false;
    state.voiceLibrary.currentTime = 0;
    render();
  });
  voiceLibraryAudio.addEventListener('error', () => {
    state.voiceLibrary.playing = false;
    state.voiceLibrary.error = state.interfaceLocale === 'it'
      ? 'Impossibile riprodurre il file audio dimostrativo.'
      : 'Unable to play demonstration audio asset.';
    render();
  });
  return voiceLibraryAudio;
}

function toggleVoiceLibraryDemo(language, narratorId) {
  if (previewAudio) {
    previewAudio.pause();
    previewAudio = null;
  }
  const lang = language === 'en' ? 'en' : 'it';
  const key = `${lang}_${narratorId}`;
  const player = ensureVoiceLibraryAudio();
  if (!player) return;
  const manifestItem = state.voiceLibrary.manifest?.narrators?.find((n) => n.key === key);
  const knownDuration = manifestItem?.media?.durationSeconds || 0;

  if (state.voiceLibrary.activeKey === key && player.src) {
    if (player.paused) {
      player.play().catch(() => {});
    } else {
      player.pause();
    }
    return;
  }

  state.voiceLibrary.activeKey = key;
  state.voiceLibrary.passageLang = lang;
  state.voiceLibrary.currentTime = 0;
  state.voiceLibrary.duration = knownDuration;
  state.voiceLibrary.error = null;
  player.src = backend.getVoiceLibraryAudioUrl(lang, narratorId);
  player.currentTime = 0;
  player.play().catch(() => {
    state.voiceLibrary.playing = false;
    render();
  });
  render();
}

function renderHardwareGuidanceBanner(hostObj = null, { compact = false } = {}) {
  const hw = hostObj?.hardware || state.localInspection?.hardware || state.health.hardware || null;
  const ram = hw?.ramGb ? Math.round(hw.ramGb) : null;
  const tierLine = ram
    ? (ram >= 15
      ? t('hardware.tierRecommended', { ram })
      : t('hardware.tierLowMemory', { ram }))
    : '';
  if (compact) {
    return `
      <div class="hardware-guidance-bar win98-inset">
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:2px;">
          <strong>${escapeHtml(t('hardware.bannerTitle'))}</strong>
          <span class="badge-tag ok">${escapeHtml(t('hardware.recommendedBadge'))}</span>
          <span class="badge-tag">${escapeHtml(t('hardware.lowMemBadge'))}</span>
        </div>
        <div>${escapeHtml(t('voice.hardwareCompactNote'))} ${escapeHtml(t('hardware.variabilityNote'))}</div>
      </div>`;
  }
  return `
    <div class="hardware-guidance-bar win98-inset">
      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:3px;">
        <strong>${escapeHtml(t('hardware.bannerTitle'))}</strong>
        <span class="badge-tag ok">${escapeHtml(t('hardware.recommendedBadge'))}</span>
        <span class="badge-tag">${escapeHtml(t('hardware.lowMemBadge'))}</span>
      </div>
      <div>${escapeHtml(t('hardware.recommendationSummary'))}</div>
      <div style="margin-top:2px;">${escapeHtml(t('hardware.lowMemorySummary'))}</div>
      ${tierLine ? `<div style="margin-top:2px;font-weight:bold;">${escapeHtml(tierLine)}</div>` : ''}
      <div style="margin-top:2px;color:var(--text-muted);">${escapeHtml(t('hardware.variabilityNote'))}</div>
    </div>`;
}

function applyMotionPreference() {
  document.body.classList.toggle('reduce-motion', state.reduceMotion);
  if (dreamRenderer) dreamRenderer.setReduceMotion(state.reduceMotion);
}

function renderProgressSegments(pct) {
  const total = 24;
  const filled = Math.round((Math.max(0, Math.min(100, pct)) / 100) * total);
  let html = '';
  for (let i = 0; i < total; i++) {
    html += `<div class="win98-progress-seg ${i < filled ? 'filled' : ''}"></div>`;
  }
  return html;
}

function renderStageStepper(currentKey, completed) {
  const stages = getPipelineStages(state.interfaceLocale);
  const order = stages.map((s) => s.key);
  const idx = completed ? order.length : Math.max(0, order.indexOf(currentKey));
  return `
    <div class="stage-stepper" aria-label="Pipeline stages">
      ${stages.map((s, i) => {
        const cls = i < idx ? 'done' : i === idx && !completed ? 'active' : '';
        return `<div class="stage-step ${cls}">${escapeHtml(s.label)}</div>`;
      }).join('')}
    </div>
  `;
}

function getEffectiveHostList() {
  const base = Array.isArray(state.hosts) && state.hosts.length > 0
    ? state.hosts
    : [{
        id: 'local',
        type: 'local',
        label: 'This Mac',
        state: state.health.hostId === 'local' ? (state.health.hostState || 'connecting') : 'not_configured',
        stateLabel: state.health.hostId === 'local' ? (state.health.hostStateLabel || 'Connecting') : 'Not configured',
        explanation: state.health.explanation || 'Checking local system status…',
        nextStep: state.health.nextStep || { action: 'none', label: '' },
        readyForConversion: Boolean(state.health.ready && state.health.hostId === 'local'),
        viable: Boolean(state.health.ready && state.health.hostId === 'local'),
        hardware: state.health.hardware || null,
        diagnostics: state.health.diagnostics || {},
      }];
  return base.some((h) => h.id === 'local')
    ? base
    : [{
        id: 'local',
        type: 'local',
        label: 'This Mac',
        state: 'not_configured',
        stateLabel: 'Not configured',
        explanation: 'Select This Mac to inspect local setup requirements.',
        nextStep: { action: 'install_local', label: 'Set Up This Mac' },
        readyForConversion: false,
        viable: false,
      }, ...base];
}

function getSelectedHost() {
  const list = getEffectiveHostList();
  return list.find((h) => h.id === state.selectedHostId) || list[0];
}

function hostBadgeClass(hostState) {
  if (hostState === 'ready') return 'ok';
  if (['offline', 'failed', 'update_required'].includes(hostState)) return 'warn';
  return '';
}

function renderHostStatusText() {
  if (!state.health.controllerConnected) {
    return `
      <span class="mode-pill offline" title="${escapeHtml(t('status.controllerOfflineTip'))}">${escapeHtml(t('status.controllerOffline'))}</span>
      <span>${escapeHtml(state.connectionError || state.health.explanation || t('status.controllerDisconnected'))}</span>
    `;
  }
  const sel = getSelectedHost();
  const st = sel.state || state.health.hostState || 'not_configured';
  const lbl = translateHostState(state.interfaceLocale, st, sel.stateLabel || HOST_STATE_LABELS[st] || st).toUpperCase();
  const pillClass = st === 'ready' ? 'remote' : 'offline';
  return `
    <span class="mode-pill ${pillClass}" title="${escapeHtml(t('status.selectedHostTip'))}">${escapeHtml(translateHostLabel(state.interfaceLocale, sel))}: ${escapeHtml(lbl)}</span>
    <span>${escapeHtml(sel.explanation || state.health.explanation || '')}</span>
  `;
}

const DESKTOP_ICON_KEY_MAP = {
  studio: 'desktop.studio',
  audiobooks: 'desktop.audiobooks',
  computer: 'desktop.computer',
  documents: 'desktop.documents',
  readme: 'desktop.readme',
  'media-lab': 'desktop.mediaLab',
  archives: 'desktop.archives',
  dreamscape: 'desktop.dreamscape',
  browser: 'desktop.browser',
  recycle: 'desktop.recycle',
};

function renderDesktopIconsRail() {
  return `
    <aside class="desktop-icons-rail" aria-label="Virtual Desktop Icons">
      ${DESKTOP_ICONS.map((item) => {
        const isSel = state.selectedDesktopIcon === item.id;
        const localizedLabel = DESKTOP_ICON_KEY_MAP[item.id] ? t(DESKTOP_ICON_KEY_MAP[item.id]) : item.label;
        return `
        <button
          type="button"
          class="desktop-icon-btn ${isSel ? 'selected' : ''}"
          data-icon-id="${item.id}"
          data-action="${item.action}"
          title="${escapeHtml(t('desktop.doubleClickTip', { label: localizedLabel }))}"
        >
          ${renderDesktopPixelIcon(item.icon)}
          <span class="desktop-icon-label">${escapeHtml(localizedLabel)}</span>
        </button>`;
      }).join('')}
    </aside>

    <div class="desktop-la-emblem" id="desktop-la-emblem" title="Audiobook Studio 98 — Luca Alberti Edition">
      ${renderMonogramSvg(18)}
      <span>LUCA ALBERTI EDITION</span>
    </div>
  `;
}

function renderContextMenu() {
  if (!state.contextMenu) return '';
  const { x, y, type, iconId } = state.contextMenu;
  const clampedX = Math.min(x, (window.innerWidth || 1200) - 210);
  const clampedY = Math.min(y, (window.innerHeight || 820) - 190);

  if (type === 'icon') {
    const icon = DESKTOP_ICONS.find((i) => i.id === iconId);
    const itemLbl = icon && DESKTOP_ICON_KEY_MAP[icon.id] ? t(DESKTOP_ICON_KEY_MAP[icon.id]) : (icon?.label || 'Item');
    return `
      <div class="win98-context-menu" style="left:${clampedX}px;top:${clampedY}px;" role="menu">
        <button type="button" class="win98-ctx-item" data-ctx="open-icon" data-icon-id="${iconId}"><strong>${escapeHtml(t('ctx.open'))}</strong></button>
        <div class="win98-ctx-sep"></div>
        <button type="button" class="win98-ctx-item" data-ctx="open-computer">${escapeHtml(t('ctx.systemProps'))}</button>
        <button type="button" class="win98-ctx-item" data-ctx="open-about">${escapeHtml(t('ctx.aboutItem', { item: itemLbl }))}</button>
      </div>
    `;
  }

  return `
    <div class="win98-context-menu" style="left:${clampedX}px;top:${clampedY}px;" role="menu">
      <button type="button" class="win98-ctx-item" data-ctx="refresh">${escapeHtml(t('ctx.refresh'))}</button>
      <div class="win98-ctx-sep"></div>
      <button type="button" class="win98-ctx-item" data-ctx="toggle-hidden">
        <span>${escapeHtml(t('ctx.showHidden'))}</span>
        <span>${state.showHiddenFiles ? '✓' : ''}</span>
      </button>
      <button type="button" class="win98-ctx-item" data-ctx="open-wallpaper">${escapeHtml(t('ctx.wallpaper'))}</button>
      <div class="win98-ctx-sep"></div>
      <button type="button" class="win98-ctx-item" data-ctx="open-computer">${escapeHtml(t('ctx.myComputer'))}</button>
      <button type="button" class="win98-ctx-item" data-ctx="open-about">${escapeHtml(t('ctx.aboutStudio'))}</button>
    </div>
  `;
}

function convertEligibility() {
  if (!state.health.controllerConnected) {
    return { ok: false, reason: t('elig.controllerOffline'), resolution: t('elig.controllerOfflineRes') };
  }
  const selHost = getSelectedHost();
  const hostReady = selHost.readyForConversion === true && (state.health.hostId !== selHost.id || state.health.ready === true);
  if (!hostReady) {
    const readyAlt = getEffectiveHostList().find((h) => h.id !== selHost.id && h.readyForConversion === true);
    const hostLbl = translateHostLabel(state.interfaceLocale, selHost);
    const stLbl = translateHostState(state.interfaceLocale, selHost.state, selHost.stateLabel || 'not ready');
    const nextLbl = translateNextActionLabel(state.interfaceLocale, selHost.nextStep, RELEASE_VERSION);
    return {
      ok: false,
      reason: t('elig.hostNotReady', { host: hostLbl, state: stLbl }),
      resolution: readyAlt
        ? t('elig.hostSwitchAlt', { host: hostLbl, alt: translateHostLabel(state.interfaceLocale, readyAlt) })
        : (nextLbl ? t('elig.hostClickNext', { action: nextLbl }) : t('elig.hostPrepareFirst')),
    };
  }
  if (!state.bookLoaded) {
    return { ok: false, reason: t('elig.noBook'), resolution: t('elig.noBookRes') };
  }
  if (state.jobRunning) {
    return { ok: false, reason: t('elig.jobRunning'), resolution: t('elig.jobRunningRes') };
  }
  if (!(state.selectedFile || state.bookAnalysis?.jobId)) {
    return { ok: false, reason: t('elig.notStaged'), resolution: t('elig.notStagedRes') };
  }
  if (state.analysisStatus === 'analyzing') {
    return { ok: false, reason: t('elig.analyzing'), resolution: t('elig.analyzingRes') };
  }
  if (state.analysisStatus === 'error') {
    return { ok: false, reason: state.analysisError || t('elig.analysisError'), resolution: t('elig.analysisErrorRes') };
  }
  if (state.analysisStatus !== 'ready' || !state.bookAnalysis?.analysis) {
    return { ok: false, reason: t('elig.notAnalyzed'), resolution: t('elig.notAnalyzedRes') };
  }
  if (state.bookAnalysis.analysis.completeness_verified !== true) {
    return { ok: false, reason: t('elig.incomplete'), resolution: t('elig.incompleteRes') };
  }
  if (state.bookAnalysis.analysis.manual_review_required) {
    return { ok: false, reason: t('elig.reviewRequired'), resolution: t('elig.reviewRequiredRes') };
  }
  if (includedEditorialChapters().length === 0) {
    return { ok: false, reason: t('elig.noChapters'), resolution: t('elig.noChaptersRes') };
  }
  const narrators = getNarratorsForLanguage(state.language, state.remoteNarrators);
  const activeNarrator = narrators.find((n) => n.id === state.narrator) || narrators[0];
  if (activeNarrator && activeNarrator.available === false) {
    return { ok: false, reason: t('elig.missingDsp', { narrator: activeNarrator.name }), resolution: t('elig.missingDspRes') };
  }
  return { ok: true, reason: '', resolution: '' };
}

function canConvert() {
  return convertEligibility().ok;
}

function analysisMessage() {
  if (state.analysisStatus === 'analyzing') return t('chapters.analyzingBackend');
  if (state.analysisStatus === 'error') return state.analysisError;
  if (state.analysisStatus === 'ready' && state.bookAnalysis.analysis.manual_review_required) {
    return t('chapters.reviewBeforeConvert');
  }
  return '';
}

function readableCode(code) {
  return String(code || '').replaceAll('_', ' ')
    .replace(/\b(pdf|epub|ncx|ocr)\b/g, (value) => value.toUpperCase())
    .replace(/^./, (letter) => letter.toUpperCase());
}

function _ciT(key, fallback, vars = null) {
  if (typeof t === 'function' && state?.interfaceLocale) {
    return t(key, vars);
  }
  let out = fallback;
  if (vars && typeof out === 'string') {
    for (const [k, v] of Object.entries(vars)) out = out.replaceAll(`{${k}}`, String(v ?? ''));
  }
  return out;
}

function sourceLocation(row) {
  if (row.page != null) return `Page ${row.page}`;
  if (Array.isArray(row.pages)) return `Pages ${row.pages.join(', ')}`;
  return row.source || row.target || '';
}

function semanticLabel(cls) {
  const labels = {
    main_work: _ciT('sem.main_work', 'Main work'),
    introduction: _ciT('sem.introduction', 'Introduction'),
    prologue_epilogue: _ciT('sem.prologue_epilogue', 'Prologue / Epilogue'),
    subsection: _ciT('sem.subsection', 'Subsection'),
    short_intentional: _ciT('sem.short_intentional', 'Short / Poetry'),
    notes_appendix: _ciT('sem.notes_appendix', 'Notes / Appendix'),
    bibliography: _ciT('sem.bibliography', 'Bibliography'),
    biography_editorial: _ciT('sem.biography_editorial', 'Editorial / Bio'),
    index_navigation: _ciT('sem.index_navigation', 'Index / Nav'),
    frontmatter_copyright: _ciT('sem.frontmatter_copyright', 'Frontmatter'),
    typographic_separator: _ciT('sem.typographic_separator', 'Separator'),
  };
  return labels[cls] || _ciT('sem.default', 'Narrative');
}

function buildInitialChapterPlan(analysis, profileName) {
  if (!analysis?.chapters) return null;
  const target = profileName || 'recommended';
  const preset = analysis.selection_profiles?.[target]?.exclude;
  const excludedSet = new Set(Array.isArray(preset) ? preset : []);
  const firstSpans = new Map();
  for (const span of analysis.source_spans || []) {
    if (span.section_id && !firstSpans.has(span.section_id)) firstSpans.set(span.section_id, span);
  }
  return analysis.chapters.map((ch, idx) => {
    const startSpan = ch.source_spans?.[0] || firstSpans.get(ch.section_id);
    const included = Array.isArray(preset)
      ? !excludedSet.has(idx + 1)
      : ch.recommended_profiles?.[target] !== false;
    return {
      id: `ed-${idx + 1}`,
      title: ch.title,
      included,
      expanded: false,
      sources: [{
        section: idx + 1,
        start: 0,
        end: ch.characters ?? null,
        title: ch.title,
        words: ch.word_count ?? ch.words ?? 0,
        characters: ch.characters ?? 0,
        semantic_class: ch.semantic_class || 'main_work',
        decision_reason: ch.decision_reason || readableCode(ch.boundary_reason || 'section'),
        depth: ch.depth || 1,
        boundary_reason: ch.boundary_reason,
        boundary_confidence: ch.boundary_confidence ?? ch.confidence,
        semantic_confidence: ch.semantic_confidence,
        signals: ch.signals,
        merged_from: ch.merged_from || [],
        location: startSpan ? `${sourceLocation(startSpan)} · offset ${startSpan.start}` : '',
      }],
    };
  });
}

function includedEditorialChapters() {
  if (state.chapterPlan) return state.chapterPlan.filter((item) => item.included);
  const chapters = state.bookAnalysis?.analysis?.chapters || [];
  return chapters.filter((_, idx) => !state.chapterSelection.exclude.includes(idx + 1));
}

function syncChapterSelectionFromPlan() {
  if (!state.chapterPlan) return;
  const hasStructureEdits = state.chapterPlan.some((item) => item.sources.length > 1 ||
    (item.sources[0] && (item.sources[0].start !== 0 || item.sources[0].end !== item.sources[0].characters)));
  if (hasStructureEdits) {
    state.chapterSelection.structure = state.chapterPlan
      .filter((item) => item.included)
      .map((item) => ({
        title: item.title,
        sources: item.sources.map((s) => ({ section: s.section, start: s.start, end: s.end })),
      }));
    state.chapterSelection.exclude = [];
    state.chapterSelection.titles = {};
  } else {
    delete state.chapterSelection.structure;
    state.chapterSelection.exclude = state.chapterPlan
      .filter((item) => !item.included)
      .map((item) => item.sources[0].section);
    const titles = {};
    for (const item of state.chapterPlan) {
      const orig = item.sources[0];
      if (item.included && item.title !== orig.title) titles[orig.section] = item.title;
    }
    state.chapterSelection.titles = titles;
  }
}

function pushChapterUndo() {
  if (!state.chapterPlan) return;
  state.chapterUndoStack.push(JSON.stringify({
    plan: state.chapterPlan,
    profile: state.chapterSelection.profile,
  }));
  if (state.chapterUndoStack.length > 40) state.chapterUndoStack.shift();
  state.chapterRedoStack = [];
}

function hasManualChapterEdits() {
  if (!state.chapterPlan || !state.bookAnalysis?.analysis) return false;
  const baseline = buildInitialChapterPlan(state.bookAnalysis.analysis, 'recommended');
  return JSON.stringify(state.chapterPlan.map((c) => ({ t: c.title, i: c.included, s: c.sources.map((x) => [x.section, x.start, x.end]) })))
    !== JSON.stringify(baseline.map((c) => ({ t: c.title, i: c.included, s: c.sources.map((x) => [x.section, x.start, x.end]) })));
}

function applySelectionProfile(profileName) {
  const analysis = state.bookAnalysis?.analysis;
  const target = profileName || 'recommended';
  if (state.chapterPlan) pushChapterUndo();
  state.chapterSelection.profile = target;
  if (!analysis) {
    state.chapterSelection.exclude = [];
    return;
  }
  state.chapterPlan = buildInitialChapterPlan(analysis, target);
  state.chapterEditSelected = [];
  syncChapterSelectionFromPlan();
}

function consecutiveEditSelection() {
  if (!state.chapterPlan || state.chapterEditSelected.length < 2) return false;
  const indices = state.chapterEditSelected
    .map((id) => state.chapterPlan.findIndex((c) => c.id === id))
    .filter((i) => i >= 0)
    .sort((a, b) => a - b);
  if (indices.length !== state.chapterEditSelected.length) return false;
  return indices.every((val, k) => k === 0 || val === indices[k - 1] + 1);
}

function chapterEditorModalHtml() {
  const m = state.chapterModal;
  if (!m) return '';
  if (m.kind === 'merge') {
    return `<div class="win98-inset" style="padding:10px;margin-bottom:8px;background:var(--win-face);">
      <div style="font-weight:bold;margin-bottom:6px;">${escapeHtml(_ciT('chapters.mergeHeading', 'Merge {count} consecutive chapters', { count: m.ids.length }))}</div>
      <label style="display:block;font-size:11px;margin-bottom:4px;">${escapeHtml(_ciT('chapters.mergeTitleLabel', 'Custom merged chapter title:'))}</label>
      <input id="merge-title-input" class="win98-input" maxlength="180" value="${escapeHtml(m.title)}" style="margin-bottom:8px;">
      <div style="display:flex;gap:6px;justify-content:flex-end;">
        <button type="button" id="modal-cancel-btn" class="win98-btn sm">${escapeHtml(_ciT('chapters.cancel', 'Cancel'))}</button>
        <button type="button" id="modal-confirm-merge-btn" class="win98-btn sm primary">${escapeHtml(_ciT('chapters.confirmMerge', 'Confirm Merge'))}</button>
      </div>
    </div>`;
  }
  if (m.kind === 'preview') {
    return `<div class="win98-inset" style="padding:10px;margin-bottom:8px;background:var(--win-face);">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
        <strong>${escapeHtml(_ciT('chapters.previewHeading', 'Preview: {title}', { title: m.title }))}</strong>
        <span style="font-size:11px;">${m.words.toLocaleString()} ${escapeHtml(_ciT('chapters.wordsLabel', 'words'))} · ${m.characters.toLocaleString()} chars</span>
      </div>
      <div class="win98-inset" style="max-height:190px;overflow-y:auto;padding:8px;white-space:pre-wrap;font-size:11.5px;background:#fff;color:#111;">${escapeHtml(m.text)}</div>
      <div style="display:flex;justify-content:flex-end;margin-top:6px;">
        <button type="button" id="modal-cancel-btn" class="win98-btn sm">${escapeHtml(_ciT('chapters.close', 'Close'))}</button>
      </div>
    </div>`;
  }
  if (m.kind === 'split') {
    return `<div class="win98-inset" style="padding:10px;margin-bottom:8px;background:var(--win-face);">
      <div style="font-weight:bold;margin-bottom:4px;">${escapeHtml(_ciT('chapters.splitHeading', 'Split chapter: {title}', { title: m.title }))}</div>
      <div style="font-size:11px;margin-bottom:6px;">${escapeHtml(_ciT('chapters.splitChoose', 'Choose a valid text boundary where the second chapter will begin:'))}</div>
      ${m.boundaries.length ? `
        <select id="split-boundary-select" class="win98-input" style="margin-bottom:8px;">
          ${m.boundaries.map((b) => `<option value="${b.offset}" ${b.offset === m.selectedOffset ? 'selected' : ''}>[${b.kind} @ ${b.offset}] ${escapeHtml(b.preview)}</option>`).join('')}
        </select>` : `<div style="font-size:11px;margin-bottom:8px;">${escapeHtml(_ciT('chapters.splitNone', 'No valid paragraph or sentence split boundary found in this section.'))}</div>`}
      <div style="display:flex;gap:6px;justify-content:flex-end;">
        <button type="button" id="modal-cancel-btn" class="win98-btn sm">${escapeHtml(_ciT('chapters.cancel', 'Cancel'))}</button>
        ${m.boundaries.length ? `<button type="button" id="modal-confirm-split-btn" class="win98-btn sm primary">${escapeHtml(_ciT('chapters.confirmSplit', 'Split Chapter'))}</button>` : ''}
      </div>
    </div>`;
  }
  if (m.kind === 'confirm_restore') {
    return `<div class="win98-inset" style="padding:10px;margin-bottom:8px;background:var(--win-face);">
      <div style="font-weight:bold;margin-bottom:4px;">${escapeHtml(_ciT('chapters.restoreHeading', 'Restore automatic structure?'))}</div>
      <div style="font-size:11px;margin-bottom:8px;">${escapeHtml(_ciT('chapters.restoreBody', 'Manual merges, splits, titles, and exclusions will be discarded and replaced by the Recommended edition.'))}</div>
      <div style="display:flex;gap:6px;justify-content:flex-end;">
        <button type="button" id="modal-cancel-btn" class="win98-btn sm">${escapeHtml(_ciT('chapters.cancel', 'Cancel'))}</button>
        <button type="button" id="modal-confirm-restore-btn" class="win98-btn sm primary">${escapeHtml(_ciT('chapters.confirmRestore', 'Restore Recommended'))}</button>
      </div>
    </div>`;
  }
  return '';
}

function chapterInspector() {
  if (!state.bookAnalysis) {
    return `<div role="status">${escapeHtml(analysisMessage() || _ciT('chapters.chooseToAnalyze', 'Choose a book to analyze.'))}</div>`;
  }
  if (!state.bookLoaded) return `<div>${escapeHtml(_ciT('chapters.chooseToInspect', 'Choose a book to inspect.'))}</div>`;

  const receipt = state.bookAnalysis?.analysis;
  if (receipt && !state.chapterPlan) {
    state.chapterPlan = buildInitialChapterPlan(receipt, state.chapterSelection.profile || 'recommended');
    syncChapterSelectionFromPlan();
  }
  const plan = state.chapterPlan;
  const chapters = plan || receipt?.chapters || [];
  const selected = plan ? plan.filter((c) => c.included) : chapters;
  const totalWords = selected.reduce((sum, ch) => sum + (plan ? ch.sources.reduce((s, x) => s + x.words, 0) : (ch.word_count ?? ch.words)), 0);
  const excluded = (receipt?.source_spans || []).filter((span) => span.status === 'excluded');
  const anomalies = receipt?.anomalies || [];
  const label = _ciT('chapters.includedSummary', '{selected} of {total} chapters included', { selected: selected.length, total: chapters.length });
  const activeProfile = state.chapterSelection.profile || 'recommended';
  const editSel = state.chapterEditSelected;
  const canMerge = Boolean(plan && consecutiveEditSelection());
  const singleEditItem = plan && editSel.length === 1 ? plan.find((c) => c.id === editSel[0]) : null;
  const canUnmerge = Boolean(singleEditItem && singleEditItem.sources.length > 1);
  const canSplit = Boolean(singleEditItem && singleEditItem.sources.length === 1);
  const canPreview = Boolean(singleEditItem);

  return `
    <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;font-size:11.5px;margin-bottom:6px;">
      <div>
        ${receipt ? '' : '<strong>Sample analysis</strong> · '}
        <strong>${escapeHtml(label)}</strong> · <strong>${totalWords.toLocaleString()}</strong> ${escapeHtml(_ciT('chapters.wordsLabel', 'words'))} ·
        ${escapeHtml(_ciT('chapters.estNarration', 'Est. narration'))} <strong>${formatDuration(Math.round(totalWords * 60 / 145))}</strong> ${escapeHtml(_ciT('chapters.atWpm', 'at 145 wpm'))}
      </div>
      ${receipt ? `
        <div style="display:flex;gap:6px;align-items:center;">
          <label for="chapter-profile-select">${escapeHtml(_ciT('chapters.profileLabel', 'Profile:'))}</label>
          <select id="chapter-profile-select" class="win98-input" style="width:auto;padding:2px 4px;">
            <option value="recommended" ${activeProfile === 'recommended' ? 'selected' : ''}>${escapeHtml(_ciT('chapters.profRecommended', 'Recommended edition'))}</option>
            <option value="main_work_only" ${activeProfile === 'main_work_only' ? 'selected' : ''}>${escapeHtml(_ciT('chapters.profMainOnly', 'Main work only'))}</option>
            <option value="complete" ${activeProfile === 'complete' ? 'selected' : ''}>${escapeHtml(_ciT('chapters.profComplete', 'Complete edition'))}</option>
          </select>
          <button type="button" id="restore-recommended-chapters-btn" class="win98-btn sm">${escapeHtml(_ciT('chapters.restoreAutoBtn', 'Restore Automatic'))}</button>
        </div>` : ''}
    </div>
    ${receipt ? `
      <div class="win98-inset" style="display:flex;flex-wrap:wrap;gap:5px;align-items:center;padding:4px 6px;margin-bottom:6px;font-size:11px;">
        <span style="margin-right:4px;">${escapeHtml(_ciT('chapters.editSelected', 'Edit ({count} selected):', { count: editSel.length }))}</span>
        <button type="button" id="editor-merge-btn" class="win98-btn sm" ${canMerge ? '' : 'disabled'}>${escapeHtml(_ciT('chapters.mergeBtn', 'Merge'))}</button>
        <button type="button" id="editor-split-btn" class="win98-btn sm" ${canSplit ? '' : 'disabled'}>${escapeHtml(_ciT('chapters.splitBtn', 'Split'))}</button>
        <button type="button" id="editor-unmerge-btn" class="win98-btn sm" ${canUnmerge ? '' : 'disabled'}>${escapeHtml(_ciT('chapters.unmergeBtn', 'Unmerge'))}</button>
        <button type="button" id="editor-preview-btn" class="win98-btn sm" ${canPreview ? '' : 'disabled'}>${escapeHtml(_ciT('chapters.previewBtn', 'Preview Text'))}</button>
        <span style="margin-left:auto;display:flex;gap:5px;">
          <button type="button" id="editor-undo-btn" class="win98-btn sm" ${state.chapterUndoStack.length ? '' : 'disabled'}>${escapeHtml(_ciT('chapters.undoBtn', 'Undo'))}</button>
          <button type="button" id="editor-redo-btn" class="win98-btn sm" ${state.chapterRedoStack.length ? '' : 'disabled'}>${escapeHtml(_ciT('chapters.redoBtn', 'Redo'))}</button>
        </span>
      </div>` : ''}
    ${chapterEditorModalHtml()}
    ${analysisMessage() ? `<div role="status">${escapeHtml(analysisMessage())}</div>` : ''}
    <div class="win98-inset" style="max-height:300px;overflow-y:auto;">
      <table class="chapter-table">
        <thead><tr>${receipt ? `<th>${escapeHtml(_ciT('chapters.colEdit', 'Edit'))}</th>` : ''}<th>${escapeHtml(_ciT('chapters.colInclude', 'Include'))}</th><th>${escapeHtml(_ciT('chapters.colTitle', 'Chapter title'))}</th><th>${escapeHtml(_ciT('chapters.colClass', 'Classification'))}</th><th>${escapeHtml(_ciT('chapters.colWords', 'Words'))}</th><th>${escapeHtml(_ciT('chapters.colDetails', 'Decision & Details'))}</th></tr></thead>
        <tbody>
          ${chapters.map((chapter, index) => {
            if (!plan) {
              return `<tr><td>${index + 1}</td><td><strong>${escapeHtml(chapter.title)}</strong></td><td><span class="win98-badge" style="font-size:10px;">Sample</span></td><td>${(chapter.words || 0).toLocaleString()}</td><td>Sample section</td></tr>`;
            }
            const primary = chapter.sources[0];
            const isMerged = chapter.sources.length > 1;
            const totalChWords = chapter.sources.reduce((s, x) => s + x.words, 0);
            const indent = Math.max(0, (primary.depth || 1) - 1) * 12;
            const clsLabel = isMerged ? _ciT('chapters.mergedChapter', 'Merged chapter') : semanticLabel(primary.semantic_class);
            const bConf = Number.isFinite(primary.boundary_confidence) ? `${Math.round(primary.boundary_confidence * 100)}%` : '';
            const sConf = Number.isFinite(primary.semantic_confidence) ? `${Math.round(primary.semantic_confidence * 100)}%` : '';
            const isEditChecked = editSel.includes(chapter.id);
            return `<tr>
              <td><input type="checkbox" aria-label="Select chapter ${index + 1} for editing" data-chapter-edit="${escapeHtml(chapter.id)}" ${isEditChecked ? 'checked' : ''}></td>
              <td><input type="checkbox" aria-label="Include chapter ${index + 1}" data-chapter-include="${escapeHtml(chapter.id)}" ${chapter.included ? 'checked' : ''}></td>
              <td>
                <div style="padding-left:${indent}px;display:flex;align-items:center;gap:4px;">
                  ${isMerged ? `<button type="button" class="win98-btn sm" style="padding:0 4px;" data-chapter-expand="${escapeHtml(chapter.id)}" aria-label="Toggle merged sections">${chapter.expanded ? '▾' : '▸'}</button>` : ''}
                  <input class="win98-input" aria-label="Title for chapter ${index + 1}" data-chapter-title="${escapeHtml(chapter.id)}" maxlength="180" value="${escapeHtml(chapter.title)}">
                </div>
                ${isMerged && chapter.expanded ? `<ul style="margin:4px 0 0 18px;padding:0;font-size:10.5px;list-style:disc;">${chapter.sources.map((s) => `<li>${escapeHtml(s.title)} (${s.words.toLocaleString()} ${escapeHtml(_ciT('chapters.wordsLabel', 'words'))})</li>`).join('')}</ul>` : ''}
              </td>
              <td><span class="win98-badge" style="font-size:10px;white-space:nowrap;">${escapeHtml(clsLabel)}</span></td>
              <td>${totalChWords.toLocaleString()}</td>
              <td>
                <div>${escapeHtml(isMerged ? _ciT('chapters.mergedSectionsCount', 'Merged {count} sections', { count: chapter.sources.length }) : primary.decision_reason)}</div>
                <details style="font-size:10px;margin-top:2px;"><summary>${escapeHtml(_ciT('chapters.techDetails', 'Technical details'))}</summary>
                  <div>Boundary: ${escapeHtml(readableCode(primary.boundary_reason || 'section'))}${bConf ? ` (${bConf})` : ''}${sConf ? ` · Semantic conf: ${sConf}` : ''}</div>
                  ${primary.location ? `<div>${escapeHtml(primary.location)}</div>` : ''}
                  ${primary.signals ? `<div>pos=${primary.signals.position} · lenRatio=${primary.signals.length_ratio} · lex=${primary.signals.lexical_density} · links=${primary.signals.link_ratio}</div>` : ''}
                </details>
              </td>
            </tr>`;
          }).join('')}
        </tbody>
      </table>
    </div>
    ${receipt ? `
      <details style="margin-top:8px;">
        <summary>${escapeHtml(_ciT('chapters.excludedSummary', 'Excluded source spans ({count}, {words} words)', { count: excluded.length, words: receipt.excluded_words.toLocaleString() }))}</summary>
        <div class="win98-inset" style="max-height:155px;overflow-y:auto;">
          ${excluded.length ? `<ul>${excluded.map((span) => `<li>
            ${escapeHtml(sourceLocation(span))} · offsets ${span.start}–${span.end} ·
            ${escapeHtml(readableCode(span.reason))} · ${span.word_count.toLocaleString()} ${escapeHtml(_ciT('chapters.wordsLabel', 'words'))}
            ${Number.isFinite(span.confidence) ? ` · ${Math.round(span.confidence * 100)}%` : ''}
          </li>`).join('')}</ul>` : escapeHtml(_ciT('chapters.noExcluded', 'No extracted text was excluded.'))}
        </div>
      </details>
      <details style="margin-top:8px;">
        <summary>${escapeHtml(_ciT('chapters.anomaliesSummary', 'Structural issues and repairs ({count})', { count: anomalies.length }))}</summary>
        <div class="win98-inset" style="max-height:155px;overflow-y:auto;">
          ${anomalies.length ? `<ul>${anomalies.map((issue) => `<li>${escapeHtml([
            readableCode(issue.code), sourceLocation(issue), issue.offset != null ? `offset ${issue.offset}` : '',
            issue.reason ? readableCode(issue.reason) : '', issue.count != null ? String(issue.count) : '',
            issue.selected && issue.alternate ? `Selected “${issue.selected}” over “${issue.alternate}”` : issue.title,
            issue.detail,
          ].filter(Boolean).join(' · '))}</li>`).join('')}</ul>` : escapeHtml(_ciT('chapters.noAnomalies', 'No structural issues reported.'))}
        </div>
      </details>` : ''}
  `;
}

function renderVoiceLibraryTab() {
  const mf = state.voiceLibrary.manifest;
  const itCatalog = getNarratorsForLanguage('it', state.remoteNarrators);
  const enCatalog = getNarratorsForLanguage('en', state.remoteNarrators);
  const byKey = new Map((mf?.narrators || []).map((n) => [n.key, n]));
  const activeKey = state.voiceLibrary.activeKey || `${state.language}_${state.narrator}`;
  const [activeLang, ...activeNarrParts] = activeKey.split('_');
  const activeNarrId = activeNarrParts.join('_');
  const activeEntry = byKey.get(activeKey);
  const activeCatalog = (activeLang === 'en' ? enCatalog : itCatalog).find((n) => n.id === activeNarrId);
  const activeName = activeEntry?.name || activeCatalog?.name || activeNarrId;
  const activeDur = state.voiceLibrary.duration || activeEntry?.media?.durationSeconds || 120;
  const curTime = Math.min(state.voiceLibrary.currentTime || 0, activeDur);
  const passageLang = state.voiceLibrary.passageLang || (activeLang === 'en' ? 'en' : 'it');
  const passage = mf?.passages?.[passageLang] || null;
  const engInfo = mf?.engine || {
    modelRepository: 'mlx-community/Voxtral-4B-TTS-2603-mlx-6bit',
    modelRevision: '11682c79d1bdda7a500fa146276459e3c6e253ad',
    quantization: '6-bit',
  };

  const renderNarratorCard = (lang, item) => {
    const key = `${lang}_${item.id}`;
    const entry = byKey.get(key);
    const isPlayingThis = state.voiceLibrary.activeKey === key && state.voiceLibrary.playing;
    const isActiveThis = state.voiceLibrary.activeKey === key;
    const isBookSelected = state.language === lang && state.narrator === item.id;
    const durSec = entry?.media?.durationSeconds || 0;
    const dsp = entry?.dspProfile || (lang === 'it' ? (item.id === 'original' ? 'none' : item.id) : (item.id === 'neutral_male' ? 'none' : 'permissive_master'));
    const wWer = entry?.verification?.whisper?.wer;
    const qWer = entry?.verification?.qwen3Asr?.wer;
    const descKey = `narratorDesc.${item.id}`;
    const descText = t(descKey) !== descKey ? t(descKey) : (item.description || '');

    return `
      <div class="win98-inset voice-demo-card ${isActiveThis ? 'playing' : ''}" data-voice-card="${escapeHtml(key)}">
        <div>
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
            <strong style="font-size:12px;">${escapeHtml(item.name)}</strong>
            <div style="display:flex;gap:4px;align-items:center;">
              ${durSec ? `<span class="badge-tag" style="font-family:var(--font-mono);">${formatMmSs(durSec)}</span>` : ''}
              ${isPlayingThis ? `<span class="badge-tag ok">${escapeHtml(t('voiceLib.playing'))}</span>` : ''}
            </div>
          </div>
          <div style="font-size:10.5px;color:var(--text-muted);margin-top:3px;line-height:1.38;">${escapeHtml(descText)}</div>
          <div style="font-size:10px;color:var(--text-muted);margin-top:4px;font-family:var(--font-mono);">
            DSP: ${escapeHtml(dsp)}${wWer != null && qWer != null ? ` · Whisper WER ${(wWer * 100).toFixed(1)}% · Qwen3 WER ${(qWer * 100).toFixed(1)}%` : ''}
          </div>
        </div>
        <div style="display:flex;gap:5px;flex-wrap:wrap;margin-top:2px;">
          <button type="button" class="win98-btn sm primary voice-lib-play-btn" data-voice-lang="${lang}" data-voice-id="${escapeHtml(item.id)}">
            ${isPlayingThis ? `❚❚ ${escapeHtml(t('voiceLib.pause'))}` : `▶ ${escapeHtml(t('voiceLib.play'))}`}
          </button>
          <button type="button" class="win98-btn sm voice-lib-use-btn" data-voice-lang="${lang}" data-voice-id="${escapeHtml(item.id)}" ${isBookSelected ? 'disabled' : ''}>
            ${escapeHtml(isBookSelected ? t('voiceLib.selectedForBook') : t('voiceLib.selectForBook'))}
          </button>
        </div>
      </div>`;
  };

  return `
    <fieldset class="win98-group" style="margin-bottom:9px;">
      <legend>${escapeHtml(t('voiceLib.title'))}</legend>
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
        <div class="voice-lib-intro">${escapeHtml(t('voiceLib.intro'))}</div>
        <span class="badge-tag ok">${escapeHtml(t('voiceLib.instantReadyBadge'))}</span>
      </div>

      <div class="win98-inset voice-library-deck" aria-label="Voice Library Audio Deck">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <div>
            <strong style="font-size:12.5px;">${escapeHtml(activeName)}</strong>
            <span class="badge-tag" style="margin-left:5px;">${activeLang === 'en' ? 'VOXTRAL ENGLISH' : 'VOXTRAL ITALIANO'}</span>
            ${state.voiceLibrary.playing ? `<span class="badge-tag ok" style="margin-left:4px;">${escapeHtml(t('voiceLib.playing'))}</span>` : ''}
          </div>
          <div style="display:flex;align-items:center;gap:8px;">
            <span id="voice-lib-time-readout" style="font-family:var(--font-mono);font-size:11.5px;font-weight:bold;">
              ${formatMmSs(curTime)} / ${formatMmSs(activeDur)}
            </span>
            <button type="button" id="voice-lib-deck-toggle-btn" class="win98-btn sm primary" data-voice-lang="${activeLang === 'en' ? 'en' : 'it'}" data-voice-id="${escapeHtml(activeNarrId)}">
              ${state.voiceLibrary.playing ? `❚❚ ${escapeHtml(t('voiceLib.pause'))}` : `▶ ${escapeHtml(t('voiceLib.play'))}`}
            </button>
          </div>
        </div>
        <div class="voice-seek-row">
          <input
            id="voice-lib-seek-slider"
            class="win98-seek-slider"
            type="range"
            min="0"
            max="${Math.max(1, Math.ceil(activeDur))}"
            step="1"
            value="${Math.floor(curTime)}"
            aria-label="${escapeHtml(t('voiceLib.seekLabel'))}"
          />
        </div>
        ${state.voiceLibrary.error ? `<div class="error-banner" style="margin-top:6px;font-size:11px;">${escapeHtml(state.voiceLibrary.error)}</div>` : ''}
      </div>

      <div style="font-weight:bold;font-size:11.5px;margin:8px 0 4px;">${escapeHtml(t('voiceLib.italianGroup'))}</div>
      <div class="voice-cards-grid">
        ${itCatalog.map((n) => renderNarratorCard('it', n)).join('')}
      </div>

      <div style="font-weight:bold;font-size:11.5px;margin:11px 0 4px;">${escapeHtml(t('voiceLib.englishGroup'))}</div>
      <div class="voice-cards-grid">
        ${enCatalog.map((n) => renderNarratorCard('en', n)).join('')}
      </div>
    </fieldset>

    ${passage ? `
    <fieldset class="win98-group" style="margin-bottom:8px;">
      <legend>${escapeHtml(t('voiceLib.passageHeading', { title: passage.title, lang: passageLang.toUpperCase() }))}</legend>
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:6px;flex-wrap:wrap;font-size:10.5px;color:var(--text-muted);">
        <span>${escapeHtml(passage.subtitle || '')} (${passage.wordCount || ''} ${escapeHtml(t('chapters.wordsLabel'))})</span>
        <div style="display:flex;gap:4px;">
          <button type="button" class="win98-btn sm voice-passage-lang-btn ${passageLang === 'it' ? 'primary' : ''}" data-passage-lang="it">IT — Italiano</button>
          <button type="button" class="win98-btn sm voice-passage-lang-btn ${passageLang === 'en' ? 'primary' : ''}" data-passage-lang="en">EN — English</button>
        </div>
      </div>
      <div class="win98-inset voice-passage-body"><div class="voice-passage-inner">${escapeHtml(passage.text)}</div></div>
    </fieldset>` : ''}

    <div class="win98-inset" style="padding:7px 9px;font-size:10.5px;color:var(--text-muted);line-height:1.45;">
      <strong>${escapeHtml(t('voiceLib.provenanceHeading'))}:</strong>
      ${escapeHtml(t('voiceLib.modelLabel'))} <code>${escapeHtml(engInfo.modelRepository)}</code> · rev <code>${escapeHtml(String(engInfo.modelRevision || '').slice(0, 12))}</code> (${escapeHtml(engInfo.quantization || '6-bit')})
      ${activeEntry?.verification ? ` · ${escapeHtml(t('voiceLib.asrLabel'))} Whisper <code>${escapeHtml(String(activeEntry.verification.whisper?.revision || '').slice(0, 8))}</code> + Qwen3-ASR <code>${escapeHtml(String(activeEntry.verification.qwen3Asr?.revision || '').slice(0, 8))}</code>` : ''}<br/>
      ${escapeHtml(t('voiceLib.licenseNote'))}
    </div>
  `;
}

function renderMainTabContent() {
  if (state.activeTab === 'voices') {
    return renderVoiceLibraryTab();
  }
  if (state.activeTab === 'convert') {
    const activeProfile = getNarrationProfile(state.language);
    const received = state.bookAnalysis?.analysis;
    const includedCount = received?.chapters.length ?? 0;
    const chapterSummary = analysisMessage() || (received
      ? `${t('book.includedSections', { count: includedCount })}${received.numbered_chapter_count && received.numbered_chapter_count !== includedCount
        ? ` · ${t('book.numberedChapters', { count: received.numbered_chapter_count })}` : ''}`
      : t('book.selectHostToAnalyze'));
    const canPreview = Boolean(state.health.controllerConnected);
    const hostList = getEffectiveHostList();
    const selHost = getSelectedHost();
    const hostState = selHost.state || 'not_configured';
    const hostStateLabel = translateHostState(state.interfaceLocale, hostState, selHost.stateLabel || HOST_STATE_LABELS[hostState] || hostState);
    const activeOp = selHost.operation && selHost.operation.active ? selHost.operation : null;
    const opPct = activeOp && typeof activeOp.progress === 'number' ? Math.round(activeOp.progress * 100) : null;
    const readyAlt = hostState !== 'ready'
      ? hostList.find((h) => h.id !== selHost.id && (h.readyForConversion || h.state === 'ready'))
      : null;

    const renderLocalStages = (hostObj) => {
      const st = hostObj?.stages;
      if (!st || hostObj?.type !== 'local') return '';
      const badge = (label, ok, warn = false, text = '') => {
        const cls = ok ? 'ok' : (warn ? 'warn' : '');
        const disp = text || (ok ? t('host.statusInstalled') : (warn ? t('host.statusFailed') : t('host.statusPending')));
        return `<span class="badge-tag ${cls}" title="${escapeHtml(label)}: ${escapeHtml(disp)}">${escapeHtml(label)}: ${escapeHtml(disp)}</span>`;
      };
      const depSt = st.dependencies || {};
      const modSt = st.models || {};
      const qualSt = st.qualification || {};
      const sampSt = st.samples || {};
      const qStatus = qualSt.status || 'pending';
      const qOk = qStatus === 'passed' || qStatus === 'legacy_verified';
      const qWarn = qStatus === 'failed';
      const qTier = (qualSt.quantizationTier || hostObj.selectedQuantization || '6bit').toUpperCase();
      const qLabel = qStatus === 'passed'
        ? `PASSED (${qTier})`
        : (qStatus === 'legacy_verified' ? 'VERIFIED (6BIT)' : `${qStatus.toUpperCase()} (${qTier})`);
      const sOk = sampSt.status === 'available';
      const sWarn = sampSt.status === 'failed';
      const sLabel = sOk ? t('host.statusReady') : (sWarn ? t('host.statusFailedOptional') : t('host.statusOptional'));
      return `
        <div class="host-stage-badges" aria-label="Local setup stages">
          ${badge(t('host.stageDependencies'), Boolean(depSt.ready), false, depSt.ready ? t('host.statusInstalled') : t('host.statusMissing'))}
          ${badge(t('host.stageModels'), Boolean(modSt.ready), false, modSt.ready ? (modSt.lowMemory4BitReady ? '6-BIT + 4-BIT' : '6-BIT') : (modSt.status === 'partial' ? t('host.statusPartial') : t('host.statusMissing')))}
          ${badge(t('host.stageQualification'), qOk, qWarn, qLabel)}
          ${badge(t('host.stageSamples'), sOk, sWarn, sLabel)}
        </div>`;
    };

    const renderFailureTelemetry = (hostObj) => {
      const tel = hostObj?.failureTelemetry;
      if (!tel) return '';
      const gate = tel.gateTelemetry || {};
      const before = tel.memoryBeforeLoad || {};
      const afterLoad = tel.memoryAfterLoad || {};
      const afterInf = tel.memoryAfterInference || {};
      const mlx = tel.mlxMemory || {};
      const swap = tel.swap || {};
      const timings = tel.timings || {};
      const lines = [
        `Stage: ${hostObj.diagnostics?.failedStage || 'hardware qualification'}`,
        `Trigger: ${tel.triggerCondition || gate.triggerCondition || 'unknown'}`,
        `RAM free: before=${before.freePct ?? '?'}% · after load=${afterLoad.freePct ?? '?'}% · after render=${afterInf.freePct ?? gate.currentFreePct ?? '?'}% (limit >= ${gate.minFreePctLimit ?? 30}%)`,
        `MLX MiB: load peak=${mlx.loadPeakMb ?? '?'} · active=${mlx.activeMb ?? '?'} · peak=${mlx.peakMb ?? '?'} · cache=${mlx.cacheMb ?? '?'}`,
        `Swap MiB: baseline=${swap.baselineMib ?? '?'} · current=${swap.currentMib ?? '?'} · growth=${swap.growthMib ?? '?'} (limit <= ${gate.maxSwapGrowthMib ?? 512})`,
        `Timings: load=${timings.loadS ?? '?'}s · decode=${timings.decodeS ?? '?'}s · elapsed=${timings.elapsedS ?? '?'}s`,
      ];
      return `
        <details class="host-telemetry-details" aria-label="Qualification failure telemetry">
          <summary>${escapeHtml(t('host.qualFailureSummary', { trigger: tel.triggerCondition || gate.triggerCondition || 'memory guard triggered' }))}</summary>
          <pre class="host-telemetry-pre">${escapeHtml(lines.join('\n'))}</pre>
        </details>`;
    };

    const selQuant = selHost.selectedQuantization || selHost.quantizationTier || state.health.selectedQuantization || '6bit';
    const selExec = selHost.executionProfile || state.health.executionProfile || 'standard';
    const selRev = selHost.modelRevision || state.health.modelRevision || (selQuant === '4bit' ? 'f98fc91b' : '11682c79');
    const feBuild = window.__STUDIO98_APP_BUILD__?.buildId || FRONTEND_BUILD_ID;
    const ctrlBuild = state.health.controllerBuildId || window.__STUDIO98_CONTROLLER_BUILD__?.buildId || state.health.buildId || 'local';
    const beBuild = state.health.backendBuildId || state.health.buildId || ctrlBuild;
    const opBytesLabel = activeOp && activeOp.totalBytes > 0
      ? `${formatFileSize(activeOp.completedBytes || 0)} / ${formatFileSize(activeOp.totalBytes)}`
      : '';
    const opQuantLabel = activeOp?.quantization ? `${activeOp.quantization.toUpperCase()} (${(activeOp.modelRevision || '').slice(0, 8)})` : '';
    const nextActionLbl = translateNextActionLabel(state.interfaceLocale, selHost.nextStep, RELEASE_VERSION);

    return `
      ${
        state.isStartingBroker && !state.connectionError
          ? `
        <div class="win98-inset" style="padding:9px 11px;margin-bottom:9px;background:var(--bg-surface);border-left:4px solid var(--accent);">
          <div style="font-weight:bold;margin-bottom:2px;">${escapeHtml(t('host.startingTitle'))}</div>
          <div style="font-size:11px;color:var(--text-muted);">
            ${escapeHtml(t('host.startingDesc', { version: RELEASE_VERSION }))}
          </div>
        </div>`
          : ''
      }
      ${
        state.connectionError
          ? `
        <div class="error-banner" style="font-weight:normal;">
          <div style="font-weight:bold;margin-bottom:4px;">${escapeHtml(t('host.unavailableTitle'))}</div>
          <div style="font-size:11.5px;margin-bottom:7px;">${escapeHtml(state.connectionError)}</div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button type="button" id="banner-retry-conn-btn" class="win98-btn sm primary">${escapeHtml(t('host.retryConnection'))}</button>
            <button type="button" id="banner-diagnostics-btn" class="win98-btn sm">${escapeHtml(t('host.techDiagnostics'))}</button>
          </div>
          ${
            state.diagnosticsReport
              ? `<pre style="margin:7px 0 0;padding:6px;background:#ffffff;color:#1b1a26;border:1px solid #999;font-size:10.5px;white-space:pre-wrap;">${escapeHtml(state.diagnosticsReport)}</pre>`
              : ''
          }
        </div>`
          : ''
      }

      <fieldset class="win98-group">
        <legend>${escapeHtml(t('host.sectionLegend'))}</legend>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <label for="host-select" style="font-size:11px;font-weight:bold;">${escapeHtml(t('host.runOn'))}</label>
          <select id="host-select" class="win98-input" style="min-width:230px;padding:3px 5px;" ${!state.health.controllerConnected ? 'disabled' : ''}>
            ${hostList.map((h) => {
              const stLbl = translateHostState(state.interfaceLocale, h.state, h.stateLabel || HOST_STATE_LABELS[h.state] || (h.viable ? 'Ready' : 'Not configured'));
              return `<option value="${escapeHtml(h.id)}" ${h.id === selHost.id ? 'selected' : ''}>${escapeHtml(translateHostLabel(state.interfaceLocale, h))} [${escapeHtml(stLbl)}]</option>`;
            }).join('')}
            <option value="__add_remote__">${escapeHtml(t('host.addRemoteOption'))}</option>
          </select>
          <button type="button" id="open-hosts-modal-btn" class="win98-btn sm" ${!state.health.controllerConnected ? 'disabled' : ''}>${escapeHtml(t('host.manageHostsBtn'))}</button>
          <button type="button" id="add-remote-quick-btn" class="win98-btn sm" ${!state.health.controllerConnected ? 'disabled' : ''}>${escapeHtml(t('host.addRemoteBtn'))}</button>
        </div>

        <div class="win98-inset host-panel-card">
          <div class="host-panel-header">
            <div class="host-panel-title-group">
              <strong>${escapeHtml(translateHostLabel(state.interfaceLocale, selHost))}</strong>
              <span class="badge-tag ${hostBadgeClass(hostState)}">${escapeHtml(hostStateLabel.toUpperCase())}</span>
              ${selHost.type === 'local' ? `<span class="badge-tag">${escapeHtml(selQuant === '4bit' ? t('host.model4BitBadge') : t('host.model6BitBadge'))}</span>` : ''}
              ${selHost.version ? `<span style="font-size:10.5px;color:var(--text-muted);">v${escapeHtml(selHost.version)}</span>` : ''}
            </div>
            <div class="host-panel-actions">
              ${
                activeOp
                  ? `<button type="button" id="inline-cancel-provision-btn" data-host-id="${escapeHtml(selHost.id)}" class="win98-btn sm">${escapeHtml(t('host.pauseSetup'))}</button>`
                  : (hostState !== 'ready' && selHost.nextStep?.action && selHost.nextStep.action !== 'none'
                    ? `<button type="button" id="inline-host-action-btn" data-host-id="${escapeHtml(selHost.id)}" data-host-action="${escapeHtml(selHost.nextStep.action)}" class="win98-btn sm primary">${escapeHtml(nextActionLbl || t('host.setUpHost'))}</button>`
                    : '')
              }
              ${
                !activeOp && selHost.id === 'local' && selHost.subState === 'qualification_failed' && selQuant !== '4bit'
                  ? `<button type="button" id="inline-enable-4bit-btn" class="win98-btn sm">${escapeHtml(t('host.enable4BitBtn'))}</button>`
                  : ''
              }
              ${
                !activeOp && selHost.id === 'local' && hostState === 'ready' && selHost.stages?.samples?.status === 'failed'
                  ? `<button type="button" id="inline-retry-samples-btn" class="win98-btn sm">${escapeHtml(t('host.retryVoiceSamples'))}</button>`
                  : ''
              }
              ${
                !activeOp && selHost.canRetry && !['install_local', 'provision_remote', 'update_remote', 'qualify_local'].includes(selHost.nextStep?.action || '')
                  ? `<button type="button" id="inline-retry-host-btn" data-host-id="${escapeHtml(selHost.id)}" class="win98-btn sm">${escapeHtml(t('host.retry'))}</button>`
                  : ''
              }
              ${
                readyAlt
                  ? `<button type="button" id="switch-remote-host-btn" data-host-id="${escapeHtml(readyAlt.id)}" class="win98-btn sm">${escapeHtml(t('host.switchToHost', { host: translateHostLabel(state.interfaceLocale, readyAlt) }))}</button>`
                  : ''
              }
              <button type="button" id="toggle-inline-diag-btn" class="win98-btn sm">${escapeHtml(state.inlineDiagnosticsOpen ? t('host.hideDiagnostics') : t('host.diagnostics'))}</button>
            </div>
          </div>

          <div class="host-panel-explanation">${escapeHtml(selHost.explanation || selHost.reason || '')}</div>

          ${
            selHost.type === 'local'
              ? `
            <div class="host-panel-meta">
              <span><strong>${escapeHtml(t('host.executionProfile'))}</strong> ${escapeHtml(selQuant === '4bit' ? t('host.execLowMem4Bit') : (selExec === 'low-memory' ? t('host.execLowMem') : t('host.execStandard')))}</span>
              <span><strong>${escapeHtml(t('host.selectedQuantization'))}</strong> ${escapeHtml(selQuant === '4bit' ? t('host.quant4Bit') : t('host.quant6Bit'))} · rev <code>${escapeHtml(String(selRev).slice(0, 8))}</code></span>
            </div>`
              : ''
          }

          ${renderLocalStages(selHost)}
          ${renderHardwareGuidanceBanner(selHost)}

          ${
            activeOp
              ? `
            <div class="host-progress-panel" role="status" aria-live="polite">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;font-size:11px;font-weight:bold;margin-bottom:5px;">
                <span>${escapeHtml(activeOp.message || hostStateLabel)}</span>
                <span>${opQuantLabel ? `${escapeHtml(opQuantLabel)} · ` : ''}${opBytesLabel ? `${escapeHtml(opBytesLabel)} · ` : ''}${opPct != null ? `${opPct}%` : escapeHtml(t('host.working'))}</span>
              </div>
              <div class="win98-progress" role="progressbar" aria-valuenow="${opPct ?? 15}" aria-valuemin="0" aria-valuemax="100">
                ${renderProgressSegments(opPct ?? 18)}
              </div>
            </div>`
              : ''
          }

          ${
            state.hostActionError
              ? `<div class="error-banner" style="margin:0;font-size:11px;font-weight:normal;"><strong>${escapeHtml(t('host.actionError'))}</strong> ${escapeHtml(state.hostActionError)}</div>`
              : ''
          }

          ${!activeOp && selHost.subState === 'qualification_failed' ? renderFailureTelemetry(selHost) : ''}

          ${
            state.inlineDiagnosticsOpen
              ? `<pre class="host-telemetry-pre" style="border-color:#999;">${escapeHtml(JSON.stringify({
                  frontendBuild: feBuild,
                  controllerBuild: ctrlBuild,
                  backendBuild: beBuild,
                  ...(selHost.diagnostics || { hostId: selHost.id, state: hostState }),
                }, null, 2))}</pre>`
              : ''
          }

          <div class="host-build-footer">
            <span>Builds — Frontend: <code>${escapeHtml(feBuild)}</code> · Controller: <code>${escapeHtml(ctrlBuild)}</code> · Backend: <code>${escapeHtml(beBuild)}</code></span>
            <button type="button" id="refresh-interface-btn" class="win98-btn sm" title="${escapeHtml(t('host.refreshInterfaceTip'))}">${escapeHtml(t('host.refreshInterface'))}</button>
          </div>
        </div>
      </fieldset>

      <fieldset class="win98-group">
        <legend>${escapeHtml(t('book.legend'))}</legend>
        <div id="book-dropzone" class="dropzone" tabindex="0" role="button" aria-label="${escapeHtml(t('book.dropTitle'))}" title="EPUB, PDF, TXT (Cmd/Ctrl+O)">
          <div class="dropzone-icon-box" style="padding:2px;">
            <img src="${GENERATED_ASSETS.appIconBook}" width="42" height="42" alt="" style="width:42px;height:42px;object-fit:cover;display:block;" />
          </div>
          <div style="flex:1;min-width:0;">
            <div class="dropzone-title">${escapeHtml(t('book.dropTitle'))}</div>
            <div class="dropzone-sub">${escapeHtml(t('book.dropSub'))}</div>
          </div>
          <input id="book-file-input" type="file" accept=".epub,.pdf,.txt" class="hidden" />
        </div>

        ${
          state.bookLoaded
            ? `
          <div class="book-showcase-card">
            <div class="book-cover-frame" style="background:linear-gradient(155deg, ${state.bookCoverPalette[0]} 0%, ${state.bookCoverPalette[1]} 100%);" title="${escapeHtml(`${state.bookTitle || t('book.untitled')} — ${state.bookAuthor || t('book.unknownAuthor')}`)}">
              ${state.bookAnalysis?.coverUrl
                ? `<img src="${escapeHtml(state.bookAnalysis.coverUrl)}" alt="Cover for ${escapeHtml(state.bookTitle)}" style="width:100%;height:100%;object-fit:contain;">`
                : `<div style="font-family:var(--font-mono);font-size:9px;opacity:0.86;letter-spacing:0.6px;">${escapeHtml(state.bookFormat)}</div>
              <div class="book-cover-title" title="${escapeHtml(state.bookTitle || t('book.untitled'))}">${escapeHtml(state.bookTitle || t('book.untitled'))}</div>
              <div class="book-cover-author" title="${escapeHtml(state.bookAuthor || t('book.unknownAuthor'))}">${escapeHtml(state.bookAuthor || t('book.unknownAuthor'))}</div>`}
            </div>

            <div class="book-meta-column">
              <div class="book-meta-header">
                <div style="min-width:0;flex:1;">
                  <div class="book-meta-title-row">
                    <span class="badge-tag" style="flex-shrink:0;">${escapeHtml(state.bookFormat)}</span>
                    <strong id="book-meta-filename" class="book-meta-filename" title="${escapeHtml(state.selectedFile?.name || state.bookTitle)}">${escapeHtml(state.selectedFile?.name || state.bookTitle)}</strong>
                  </div>
                  <div id="book-meta-output-row" class="book-meta-output-row" role="status" title="${escapeHtml(received ? `~/Desktop/${safeSlug(state.bookTitle)}.m4b` : chapterSummary)}">
                    ${escapeHtml(chapterSummary)}
                    ${received ? ` • Output: <code id="book-output-path">~/Desktop/${safeSlug(state.bookTitle)}.m4b</code>` : ''}
                  </div>
                </div>
                <div style="display:flex;gap:5px;flex-shrink:0;">
                  <button type="button" id="inspect-chapters-btn" class="win98-btn sm">${renderIcon('chapters', 13)} ${escapeHtml(t('book.chaptersBtn'))}</button>
                  ${state.analysisStatus === 'error' && state.selectedFile ? `<button type="button" id="retry-analysis-btn" class="win98-btn sm">${escapeHtml(t('book.retryAnalysis'))}</button>` : ''}
                  <button type="button" id="browse-book-btn" class="win98-btn sm">${escapeHtml(t('book.changeBtn'))}</button>
                  <button type="button" id="clear-book-btn" class="win98-btn sm">${escapeHtml(t('book.clearBtn'))}</button>
                </div>
              </div>

              <div class="form-grid">
                <div class="form-field">
                  <label for="book-title-input">${escapeHtml(t('book.titleLabel'))}</label>
                  <input id="book-title-input" class="win98-input" type="text" value="${escapeHtml(state.bookTitle)}" title="${escapeHtml(state.bookTitle)}" ${!state.selectedFile || state.analysisStatus === 'analyzing' ? 'readonly' : ''} />
                </div>
                <div class="form-field">
                  <label for="book-author-input">${escapeHtml(t('book.authorLabel'))}</label>
                  <input id="book-author-input" class="win98-input" type="text" value="${escapeHtml(state.bookAuthor)}" title="${escapeHtml(state.bookAuthor)}" ${!state.selectedFile || state.analysisStatus === 'analyzing' ? 'readonly' : ''} />
                </div>
              </div>
            </div>
          </div>`
            : `
          <div class="empty-book-panel">
            <div>
              <strong style="font-size:12px;">${escapeHtml(t('book.noBookTitle'))}</strong>
              <div style="font-size:11px;color:var(--text-muted);">
                ${escapeHtml(t('book.noBookSub'))}
              </div>
            </div>
            <div style="display:flex;gap:6px;flex-shrink:0;">
              <button type="button" id="browse-book-btn" class="win98-btn sm">${escapeHtml(t('book.browseBtn'))}</button>
            </div>
          </div>`
        }
      </fieldset>

      <fieldset class="win98-group">
        <legend>${escapeHtml(t('voice.legend'))}</legend>
        <div class="lang-card-header-row">
          <div style="font-size:11px;color:var(--text-muted);">
            ${escapeHtml(t('voice.subtitle'))}
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button type="button" id="open-voice-library-inline-btn" class="win98-btn sm primary">${escapeHtml(t('voice.openLibraryBtn'))}</button>
            <button
              type="button"
              id="preview-narrator-btn"
              class="win98-btn sm"
              ${canPreview ? '' : 'disabled'}
            >${escapeHtml(t('voice.previewShortBtn'))}</button>
          </div>
        </div>

        <div class="lang-cards-grid" role="radiogroup" aria-label="Narration language">
          ${NARRATION_LANGUAGES.map((prof) => {
            const isSelected = state.language === prof.language;
            const sub = prof.language === 'en' ? t('voice.enProfileSub') : t('voice.itProfileSub');
            return `
            <button
              type="button"
              role="radio"
              aria-checked="${isSelected ? 'true' : 'false'}"
              class="lang-card ${isSelected ? 'selected' : ''}"
              data-lang="${prof.language}"
              title="${escapeHtml(prof.tooltip)}"
            >
              <div class="lang-code-badge">${prof.language.toUpperCase()}</div>
              <div style="flex:1;min-width:0;">
                <div style="display:flex;align-items:center;gap:6px;">
                  <strong style="font-size:12.5px;">${prof.nativeLabel}</strong>
                  ${isSelected ? `<span class="lang-selected-check">${escapeHtml(t('voice.activeBadge'))}</span>` : ''}
                </div>
                <div style="font-size:11px;font-weight:bold;color:var(--accent);margin-top:1px;">${prof.name}</div>
                <div style="font-size:10.5px;color:var(--text-muted);margin-top:2px;">${escapeHtml(sub)}</div>
              </div>
            </button>`;
          }).join('')}
        </div>
        ${(() => {
          const narrators = getNarratorsForLanguage(state.language, state.remoteNarrators);
          const activeNarrator = narrators.find((n) => n.id === state.narrator) || narrators[0];
          const missingAny = narrators.some((n) => n.available === false);
          const activeMissing = activeNarrator && activeNarrator.available === false;
          const missingList = activeMissing && Array.isArray(activeNarrator.missingPackages) ? activeNarrator.missingPackages.join(', ') : '';
          const descKey = `narratorDesc.${activeNarrator.id}`;
          const activeDesc = t(descKey) !== descKey ? t(descKey) : (activeNarrator.description || '');
          return `
          <div style="display:flex;align-items:center;gap:8px;margin-top:8px;flex-wrap:wrap;">
            <label for="narrator-select" style="font-size:11px;font-weight:bold;">${escapeHtml(t('voice.narratorLabel'))}</label>
            <select id="narrator-select" class="win98-input" style="min-width:210px;padding:2px 4px;">
              ${narrators.map((n) => `<option value="${escapeHtml(n.id)}" ${n.id === activeNarrator.id ? 'selected' : ''}>${escapeHtml(n.name)}${n.available === false ? escapeHtml(t('voice.dspMissingSuffix')) : ''}</option>`).join('')}
            </select>
            <span style="font-size:10.5px;color:var(--text-muted);flex:1;min-width:160px;">${escapeHtml(activeDesc)}</span>
            ${missingAny ? `<button type="button" id="open-voice-dsp-modal-btn" class="win98-btn sm">${escapeHtml(t('voice.installDspBtn'))}</button>` : ''}
          </div>
          ${activeMissing ? `<div style="font-size:10.5px;color:var(--text-muted);margin-top:4px;">
            ${escapeHtml(t('voice.dspMissingNote', {
              narrator: activeNarrator.name,
              host: translateHostLabel(state.interfaceLocale, getSelectedHost()),
              pkgs: missingList ? ` (${missingList})` : '',
            }))}
          </div>` : ''}`;
        })()}
        ${
          state.previewStatus
            ? `<div style="font-size:11px;color:var(--text-muted);margin-top:6px;">${escapeHtml(state.previewStatus)}</div>`
            : ''
        }
        ${renderHardwareGuidanceBanner(selHost, { compact: true })}
      </fieldset>

      <div class="action-row">
        <div class="pipeline-pills" aria-label="Automated Voxtral TTS pipeline stages">
          <span class="pipeline-pill">${escapeHtml(t('convert.pillAnalyze'))}</span>
          <span class="pipeline-pill">${activeProfile.name}</span>
          <span class="pipeline-pill">${escapeHtml(t('convert.pillVerify'))}</span>
          <span class="pipeline-pill">${escapeHtml(t('convert.pillDeliver'))}</span>
          <span class="pipeline-pill">${escapeHtml(t('convert.pillAutoClose'))}</span>
        </div>
        <button
          type="button"
          id="start-convert-btn"
          class="win98-btn primary"
          ${canConvert() ? '' : 'disabled'}
          title="${escapeHtml(canConvert() ? `${activeProfile.name} (Cmd/Ctrl+Enter)` : `${convertEligibility().reason} ${convertEligibility().resolution}`)}"
        >${escapeHtml(t('convert.startBtn'))}</button>
      </div>
      ${
        state.bookLoaded && !canConvert()
          ? `<div id="convert-blocked-reason" style="font-size:11px;color:var(--text-muted);margin-top:6px;display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <span><strong>${escapeHtml(t('convert.blockedPrefix'))}</strong> ${escapeHtml(convertEligibility().reason)} ${escapeHtml(convertEligibility().resolution)}</span>
              ${(state.selectedFile || state.bookAnalysis?.jobId) && state.analysisStatus !== 'analyzing' && selHost.state === 'ready' ? `<button type="button" id="retry-convert-analysis-btn" class="win98-btn sm">${escapeHtml(t('book.retryAnalysis'))}</button>` : ''}
            </div>`
          : ''
      }
    `;
  }

  if (state.activeTab === 'library') {
    const categorized = categorizeJobs(state.allJobs, state.archivedJobKeys);
    const renderJobHistoryRow = (job, isArchived) => {
      const key = jobIdentityKey(job);
      const shortId = String(job.jobId || '').slice(0, 12);
      const hostLabel = job.hostId === 'local' ? t('host.thisMac') : (job.hostLabel || job.hostId || t('host.thisMac'));
      const chunks = job.verification?.totalChunks || job.progress?.totalChunks || null;
      const chapters = job.analysis?.chapterCount || job.progress?.totalChapters || null;
      const statusLabel = job.status === 'needs_review' ? t('lib.needsReviewBadge') : String(job.status || 'stopped').toUpperCase();
      const badgeClass = job.status === 'needs_review' ? 'warn' : job.status === 'completed_verified' ? 'ok' : '';
      const metaBits = [
        `Host: ${hostLabel}`,
        `Job: ${shortId}`,
        chapters ? `${chapters} ch` : null,
        chunks ? `${chunks} chunks` : null,
      ].filter(Boolean).join(' • ');
      return `
        <div class="library-row" data-job-key="${escapeHtml(key)}">
          <div style="min-width:0;">
            <div class="library-row-title" title="${escapeHtml(job.title || job.jobId)}">
              <strong>${escapeHtml(job.title || job.jobId)}</strong>
              <span style="color:var(--text-muted);"> — ${escapeHtml(job.author || t('book.unknownAuthor'))}</span>
            </div>
            <div class="library-row-meta" style="font-size:11px;color:var(--text-muted);">
              <span class="badge-tag ${badgeClass}">${escapeHtml(statusLabel)}</span>
              ${escapeHtml(metaBits)}
              ${job.error?.code ? ` • [${escapeHtml(job.error.code)}]` : ''}${job.error?.message ? ` ${escapeHtml(job.error.message)}` : ''}
            </div>
          </div>
          <div style="display:flex;gap:6px;flex-shrink:0;flex-wrap:wrap;">
            <button type="button" class="win98-btn sm open-job-btn" data-job-key="${escapeHtml(key)}">${escapeHtml(job.status === 'needs_review' ? t('lib.openReviewBtn') : t('lib.openJobBtn'))}</button>
            ${isArchived
              ? `<button type="button" class="win98-btn sm unarchive-job-btn" data-job-key="${escapeHtml(key)}">${escapeHtml(t('lib.unarchiveBtn'))}</button>`
              : `<button type="button" class="win98-btn sm archive-job-btn" data-job-key="${escapeHtml(key)}">${escapeHtml(t('lib.archiveBtn'))}</button>`}
          </div>
        </div>`;
    };

    return `
      <fieldset class="win98-group" style="margin-bottom:8px;">
        <legend>${escapeHtml(t('lib.completedLegend'))}</legend>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;font-size:11px;color:var(--text-muted);">
          <span>${escapeHtml(t('lib.completedDesc'))}</span>
          <button type="button" id="open-explorer-from-tab" class="win98-btn sm">${escapeHtml(t('lib.openExplorerBtn'))}</button>
        </div>
        <div class="library-list">
          ${state.library.length === 0
            ? `<div style="padding:14px;text-align:center;color:var(--text-muted);">${escapeHtml(t('lib.emptyCompleted'))}</div>`
            : state.library
                .map((book) => {
                  const pal = book.coverPalette || ['#7ec4cf', '#b88cc9'];
                  const profLabel = book.profile || getNarrationProfile(book.language).name;
                  const hostLabel = book.hostId === 'local' ? t('host.thisMac') : (book.hostLabel || book.hostId || t('host.thisMac'));
                  const shortId = String(book.id || '').slice(0, 12);
                  return `
                <div class="library-row" data-job-key="${escapeHtml(jobIdentityKey(book))}">
                  <div style="display:flex;align-items:center;gap:10px;min-width:0;">
                    <div class="book-mini-spine" style="background:linear-gradient(180deg, ${pal[0]}, ${pal[1]});"></div>
                    <div style="min-width:0;">
                      <div class="library-row-title" title="${escapeHtml(book.title)}">
                        <strong>${escapeHtml(book.title)}</strong>
                        <span style="color:var(--text-muted);"> — ${escapeHtml(book.author || t('book.unknownAuthor'))}</span>
                      </div>
                      <div class="library-row-meta" style="font-size:11px;color:var(--text-muted);" title="${escapeHtml(book.outputPath || '')}">
                        <span class="badge-tag ok">${escapeHtml(t('lib.verifiedBadge'))}</span>
                        ${escapeHtml(profLabel)} • ${escapeHtml(hostLabel)} • <code>${escapeHtml(shortId)}</code> • ${formatDuration(book.durationSeconds)} • ${formatFileSize(book.fileSizeBytes)} • <code>${escapeHtml(book.outputPath)}</code>
                      </div>
                    </div>
                  </div>
                  <button type="button" class="win98-btn sm open-media-btn" data-book-id="${book.id}">${renderIcon('disc', 13)} ${escapeHtml(t('job.physicalMedia'))}</button>
                </div>`;
                })
                .join('')}
        </div>
      </fieldset>
      ${categorized.active.length ? `
      <fieldset class="win98-group" style="margin-bottom:8px;">
        <legend>${escapeHtml(t('lib.activeJobsLegend', { count: categorized.active.length }))}</legend>
        <div class="library-list">
          ${categorized.active.map((job) => renderJobHistoryRow(job, false)).join('')}
        </div>
      </fieldset>` : ''}
      ${categorized.attention.length ? `
      <fieldset class="win98-group" style="margin-bottom:8px;">
        <legend>${escapeHtml(t('lib.attentionJobsLegend', { count: categorized.attention.length }))}</legend>
        <div style="font-size:11px;color:var(--text-muted);margin-bottom:6px;">
          ${escapeHtml(t('lib.attentionJobsDesc'))}
        </div>
        <div class="library-list">
          ${categorized.attention.map((job) => renderJobHistoryRow(job, false)).join('')}
        </div>
      </fieldset>` : ''}
      ${categorized.archived.length ? `
      <details class="win98-group" style="margin-bottom:0;padding:8px;">
        <summary style="cursor:pointer;font-size:11.5px;font-weight:bold;">${escapeHtml(t('lib.archivedJobsSummary', { count: categorized.archived.length }))}</summary>
        <div class="library-list" style="margin-top:8px;">
          ${categorized.archived.map((job) => renderJobHistoryRow(job, true)).join('')}
        </div>
      </details>` : ''}
    `;
  }

  return `
    <fieldset class="win98-group">
      <legend>${escapeHtml(t('settings.langLegend'))}</legend>
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
        <span style="font-size:11px;color:var(--text-muted);flex:1;min-width:220px;">${escapeHtml(t('settings.langDesc'))}</span>
        <div style="display:flex;gap:6px;">
          <button type="button" class="win98-btn sm ${state.interfaceLocale === 'it' ? 'primary' : ''}" data-set-locale="it">Italiano (IT)</button>
          <button type="button" class="win98-btn sm ${state.interfaceLocale === 'en' ? 'primary' : ''}" data-set-locale="en">English (EN)</button>
        </div>
      </div>
    </fieldset>

    <fieldset class="win98-group">
      <legend>${escapeHtml(t('settings.themeLegend'))}</legend>
      <div class="theme-grid">
        ${THEME_LIST.map(
          (th) => `
          <button type="button" class="theme-card ${th.id === state.themeId ? 'active' : ''}" data-theme-id="${th.id}">
            <div class="theme-swatches">
              <span style="background:${th.vars['--title-start']}"></span>
              <span style="background:${th.vars['--accent-2']}"></span>
              <span style="background:${th.vars['--accent']}"></span>
              <span style="background:${th.vars['--bg-window']}"></span>
            </div>
            <div style="font-weight:bold;font-size:11.5px;">${th.name}</div>
            <div style="font-size:10px;color:var(--text-muted);">${th.jp} • ${th.tagline}</div>
          </button>`
        ).join('')}
      </div>
    </fieldset>

    <fieldset class="win98-group">
      <legend>${escapeHtml(t('settings.wallpaperLegend'))}</legend>
      <div class="form-grid" style="align-items:end;">
        <div class="form-field">
          <label for="wallpaper-select">${escapeHtml(t('settings.wallpaperLabel'))}</label>
          <select id="wallpaper-select" class="win98-select">
            ${DESKTOP_WALLPAPERS.map(
              (wp) => `<option value="${wp.id}" ${wp.id === state.wallpaperId ? 'selected' : ''}>${wp.name}</option>`
            ).join('')}
          </select>
        </div>
        <div class="form-field">
          <label style="display:flex;align-items:center;gap:7px;cursor:pointer;font-weight:normal;padding:4px 0;">
            <input id="show-hidden-toggle" type="checkbox" ${state.showHiddenFiles ? 'checked' : ''} />
            <span>${escapeHtml(t('settings.showHiddenLabel'))}</span>
          </label>
        </div>
      </div>
    </fieldset>

    <fieldset class="win98-group" style="margin-bottom:0;">
      <legend>${escapeHtml(t('settings.perfLegend'))}</legend>
      <label style="display:flex;align-items:center;gap:8px;margin-bottom:6px;cursor:pointer;">
        <input id="reduce-motion-toggle" type="checkbox" ${state.reduceMotion ? 'checked' : ''} />
        <span>${escapeHtml(t('settings.reduceMotion'))}</span>
      </label>
      <label style="display:flex;align-items:center;gap:8px;cursor:pointer;">
        <input id="auto-close-toggle" type="checkbox" ${state.autoCloseAfterDelivery ? 'checked' : ''} />
        <span>${escapeHtml(t('settings.autoClose'))}</span>
      </label>
    </fieldset>
  `;
}

const verificationCounterKeys = [
  ['verifiedChunks', 'job.verifiedChunks'],
  ['problematicChunks', 'job.problematicChunks'],
  ['recoveredChunks', 'job.recoveredChunks'],
  ['manualReviewChunks', 'job.manualReviewChunks'],
];

function updateJobQuality(update) {
  const values = Object.fromEntries(verificationCounterKeys
    .filter(([key]) => Object.hasOwn(update || {}, key))
    .map(([key]) => [key, update[key]]));
  if (Object.keys(values).length) state.jobQuality = { ...state.jobQuality, ...values };
}

function renderJobQuality() {
  if (!state.jobQuality) return '';
  return `<dl class="job-quality" aria-label="Chunk verification">
    ${verificationCounterKeys.map(([key, tKey]) => `<div><dt>${escapeHtml(t(tKey))}</dt>
      <dd>${Number.isInteger(state.jobQuality[key]) ? state.jobQuality[key] : escapeHtml(t('job.pending'))}</dd></div>`).join('')}
  </dl>`;
}

function renderConversionDialog() {
  if (!state.jobOpen) return '';
  const isComplete = !state.jobRunning && Boolean(state.jobResult);
  const activeProfile = getNarrationProfile(state.language);
  const localizedStageLabel = translateStageLabel(state.interfaceLocale, state.jobStageLabel);
  return `
    <div class="modal-backdrop" role="dialog" aria-modal="true" aria-label="${escapeHtml(t('job.dialogAria'))}">
      <div class="win98-window modal-window">
        <div class="win98-titlebar">
          <div class="win98-titlebar-left">
            ${renderAppIconSvg(16)}
            <span class="win98-titlebar-title">${escapeHtml(isComplete ? t('job.titleComplete') : t('job.titleConverting'))} — ${escapeHtml(state.bookTitle)} (${activeProfile.name})</span>
          </div>
          <div class="win98-titlebar-controls">
            <button type="button" class="win98-ctrl-btn" id="close-job-btn" title="${escapeHtml(t('shell.closeEsc'))}">×</button>
          </div>
        </div>
        <div class="modal-body">
          ${!state.jobError && state.jobRunning && ['optimizing_memory', 'waiting_for_memory', 'restarting_worker', 'resuming_checkpoint'].includes(state.jobSubState) ? `
            <div class="win98-inset" role="status" aria-live="polite" style="padding:7px 9px;margin-bottom:8px;background:var(--surface-raised,#f4f4ee);border-left:3px solid var(--accent-blue,#000080);">
              <div style="font-weight:bold;font-size:11.5px;margin-bottom:2px;">${escapeHtml(localizedStageLabel)}</div>
              <div style="font-size:10.5px;color:var(--text-muted);">
                ${escapeHtml([
                  state.jobRecoveryInfo?.recycleCount != null
                    ? t('job.autoRecoveryCount', { cur: state.jobRecoveryInfo.recycleCount, max: state.jobRecoveryInfo.maxRecycles || 32 })
                    : t('job.autoRecoveryActive'),
                  state.jobRecoveryInfo?.completedChunks != null
                    ? t('job.preservedCheckpoints', { done: state.jobRecoveryInfo.completedChunks, total: state.jobRecoveryInfo.totalChunks })
                    : '',
                  state.jobRecoveryInfo?.freePct != null ? `Free: ${state.jobRecoveryInfo.freePct}%` : '',
                  state.jobRecoveryInfo?.swapMib != null ? `Swap: ${state.jobRecoveryInfo.swapMib} MiB` : '',
                  state.jobRecoveryInfo?.waitedSeconds != null ? `Waited: ${state.jobRecoveryInfo.waitedSeconds}s` : '',
                ].filter(Boolean).join(' · '))}
              </div>
            </div>` : ''}
          ${state.jobError ? `<div class="error-banner">${state.jobDiagnostics?.manualInterventionRequired ? `<strong>${escapeHtml(t('job.manualIntervention'))}</strong> — ` : ''}${state.jobDiagnostics?.code ? `<code>[${escapeHtml(state.jobDiagnostics.code)}]</code> ` : ''}${escapeHtml(state.jobError)}
            ${state.jobDiagnostics ? `<div>${escapeHtml([
              readableCode(state.jobDiagnostics.stage), state.jobDiagnostics.originalMessage,
              state.jobDiagnostics.synthesisComplete ? t('job.synthesisComplete') : '',
              state.jobDiagnostics.synthesisResumable ? t('job.synthesisResumable') : '',
              state.jobDiagnostics.verificationResumable ? t('job.verificationResumable') : '',
              state.jobDiagnostics.completedChunks != null ? t('job.chunksProgress', { done: state.jobDiagnostics.completedChunks, rem: state.jobDiagnostics.remainingChunks }) : '',
              state.jobDiagnostics.log,
            ].filter(Boolean).join(' · '))}</div>` : ''}
            ${state.jobReview?.unresolved?.length && state.jobReviewId ? `
              <details><summary>${escapeHtml(t('job.reviewFlaggedSummary', { count: state.jobReview.unresolved.length }))}</summary>
                <div class="win98-inset" style="max-height:160px;overflow:auto;">
                  ${state.jobReview.unresolved.map((chunk) => `<div>
                    ${escapeHtml(t('job.chunkLabel', { id: chunk }))} ${escapeHtml(state.jobReview.reviewIssues?.filter((issue) => issue.chunkId === chunk)
                      .map((issue) => readableCode(issue.kind || issue.reason || issue.code)).filter(Boolean).join(', ') || '')}
                    <audio controls preload="none" src="${escapeHtml(backend.apiBase)}/api/v1/jobs/${encodeURIComponent(state.jobReviewId)}/review-audio?chunk=${chunk}${state.jobHostId ? `&hostId=${encodeURIComponent(state.jobHostId)}` : ''}${state.jobReview.reviewEvidenceSha256 ? `&evidenceSha256=${encodeURIComponent(state.jobReview.reviewEvidenceSha256)}` : ''}"></audio>
                  </div>`).join('')}
                </div>
                ${state.jobReview.reviewEvidenceSha256 && !state.jobRunning ? `
                  <label><input id="review-confirmation" type="checkbox"> ${escapeHtml(t('job.reviewConfirmCheck'))}</label>
                  <button type="button" class="win98-btn" id="approve-review-btn" disabled>${escapeHtml(t('job.approveReviewBtn'))}</button>
                ` : ''}
              </details>` : ''}
            ${state.interruptedJobId ? `<button type="button" class="win98-btn" id="resume-job-btn">${escapeHtml(t('job.resumeBtn'))}</button>` : ''}
          </div>` : ''}
          ${renderStageStepper(state.jobStageKey, isComplete)}
          ${renderJobQuality()}

          <div class="conversion-header">
            <div class="cd-disc-wrap">
              ${renderDiscSpinnerSvg(54).replace(
                'class="cd-disc-svg"',
                `class="cd-disc-svg ${state.jobRunning && !state.reduceMotion ? 'spinning' : ''}"`
              )}
            </div>
            <div style="flex:1;min-width:0;">
              <div style="font-weight:bold;font-size:12.5px;margin-bottom:2px;">${escapeHtml(localizedStageLabel)}</div>
              <div style="font-size:11px;color:var(--text-muted);margin-bottom:6px;">
                ${escapeHtml(t('job.progressTelemetry', { pct: Math.round(state.jobProgress) }))}
                ${state.autoCloseCountdown !== null ? ` • ${escapeHtml(t('job.autoClosingIn', { sec: state.autoCloseCountdown }))}` : ''}
              </div>
              <div class="win98-progress-track" role="progressbar" aria-valuenow="${Math.round(state.jobProgress)}" aria-valuemin="0" aria-valuemax="100">
                ${renderProgressSegments(state.jobProgress)}
              </div>
            </div>
          </div>

          ${
            isComplete
              ? `
            <div class="delivery-card">
              <div style="margin-top:2px;">${renderIcon('check', 20)}</div>
              <div style="flex:1;min-width:0;">
                <div style="font-weight:bold;font-size:12.5px;margin-bottom:2px;">${escapeHtml(t('job.deliveredTitle'))}</div>
                <div style="font-size:11.5px;margin-bottom:3px;">
                  ${escapeHtml(t('job.fileLabel'))} <code>${escapeHtml(state.jobResult.outputPath)}</code> • ${escapeHtml(t('job.verifiedDuration'))} <strong>${formatDuration(state.jobResult.durationSeconds)}</strong>
                </div>
                <div style="font-size:10.5px;color:var(--text-muted);display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                  <span>Audiobook Studio 98 • ${activeProfile.name} • ${escapeHtml(t('job.integrityVerified'))}</span>
                  <div style="display:flex;gap:5px;">
                    <button type="button" id="delivery-open-finder-btn" class="win98-btn sm">${escapeHtml(t('job.openInFinder'))}</button>
                    ${
                      state.autoCloseCountdown !== null
                        ? `<button type="button" id="pause-autoclose-btn" class="win98-btn sm">${escapeHtml(t('job.keepOpen'))}</button>`
                        : ''
                    }
                  </div>
                </div>
              </div>
            </div>`
              : `
            <div class="metrics-grid">
              <div><strong>${escapeHtml(t('job.currentChapter'))}</strong> ${state.jobChapter} / ${state.jobTotalChapters || '—'}</div>
              <div><strong>${escapeHtml(t('job.estRemaining'))}</strong> ${state.jobRunning ? formatDuration(state.jobEtaSeconds) : '0m 00s'}</div>
              <div><strong>${escapeHtml(t('job.throughput'))}</strong> ${state.jobThroughput ? `${state.jobThroughput} chars/s` : '—'}</div>
              <div><strong>${escapeHtml(t('job.connection'))}</strong> ${escapeHtml(state.jobConnection)}</div>
            </div>`
          }

          ${
            state.dreamModeOpen
              ? `
            <div class="win98-inset" style="padding:6px;margin-bottom:8px;">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:5px;">
                <strong style="font-size:11px;">${escapeHtml(t('job.dreamTitle'))}</strong>
                <select id="dream-scene-select" class="win98-select" style="font-size:11px;padding:2px 4px;">
                  ${DREAM_SCENES.map(
                    (s) => `<option value="${s.id}" ${s.id === state.dreamScene ? 'selected' : ''}>${s.name}</option>`
                  ).join('')}
                </select>
              </div>
              <canvas id="dream-canvas" width="584" height="200" style="width:100%;height:auto;display:block;border:1px solid var(--bevel-black);"></canvas>
            </div>`
              : ''
          }

          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
            <div style="display:flex;gap:6px;">
              <button type="button" id="toggle-logs-btn" class="win98-btn">${escapeHtml(state.logsExpanded ? t('job.hideLogs') : t('job.showLogs'))}</button>
              ${!isComplete ? `<button type="button" id="toggle-dream-btn" class="win98-btn">${escapeHtml(state.dreamModeOpen ? t('job.exitDream') : t('job.enterDream'))}</button>` : ''}
            </div>
            <div style="display:flex;gap:6px;">
              ${
                state.jobResult
                  ? `<button type="button" id="open-result-media-btn" class="win98-btn">${renderIcon('disc', 13)} ${escapeHtml(t('job.physicalMedia'))}</button>`
                  : ''
              }
              <button type="button" id="cancel-or-done-btn" class="win98-btn primary">${escapeHtml(state.jobRunning ? t('job.cancelJob') : t('job.done'))}</button>
            </div>
          </div>

          ${
            state.logsExpanded
              ? `<div id="tech-logs-box" class="win98-inset log-box">${escapeHtml(state.jobLogs.join('\n'))}</div>`
              : ''
          }
        </div>
      </div>
    </div>
  `;
}

function renderActiveModal() {
  if (!state.modal) return '';
  let title = '';
  let body = '';
  let wide = false;

  if (state.modal === 'audiobooks') {
    wide = true;
    title = 'My Audiobooks — Virtual Explorer';
    const findLibraryBook = (key) => {
      if (!key) return null;
      const byComposite = state.library.find((b) => jobIdentityKey(b) === key);
      if (byComposite) return byComposite;
      const matches = state.library.filter((b) => b.id === key);
      if (matches.length === 1) return matches[0];
      if (matches.length > 1) {
        const preferredHost = (state.bookAnalysis?.jobId === key && state.bookAnalysis?.hostId)
          || state.jobHostId
          || state.selectedHostId;
        return matches.find((b) => (b.hostId || 'local') === preferredHost) || null;
      }
      return null;
    };
    const selectedBook = findLibraryBook(state.explorerSelectedBookId) || (!state.explorerSelectedBookId ? (state.library[0] || null) : null);
    const isConnected = Boolean(state.health.controllerConnected);
    body = `
      <div class="explorer-address-bar">
        <strong>Address:</strong>
        <div class="win98-inset explorer-address-path">C:\\Luca Alberti\\My Audiobooks  [VERIFIED DESKTOP LIBRARY]</div>
      </div>
      <div class="explorer-toolbar">
        <div>
          <strong>${state.library.length}</strong> ${state.library.length === 1 ? 'audiobook' : 'audiobooks'}
          • <span class="badge-tag ok">VERIFIED LIBRARY</span>
        </div>
        ${
          selectedBook
            ? `<div style="display:flex;gap:5px;flex-wrap:wrap;">
                <button type="button" class="win98-btn sm explorer-action-btn" data-lib-action="open-finder" ${isConnected ? '' : 'disabled'}>Open in Finder</button>
                <button type="button" class="win98-btn sm explorer-action-btn" data-lib-action="open-books" ${isConnected ? '' : 'disabled'}>Open in Apple Books</button>
                <button type="button" class="win98-btn sm explorer-action-btn" data-lib-action="download" ${isConnected ? '' : 'disabled'}>Re-download</button>
                <button type="button" class="win98-btn sm primary open-media-btn" data-book-id="${escapeHtml(jobIdentityKey(selectedBook))}">Physical Media...</button>
              </div>`
            : ''
        }
      </div>

      ${state.explorerNotice ? `<div style="padding:6px 9px;margin-bottom:8px;background:var(--bg-surface);border:1px solid var(--accent);font-size:11px;">${escapeHtml(state.explorerNotice)}</div>` : ''}

      <div class="win98-inset" style="max-height:220px;overflow-y:auto;">
        ${
          state.library.length === 0
            ? `<div style="padding:20px;text-align:center;color:var(--text-muted);">No completed audiobooks reported by the connected backend yet.</div>`
            : `<table class="chapter-table">
                <thead>
                  <tr>
                    <th style="width:28px;"></th>
                    <th>Title &amp; Author</th>
                    <th style="width:105px;">Profile</th>
                    <th style="width:82px;">Duration</th>
                    <th style="width:74px;">Size</th>
                    <th style="width:88px;">Completed</th>
                    <th style="width:78px;">Status</th>
                  </tr>
                </thead>
                <tbody>
                  ${state.library
                    .map((b) => {
                      const pal = b.coverPalette || ['#7ec4cf', '#b88cc9'];
                      const bookKey = jobIdentityKey(b);
                      const isSel = selectedBook && jobIdentityKey(selectedBook) === bookKey;
                      const dateStr = b.completedAt ? String(b.completedAt).slice(0, 10) : 'Not Available';
                      return `
                      <tr class="explorer-book-row" data-book-id="${escapeHtml(bookKey)}" data-host-id="${escapeHtml(b.hostId || 'local')}" style="cursor:pointer;background:${isSel ? 'var(--bg-surface)' : 'transparent'};">
                        <td><div style="width:18px;height:24px;background:linear-gradient(180deg,${pal[0]},${pal[1]});border:1px solid var(--bevel-black);"></div></td>
                        <td>
                          <strong>${escapeHtml(b.title)}</strong>
                          <div style="font-size:10.5px;color:var(--text-muted);">${escapeHtml(b.author || 'Unknown Author')}</div>
                        </td>
                        <td>${escapeHtml(b.profile || getNarrationProfile(b.language).name)}</td>
                        <td style="font-family:var(--font-mono);">${formatDuration(b.durationSeconds)}</td>
                        <td style="font-family:var(--font-mono);">${formatFileSize(b.fileSizeBytes)}</td>
                        <td style="font-family:var(--font-mono);">${escapeHtml(dateStr)}</td>
                        <td><span class="badge-tag ${b.verified ? 'ok' : 'warn'}">${b.verified ? 'VERIFIED' : 'PENDING'}</span></td>
                      </tr>`;
                    })
                    .join('')}
                </tbody>
              </table>`
        }
      </div>

      ${
        selectedBook
          ? `<div class="win98-group" style="margin:9px 0 0;">
              <legend>Conversion Information — ${escapeHtml(selectedBook.title)}</legend>
              <div style="font-size:11px;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px 12px;">
                <div><strong>Profile:</strong> ${escapeHtml(selectedBook.profile || getNarrationProfile(selectedBook.language).name)}</div>
                <div><strong>Chapters:</strong> ${selectedBook.chapters || 'Not Available'}</div>
                <div><strong>Desktop Path:</strong> <code>${escapeHtml(selectedBook.outputPath || 'Not Available')}</code></div>
                <div><strong>Processing Host:</strong> ${escapeHtml(selectedBook.hostLabel || 'Verified Host')}</div>
              </div>
            </div>`
          : ''
      }
    `;
  } else if (state.modal === 'computer') {
    wide = true;
    title = t('explorer.computerTitle');
    const activeProfile = getNarrationProfile(state.language);
    const totalDur = state.library.reduce((acc, b) => acc + (b.durationSeconds || 0), 0);
    const selHost = getSelectedHost();
    const clientLabel = typeof navigator !== 'undefined' ? `${navigator.platform || 'Local Workstation'} (${navigator.hardwareConcurrency || '?'} logical cores)` : 'Not Available';
    body = `
      <div class="photo-header-strip win98-inset" style="margin-bottom:9px;">
        <img src="${GENERATED_ASSETS.aboutStudio}" alt="Imaginary Multimedia Corporation Workstation" style="width:100%;height:112px;object-fit:cover;display:block;" />
        <div class="photo-header-caption">
          <div>
            <strong>IMAGINARY MULTIMEDIA WORKSTATION 98</strong>
            <div style="font-size:10px;opacity:0.9;">Factual Runtime Telemetry • Unavailable fields explicitly marked Not Available</div>
          </div>
          ${renderMonogramSvg(24)}
        </div>
      </div>

      <div class="win98-inset">
        <table class="sysprop-table">
          <tbody>
            <tr><td>${escapeHtml(t('explorer.localClient'))}</td><td>${escapeHtml(clientLabel)}</td></tr>
            <tr><td>${escapeHtml(t('explorer.selectedHost'))}</td><td>${escapeHtml(translateHostLabel(state.interfaceLocale, selHost))} — <strong>${escapeHtml(translateHostState(state.interfaceLocale, selHost.state, selHost.stateLabel || 'Not configured'))}</strong></td></tr>
            <tr><td>${escapeHtml(t('explorer.voxtralBackend'))}</td><td>${escapeHtml(state.health.ttsBackend || 'Not Provisioned on Selected Host')}</td></tr>
            <tr><td>${escapeHtml(t('explorer.unifiedMemory'))}</td><td>${escapeHtml(state.health.unifiedMemory || (selHost.hardware?.ramGb ? `${selHost.hardware.ramGb} GB Unified Memory` : 'Not Available'))}</td></tr>
            <tr><td>${escapeHtml(t('explorer.activeProfile'))}</td><td><strong>${activeProfile.name}</strong> (${activeProfile.id})</td></tr>
            <tr><td>${escapeHtml(t('explorer.interfaceLocale'))}</td><td><strong>${state.interfaceLocale === 'it' ? 'Italiano (IT)' : 'English (EN)'}</strong></td></tr>
            <tr><td>${escapeHtml(t('explorer.releaseBuild'))}</td><td>Audiobook Studio 98 • ${escapeHtml(state.health.controllerVersion || RELEASE_VERSION)}${state.health.buildId ? ` (${escapeHtml(state.health.buildId)})` : ''} — Luca Alberti Edition</td></tr>
            <tr><td>${escapeHtml(t('explorer.completedCount'))}</td><td>${state.library.length} (${formatDuration(totalDur)})</td></tr>
          </tbody>
        </table>
      </div>
    `;
  } else if (state.modal === 'documents') {
    wide = true;
    title = "Luca's Documents — Virtual Folder (1998)";
    const visibleFiles = VIRTUAL_FILES.filter((f) => state.showHiddenFiles || !f.hidden);
    const hiddenCount = VIRTUAL_FILES.filter((f) => f.hidden).length;
    body = `
      <div class="explorer-address-bar">
        <strong>Address:</strong>
        <div class="win98-inset explorer-address-path">C:\\Luca Alberti\\Documents\\Correspondence_1998</div>
      </div>
      <div class="explorer-toolbar">
        <span>Virtual decorative documents (read-only, zero host filesystem access). Double-click or click Open to view in Notepad.</span>
        <label style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
          <input id="docs-show-hidden-toggle" type="checkbox" ${state.showHiddenFiles ? 'checked' : ''} />
          <span>Show hidden files (${hiddenCount})</span>
        </label>
      </div>
      <div class="win98-inset" style="max-height:290px;overflow-y:auto;">
        <table class="chapter-table">
          <thead>
            <tr>
              <th>Filename</th>
              <th style="width:165px;">Type</th>
              <th style="width:95px;">Size</th>
              <th style="width:128px;">Modified</th>
              <th style="width:74px;"></th>
            </tr>
          </thead>
          <tbody>
            ${visibleFiles
              .map(
                (f) => `
              <tr>
                <td>
                  <strong>${escapeHtml(f.filename)}</strong>
                  ${f.hidden ? '<span class="badge-tag" style="margin-left:5px;">HIDDEN</span>' : ''}
                </td>
                <td>${escapeHtml(f.kind)}</td>
                <td style="font-family:var(--font-mono);">${escapeHtml(f.size)}</td>
                <td style="font-family:var(--font-mono);">${escapeHtml(f.modified)}</td>
                <td><button type="button" class="win98-btn sm open-virtual-file-btn" data-file-id="${f.id}">Open</button></td>
              </tr>`
              )
              .join('')}
          </tbody>
        </table>
      </div>
    `;
  } else if (state.modal === 'notepad') {
    const file = getVirtualFileById(state.notepadFileId) || VIRTUAL_FILES[0];
    title = `${file.filename} — Notepad`;
    body = `
      <div class="explorer-toolbar" style="margin-bottom:6px;padding:3px 8px;">
        <span>Virtual Notepad (Read-Only Decorative Document)</span>
        <button type="button" id="notepad-back-docs" class="win98-btn sm">Luca’s Documents...</button>
      </div>
      <div class="win98-inset">
        <pre class="notepad-paper">${escapeHtml(file.content)}</pre>
      </div>
      <div style="display:flex;justify-content:space-between;font-size:10.5px;color:var(--text-muted);margin-top:6px;">
        <span>${escapeHtml(file.filename)} • ${escapeHtml(file.size || '')}</span>
        <span>${file.content.split('\n').length} lines • Virtual File</span>
      </div>
    `;
  } else if (state.modal === 'recycle') {
    title = 'Recycle Bin — Virtual Desktop';
    body = `
      <div style="font-size:11px;color:var(--text-muted);margin-bottom:8px;">
        Decorative 1998 Recycle Bin. Does not interact with your real macOS Trash or files.
      </div>
      <div class="win98-inset">
        <table class="chapter-table">
          <thead>
            <tr>
              <th>Filename</th>
              <th>Original Location</th>
              <th>Deleted</th>
              <th style="width:74px;"></th>
            </tr>
          </thead>
          <tbody>
            ${RECYCLE_BIN_ITEMS.map(
              (item) => `
              <tr>
                <td><strong>${escapeHtml(item.filename)}</strong></td>
                <td style="font-family:var(--font-mono);font-size:10.5px;">${escapeHtml(item.origin)}</td>
                <td style="font-family:var(--font-mono);">${escapeHtml(item.deletedAt)}</td>
                <td><button type="button" class="win98-btn sm open-virtual-file-btn" data-file-id="${item.id}">Inspect</button></td>
              </tr>`
            ).join('')}
          </tbody>
        </table>
      </div>
    `;
  } else if (state.modal === 'dreamscape') {
    wide = true;
    title = 'Dreamscape.scr — Local Screensaver Preview';
    body = `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;gap:8px;flex-wrap:wrap;">
        <span style="font-size:11px;color:var(--text-muted);">Lightweight local Nano Banana 3 scene preview (zero synthesis-server GPU usage).</span>
        <select id="dream-scene-select" class="win98-select" style="font-size:11.5px;">
          ${DREAM_SCENES.map((s) => `<option value="${s.id}" ${s.id === state.dreamScene ? 'selected' : ''}>${s.name}</option>`).join('')}
        </select>
      </div>
      <div class="win98-inset" style="padding:6px;background:#1a152b;">
        <canvas id="dream-canvas" width="760" height="270" style="width:100%;height:auto;display:block;"></canvas>
      </div>
    `;
  } else if (state.modal === 'about') {
    title = 'About Audiobook Studio 98 — System Properties';
    body = `
      <div class="photo-header-strip win98-inset" style="margin-bottom:10px;">
        <img src="${GENERATED_ASSETS.aboutStudio}" alt="Imaginary Multimedia Corporation 1998 Reference Audio Deck and Linen Book" style="width:100%;height:142px;object-fit:cover;display:block;" />
        <div class="photo-header-caption">
          <div>
            <strong style="font-size:13.5px;letter-spacing:0.6px;">AUDIOBOOK STUDIO 98</strong>
            <div style="font-size:10.5px;opacity:0.92;">Digital Narration System • Voxtral TTS Edition (Build 1998.LA)</div>
          </div>
          <span style="font-size:10px;opacity:0.88;">Tokyo / Palo Alto</span>
        </div>
      </div>

      <div class="edition-card">
        <div class="edition-card-left">
          ${renderMonogramSvg(38)}
          <div>
            <div style="font-weight:bold;font-size:12.5px;">Luca Alberti Edition</div>
            <div style="font-size:11px;color:var(--text-muted);">Personal Signature Build • Curated for Luca Alberti</div>
            <div style="font-size:10.5px;font-style:italic;color:var(--text-muted);">“Literature for a future that never happened.”</div>
          </div>
        </div>
        <span style="font-family:var(--font-mono);font-size:10.5px;color:var(--text-muted);">SER. NO. IMC-98-LA</span>
      </div>

      <fieldset class="win98-group" style="margin-bottom:8px;">
        <legend>Architecture &amp; Runtime Boundaries</legend>
        <div style="font-size:11px;color:var(--text-muted);line-height:1.5;">
          • <strong>Narration Engine:</strong> Exclusively Voxtral TTS with backend-optimized <em>Voxtral Italiano</em> and <em>Voxtral English</em> profiles.<br/>
          • <strong>Frontend &amp; Controller:</strong> 100% local Mac UI (${escapeHtml(state.health.controllerVersion || RELEASE_VERSION)}) decoupled from heavy local or remote SSH inference runtimes.<br/>
          • <strong>Active Processing Host:</strong> ${escapeHtml(getSelectedHost().label)} (${escapeHtml(getSelectedHost().stateLabel || 'Not configured')}).
        </div>
      </fieldset>

      <div class="win98-inset" style="padding:8px;font-size:11px;display:flex;flex-wrap:wrap;gap:8px;justify-content:space-between;align-items:center;">
        <span style="color:var(--text-muted);">Offline Mirror:
          <button type="button" id="open-website-secret" class="win98-menu-btn" style="text-decoration:underline;padding:0 3px;">http://www.imaginary-multimedia.co.jp/~studio98/</button>
        </span>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <button type="button" id="open-splash-secret" class="win98-btn sm">Splash Art</button>
          <button type="button" id="open-archives-secret" class="win98-btn sm">Corporate Archives (1998)</button>
          <button type="button" id="open-mall-secret" class="win98-btn sm">Atrium Level B2</button>
        </div>
      </div>
    `;
  } else if (state.modal === 'splash') {
    wide = true;
    title = 'Audiobook Studio 98 — Collector Edition Splash';
    body = `
      <div class="splash-stage win98-inset">
        <img class="splash-bg-img" src="${GENERATED_ASSETS.splashBg}" alt="Classical marble colonnade and iridescent compact disc over twilight ocean" />
        <div class="splash-overlay">
          <div>
            <div style="font-size:10px;letter-spacing:2px;opacity:0.9;margin-bottom:6px;">IMAGINARY MULTIMEDIA CORPORATION • 想像マルチメディア</div>
            <div style="font-size:32px;font-weight:bold;letter-spacing:1.4px;line-height:1.05;margin-bottom:6px;">AUDIOBOOK STUDIO 98</div>
            <div style="font-size:13px;letter-spacing:0.6px;opacity:0.95;margin-bottom:6px;">Digital Narration System / デジタル朗読システム</div>
            <div style="font-size:12px;font-style:italic;opacity:0.9;">“Literature for a future that never happened.”</div>
          </div>
          <div style="display:flex;align-items:flex-end;justify-content:space-between;gap:12px;">
            <div style="display:flex;align-items:center;gap:10px;background:rgba(18,14,34,0.68);padding:7px 11px;border:1px solid rgba(255,255,255,0.3);">
              ${renderMonogramSvg(34)}
              <div>
                <div style="font-weight:bold;font-size:12px;">Luca Alberti Edition</div>
                <div style="font-family:var(--font-mono);font-size:10px;opacity:0.86;">BUILD 98.4.LA • QWEN TTS EDITION</div>
              </div>
            </div>
            <button type="button" id="splash-enter-btn" class="win98-btn primary">Enter Studio</button>
          </div>
        </div>
      </div>
    `;
  } else if (state.modal === 'chapters') {
    wide = true;
    title = state.bookTitle ? `${t('chapters.windowTitle')} — ${state.bookTitle}` : t('chapters.windowTitle');
    body = chapterInspector();
  } else if (state.modal === 'media') {
    wide = true;
    const book = state.mediaBookId
      ? (state.library.find((b) => jobIdentityKey(b) === state.mediaBookId) || null)
      : null;
    const editions = getMediaEditions(state.mediaFormat);
    const activeEditionId = state.mediaEditionsByFormat[state.mediaFormat] || editions[0].id;
    const dims = getMediaCanvasDimensions(state.mediaFormat);
    title = `Physical Media Generator — ${book ? book.title : 'No Book Selected'}`;
    body = book
      ? `
      <div style="display:flex;gap:8px;align-items:center;justify-content:space-between;margin-bottom:8px;flex-wrap:wrap;">
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
          <label for="media-book-select"><strong>Book:</strong></label>
          <select id="media-book-select" class="win98-select">
            ${state.library.map((b) => {
              const key = jobIdentityKey(b);
              return `<option value="${escapeHtml(key)}" ${key === jobIdentityKey(book) ? 'selected' : ''}>${escapeHtml(b.title)}</option>`;
            }).join('')}
          </select>
          <label for="media-format-select"><strong>Format:</strong></label>
          <select id="media-format-select" class="win98-select">
            ${MEDIA_FORMATS.map((f) => `<option value="${f.id}" ${f.id === state.mediaFormat ? 'selected' : ''}>${f.name}</option>`).join('')}
          </select>
          <label for="media-edition-select"><strong>Edition:</strong></label>
          <select id="media-edition-select" class="win98-select">
            ${editions.map((ed) => `<option value="${ed.id}" ${ed.id === activeEditionId ? 'selected' : ''}>${escapeHtml(ed.name)}</option>`).join('')}
          </select>
        </div>
        <button type="button" id="export-media-png-btn" class="win98-btn primary">Export PNG...</button>
      </div>
      <div id="physical-media-stage" class="win98-inset" data-orientation="${dims.orientation}" style="padding:10px;text-align:center;background:#231e33;">
        <canvas id="physical-media-canvas" width="${dims.width}" height="${dims.height}" style="max-width:100%;max-height:480px;width:auto;height:auto;display:block;margin:0 auto;"></canvas>
      </div>
      <div style="font-size:11px;color:var(--text-muted);margin-top:6px;display:flex;justify-content:space-between;">
        <span>Rendered locally using verified book metadata. Does not alter or transcode your M4B file.</span>
        <span>Luca Alberti Edition</span>
      </div>`
      : `<div style="padding:16px;text-align:center;color:var(--text-muted);">Convert an audiobook first to generate physical media artwork.</div>`;
  } else if (state.modal === 'archives') {
    wide = true;
    title = 'Imaginary Multimedia Corporation — 1998 Archives';
    body = renderArchivesHtml(state.archiveDocId);
  } else if (state.modal === 'catalog') {
    wide = true;
    title = 'Product Catalog 1998 — Imaginary Multimedia Corporation';
    body = renderCatalogHtml();
  } else if (state.modal === 'mall') {
    wide = true;
    title = 'Crystal Plaza — Atrium Level B2';
    body = renderAbandonedMallHtml(state.library, state.mallWing);
  } else if (state.modal === 'website') {
    wide = true;
    title = 'Internet 98 — The Last Website on Earth (Offline Mirror)';
    body = renderLastWebsiteHtml(state.visitorCount, state.guestbook, state.websiteSubpage);
  } else if (state.modal === 'install-voice-dsp') {
    wide = false;
    title = t('voiceDsp.title');
    const selHost = getSelectedHost();
    const targetLabel = translateHostLabel(state.interfaceLocale, selHost);
    body = `
      <div style="font-size:11.5px;line-height:1.5;display:flex;flex-direction:column;gap:9px;">
        <div>
          ${escapeHtml(t('voiceDsp.intro', { host: targetLabel, hostId: state.selectedHostId || 'local' }))}
        </div>
        <div class="win98-inset" style="padding:7px 9px;background:var(--bg-surface);font-size:11px;">
          <strong>${escapeHtml(t('voiceDsp.packagesTitle'))}</strong><br/>
          • <code>${escapeHtml(t('voiceDsp.pkgScipy'))}</code><br/>
          • <code>${escapeHtml(t('voiceDsp.pkgLoudnorm'))}</code><br/>
          • <code>${escapeHtml(t('voiceDsp.pkgPraat'))}</code>
        </div>
        ${state.voiceDspStatus ? `<div style="font-size:11px;color:var(--text-muted);">${escapeHtml(state.voiceDspStatus)}</div>` : ''}
        ${state.voiceDspError ? `<div class="error-banner">${escapeHtml(state.voiceDspError)}</div>` : ''}
        <label style="display:flex;align-items:flex-start;gap:6px;font-size:11px;cursor:pointer;">
          <input type="checkbox" id="voice-dsp-consent-cb" ${state.voiceDspConsent ? 'checked' : ''} ${state.voiceDspInstalling ? 'disabled' : ''} />
          <span>${escapeHtml(t('voiceDsp.consent', { host: targetLabel }))}</span>
        </label>
        <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:4px;">
          <button type="button" id="voice-dsp-cancel-btn" class="win98-btn" ${state.voiceDspInstalling ? 'disabled' : ''}>${escapeHtml(t('voiceDsp.cancel'))}</button>
          <button type="button" id="voice-dsp-install-btn" class="win98-btn primary" ${!state.voiceDspConsent || state.voiceDspInstalling ? 'disabled' : ''}>${escapeHtml(state.voiceDspInstalling ? t('voiceDsp.installing') : t('voiceDsp.installBtn'))}</button>
        </div>
      </div>
    `;
  } else if (state.modal === 'confirm-4bit') {
    wide = false;
    title = t('modal4bit.title');
    body = `
      <div style="font-size:11.5px;line-height:1.5;display:flex;flex-direction:column;gap:9px;">
        <div>
          <strong>${escapeHtml(t('modal4bit.heading'))}</strong>
          <ul style="margin:5px 0 0 18px;padding:0;">
            <li>${escapeHtml(t('modal4bit.bullet6bit'))}</li>
            <li>${escapeHtml(t('modal4bit.bullet4bit'))}</li>
          </ul>
        </div>
        <div class="win98-inset" style="padding:7px 9px;background:var(--bg-surface);font-size:11px;">
          <strong>${escapeHtml(t('modal4bit.benchTitle'))}</strong><br/>
          • ${escapeHtml(t('modal4bit.bench1'))}<br/>
          • ${escapeHtml(t('modal4bit.bench2'))}<br/>
          • ${escapeHtml(t('modal4bit.bench3'))}
        </div>
        <div>
          ${escapeHtml(t('modal4bit.confirmExplain'))}
        </div>
        <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:4px;">
          <button type="button" id="confirm-4bit-cancel-btn" class="win98-btn">${escapeHtml(t('modal4bit.cancel'))}</button>
          <button type="button" id="confirm-4bit-proceed-btn" class="win98-btn primary">${escapeHtml(t('modal4bit.confirm'))}</button>
        </div>
      </div>
    `;
  } else if (state.modal === 'hosts') {
    wide = true;
    title = t('host.manageModalTitle');
    const hostList = getEffectiveHostList();
    const localHost = hostList.find((h) => h.id === 'local') || hostList[0];
    const remoteHosts = hostList.filter((h) => h.type === 'remote');
    const localInsp = localHost.inspection || state.localInspection;
    const localHw = localInsp?.hardware || localHost.hardware || state.health.hardware;
    const localSummary = localInsp?.summary || null;
    const localOp = localHost.operation?.active ? localHost.operation : null;
    const localPct = localOp && typeof localOp.progress === 'number' ? Math.round(localOp.progress * 100) : null;
    const localQuant = localHost.selectedQuantization || localHost.quantizationTier || '6bit';
    const localRev = localHost.modelRevision || (localQuant === '4bit' ? 'f98fc91b' : '11682c79');
    const localOpBytes = localOp && localOp.totalBytes > 0
      ? `${formatFileSize(localOp.completedBytes || 0)} / ${formatFileSize(localOp.totalBytes)}`
      : '';
    const draft = state.remoteDraft;

    body = `
      <div style="font-size:11.5px;line-height:1.45;">
        <fieldset class="win98-group">
          <legend>${escapeHtml(t('host.thisMac'))}</legend>
          <div class="host-panel-card" style="margin-top:0;padding:4px 2px;background:transparent;">
            <div class="host-panel-header">
              <div class="host-panel-title-group">
                <strong>${escapeHtml(t('host.thisMac'))}</strong>
                <span class="badge-tag ${hostBadgeClass(localHost.state)}">${escapeHtml(translateHostState(state.interfaceLocale, localHost.state, localHost.stateLabel || 'Not configured').toUpperCase())}</span>
                <span class="badge-tag">${escapeHtml(localQuant === '4bit' ? t('host.model4BitBadge') : t('host.model6BitBadge'))}</span>
                ${state.selectedHostId === 'local' ? `<span class="badge-tag ok">${escapeHtml(t('host.selectedBadge'))}</span>` : ''}
              </div>
              <div class="host-panel-actions">
                ${state.selectedHostId !== 'local' ? `<button type="button" class="win98-btn sm host-select-btn" data-host-id="local">${escapeHtml(t('host.useThisMac'))}</button>` : ''}
                ${
                  localOp
                    ? `<button type="button" class="win98-btn sm host-cancel-op-btn" data-host-id="local">${escapeHtml(t('host.pauseSetup'))}</button>`
                    : (localHost.state !== 'ready' && localHost.nextStep?.action === 'install_local'
                      ? `<button type="button" id="modal-install-local-btn" class="win98-btn sm primary">${escapeHtml(t('host.installOnThisMac'))}</button>`
                      : '')
                }
                ${
                  !localOp && (localHost.state === 'qualification_required' || localHost.nextStep?.action === 'qualify_local')
                    ? `<button type="button" id="hosts-qualify-btn" class="win98-btn sm primary">${escapeHtml(localHost.subState === 'qualification_failed' ? t('host.retryQualBtn', { quant: localQuant.toUpperCase() }) : t('host.qualifyMacBtn', { quant: localQuant.toUpperCase() }))}</button>`
                    : ''
                }
                ${
                  !localOp && localQuant !== '4bit' && (localHost.subState === 'qualification_failed' || (localHw?.ramGb && localHw.ramGb < 12 && localHost.stages?.models?.ready))
                    ? `<button type="button" id="hosts-enable-4bit-btn" class="win98-btn sm">${escapeHtml(t('host.enable4BitBtn'))}</button>`
                    : ''
                }
                ${
                  !localOp && localHost.state === 'ready' && localHost.stages?.samples?.status === 'failed'
                    ? `<button type="button" id="hosts-retry-samples-btn" class="win98-btn sm">${escapeHtml(t('host.retryVoiceSamples'))}</button>`
                    : ''
                }
                <button type="button" class="win98-btn sm host-test-btn" data-host-id="local">${escapeHtml(t('host.refresh'))}</button>
                <button type="button" class="win98-btn sm host-diag-btn" data-host-id="local">${escapeHtml(state.hostDiagnosticsOpenId === 'local' ? t('host.hideDiagnostics') : t('host.diagnostics'))}</button>
              </div>
            </div>

            ${localHw ? `<div class="host-panel-meta"><span>${localHw.appleSilicon ? 'Apple Silicon' : escapeHtml(localHw.arch || 'Unknown')} · ${localHw.ramGb || '?'} GB RAM · ${localHw.diskFreeGb || '?'} GB free disk</span><span><strong>${escapeHtml(localQuant === '4bit' ? t('host.quant4Bit') : t('host.quant6Bit'))}</strong> (rev <code>${escapeHtml(String(localRev).slice(0, 8))}</code>)</span></div>` : ''}
            <div class="host-panel-explanation">${escapeHtml(localHost.explanation || localHost.reason || '')}</div>

            ${
              localHost.stages
                ? (() => {
                    const st = localHost.stages;
                    const b = (lbl, ok, warn, txt) => `<span class="badge-tag ${ok ? 'ok' : (warn ? 'warn' : '')}">${escapeHtml(lbl)}: ${escapeHtml(txt)}</span>`;
                    const qs = st.qualification?.status || 'pending';
                    const ss = st.samples?.status || 'missing';
                    const qt = (st.qualification?.quantizationTier || localQuant).toUpperCase();
                    return `<div class="host-stage-badges">
                      ${b(t('host.stageDependencies'), Boolean(st.dependencies?.ready), false, st.dependencies?.ready ? t('host.statusInstalled') : t('host.statusMissing'))}
                      ${b(t('host.stageModels'), Boolean(st.models?.ready), false, st.models?.ready ? (st.models?.lowMemory4BitReady ? '6-BIT + 4-BIT' : '6-BIT') : (st.models?.status === 'partial' ? t('host.statusPartial') : t('host.statusMissing')))}
                      ${b(t('host.stageQualification'), qs === 'passed' || qs === 'legacy_verified', qs === 'failed', qs === 'passed' ? `PASSED (${qt})` : `${qs.toUpperCase()} (${qt})`)}
                      ${b(t('host.stageSamples'), ss === 'available', ss === 'failed', ss === 'available' ? t('host.statusReady') : (ss === 'failed' ? t('host.statusFailedOptional') : t('host.statusOptional')))}
                    </div>`;
                  })()
                : ''
            }

            ${renderHardwareGuidanceBanner(localHost)}

            ${
              localOp
                ? `
              <div class="host-progress-panel" role="status" aria-live="polite">
                <div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;font-size:11px;font-weight:bold;margin-bottom:4px;">
                  <span>${escapeHtml(localOp.message || '')}</span>
                  <span>${localOp.quantization ? `${escapeHtml(localOp.quantization.toUpperCase())} · ` : ''}${localOpBytes ? `${escapeHtml(localOpBytes)} · ` : ''}${localPct != null ? `${localPct}%` : escapeHtml(t('host.working'))}</span>
                </div>
                <div class="win98-progress">${renderProgressSegments(localPct ?? 20)}</div>
              </div>`
                : ''
            }

            ${
              !localOp && localHost.failureTelemetry
                ? `<details class="host-telemetry-details">
                    <summary>${escapeHtml(t('host.qualFailureSummary', { trigger: localHost.failureTelemetry.triggerCondition || localHost.failureTelemetry.gateTelemetry?.triggerCondition || 'memory guard triggered' }))}</summary>
                    <pre class="host-telemetry-pre">${escapeHtml(JSON.stringify(localHost.failureTelemetry, null, 2))}</pre>
                  </details>`
                : ''
            }
          </div>

          ${
            localSummary && localHost.state !== 'ready'
              ? `
            <div class="win98-inset" style="margin-top:8px;padding:7px 9px;background:var(--bg-surface);font-size:11px;">
              <div><strong>${escapeHtml(t('host.installSummary'))}</strong> ${escapeHtml(
                localSummary.downloadBytesRequired > 0
                  ? t('host.downloadRequired', { size: formatFileSize(localSummary.downloadBytesRequired) })
                  : t('host.weightsCached')
              )}${!localSummary.sufficientDisk ? ` · <strong style="color:#a40000;">${escapeHtml(t('host.insufficientDisk'))}</strong>` : ''}</div>
              ${localSummary.missingComponents?.length ? `<div style="margin-top:3px;"><strong>${escapeHtml(t('host.requiredActions'))}</strong> ${escapeHtml(localSummary.missingComponents.join(' · '))}</div>` : ''}
              ${localSummary.reusableComponents?.length ? `<div style="margin-top:2px;color:var(--text-muted);"><strong>${escapeHtml(t('host.reusedComponents'))}</strong> ${escapeHtml(localSummary.reusableComponents.join(' · '))}</div>` : ''}
            </div>`
              : ''
          }
          ${
            state.hostDiagnosticsOpenId === 'local'
              ? `<pre style="margin:8px 0 0;padding:6px;background:#fff;color:#1b1a26;border:1px solid #999;font-size:10px;max-height:130px;overflow:auto;white-space:pre-wrap;">${escapeHtml(JSON.stringify(localHost.diagnostics || localInsp || {}, null, 2))}</pre>`
              : ''
          }
        </fieldset>

        <fieldset class="win98-group">
          <legend>${escapeHtml(t('host.remoteMacsLegend'))}</legend>
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
            <span style="color:var(--text-muted);font-size:11px;">${escapeHtml(t('host.remoteMacsDesc'))}</span>
            <button type="button" id="show-add-remote-btn" class="win98-btn sm primary">${escapeHtml(state.showAddRemoteForm ? t('host.closeAddForm') : t('host.openAddForm'))}</button>
          </div>

          ${
            remoteHosts.length === 0 && !state.showAddRemoteForm
              ? `<div style="padding:8px 0;color:var(--text-muted);">${escapeHtml(t('host.noRemoteMacs'))}</div>`
              : remoteHosts.map((h) => {
                  const hOp = h.operation?.active ? h.operation : null;
                  const hPct = hOp && typeof hOp.progress === 'number' ? Math.round(hOp.progress * 100) : null;
                  const hSummary = h.inspection?.summary || null;
                  const hNextLbl = translateNextActionLabel(state.interfaceLocale, h.nextStep, RELEASE_VERSION);
                  return `
                <div class="win98-inset" style="padding:8px 9px;margin-bottom:7px;background:var(--bg-surface);">
                  <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:8px;flex-wrap:wrap;">
                    <div style="flex:1;min-width:210px;">
                      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                        <strong>${escapeHtml(h.label)}</strong>
                        <span style="font-size:10.5px;color:var(--text-muted);">(${escapeHtml(h.sshHost || '')})</span>
                        <span class="badge-tag ${hostBadgeClass(h.state)}">${escapeHtml(translateHostState(state.interfaceLocale, h.state, h.stateLabel || 'Offline').toUpperCase())}</span>
                        ${state.selectedHostId === h.id ? `<span class="badge-tag ok">${escapeHtml(t('host.selectedBadge'))}</span>` : ''}
                      </div>
                      <div style="margin-top:3px;font-size:11px;">${escapeHtml(h.explanation || h.reason || '')}</div>
                      ${hSummary?.missingComponents?.length && h.state !== 'ready' ? `<div style="margin-top:2px;font-size:10.5px;color:var(--text-muted);"><strong>${escapeHtml(t('host.requiredActions'))}</strong> ${escapeHtml(hSummary.missingComponents.join(' · '))}</div>` : ''}
                    </div>
                    <div style="display:flex;gap:4px;flex-wrap:wrap;">
                      ${state.selectedHostId !== h.id ? `<button type="button" class="win98-btn sm host-select-btn" data-host-id="${escapeHtml(h.id)}">${escapeHtml(t('host.useHost'))}</button>` : ''}
                      ${
                        hOp
                          ? `<button type="button" class="win98-btn sm host-cancel-op-btn" data-host-id="${escapeHtml(h.id)}">${escapeHtml(t('host.pauseSetup'))}</button>`
                          : (['installation_required', 'update_required', 'failed'].includes(h.state)
                            ? `<button type="button" class="win98-btn sm primary host-provision-btn" data-host-id="${escapeHtml(h.id)}">${escapeHtml(hNextLbl || t('host.setUpRemoteMac'))}</button>`
                            : '')
                      }
                      <button type="button" class="win98-btn sm host-test-btn" data-host-id="${escapeHtml(h.id)}">${escapeHtml(t('host.retry'))}</button>
                      <button type="button" class="win98-btn sm host-diag-btn" data-host-id="${escapeHtml(h.id)}">${escapeHtml(state.hostDiagnosticsOpenId === h.id ? t('host.hideDiagnostics') : t('host.diagnostics'))}</button>
                      <button type="button" class="win98-btn sm host-remove-btn" data-host-id="${escapeHtml(h.id)}">${escapeHtml(t('host.removeHost'))}</button>
                    </div>
                  </div>
                  ${
                    hOp
                      ? `
                    <div style="margin-top:7px;">
                      <div class="win98-progress">${renderProgressSegments(hPct ?? 20)}</div>
                      <div style="display:flex;justify-content:space-between;font-size:10.5px;color:var(--text-muted);margin-top:2px;">
                        <span>${escapeHtml(hOp.message || '')}</span>
                        <span>${hPct != null ? `${hPct}%` : escapeHtml(t('host.working'))}</span>
                      </div>
                    </div>`
                      : ''
                  }
                  ${
                    state.hostDiagnosticsOpenId === h.id
                      ? `<pre style="margin:7px 0 0;padding:6px;background:#fff;color:#1b1a26;border:1px solid #999;font-size:10px;max-height:130px;overflow:auto;white-space:pre-wrap;">${escapeHtml(JSON.stringify(h.diagnostics || h, null, 2))}</pre>`
                      : ''
                  }
                </div>`;
                }).join('')
          }

          ${
            state.showAddRemoteForm
              ? `
            <div class="win98-inset" style="padding:9px 10px;margin-top:8px;background:var(--bg-surface);">
              <div style="font-weight:bold;margin-bottom:6px;">${escapeHtml(t('host.addRemoteHeading'))}</div>
              ${
                state.sshDiscovery.aliases.length > 0
                  ? `<div style="margin-bottom:7px;display:flex;gap:5px;align-items:center;flex-wrap:wrap;font-size:10.5px;">
                      <span style="color:var(--text-muted);">${escapeHtml(t('host.detectedAliases'))}</span>
                      ${state.sshDiscovery.aliases.map((a) => `<button type="button" class="win98-btn sm ssh-alias-chip" data-ssh-alias="${escapeHtml(a)}">${escapeHtml(a)}</button>`).join('')}
                    </div>`
                  : ''
              }
              <form id="remote-prepare-form" style="display:grid;grid-template-columns:1.3fr 1fr 0.8fr 0.6fr auto;gap:6px;align-items:end;">
                <div>
                  <label for="remote-host-input" style="font-size:10.5px;">${escapeHtml(t('host.sshHostLabel'))}</label>
                  <input id="remote-host-input" class="win98-input" placeholder="mac-mini.local" value="${escapeHtml(draft.sshHost)}" required />
                </div>
                <div>
                  <label for="remote-label-input" style="font-size:10.5px;">${escapeHtml(t('host.displayNameLabel'))}</label>
                  <input id="remote-label-input" class="win98-input" placeholder="Mac mini Studio" value="${escapeHtml(draft.label)}" />
                </div>
                <div>
                  <label for="remote-user-input" style="font-size:10.5px;">${escapeHtml(t('host.accountLabel'))}</label>
                  <input id="remote-user-input" class="win98-input" placeholder="auto" value="${escapeHtml(draft.sshUser)}" />
                </div>
                <div>
                  <label for="remote-port-input" style="font-size:10.5px;">${escapeHtml(t('host.portLabel'))}</label>
                  <input id="remote-port-input" class="win98-input" placeholder="22" value="${escapeHtml(draft.sshPort)}" />
                </div>
                <button type="submit" class="win98-btn sm primary" ${draft.checking ? 'disabled' : ''}>${escapeHtml(draft.checking ? t('host.checkingSsh') : t('host.checkSshBtn'))}</button>
              </form>

              ${
                draft.prepared
                  ? `
                <div style="margin-top:8px;padding-top:8px;border-top:1px solid var(--border-dark);">
                  <div><strong>${escapeHtml(t('host.ed25519Fingerprint'))}</strong> <code>${escapeHtml(draft.prepared.fingerprint)}</code>
                    ${draft.prepared.alreadyTrusted ? `<span class="badge-tag ok">${escapeHtml(t('host.trustedBadge'))}</span>` : `<span class="badge-tag warn">${escapeHtml(t('host.confirmIdentityBadge'))}</span>`}
                  </div>
                  <div style="font-size:10.5px;color:var(--text-muted);margin-top:2px;">
                    Target: <code>${escapeHtml(draft.prepared.endpoint.user ? `${draft.prepared.endpoint.user}@` : '')}${escapeHtml(draft.prepared.endpoint.hostname)}:${escapeHtml(String(draft.prepared.endpoint.port))}</code>
                    · Managed directory: <code>~/Library/Application Support/Studio98 Public/backends/${RELEASE_VERSION}</code>
                  </div>
                  ${
                    draft.prepared.pairingPublicKey
                      ? `<div style="margin-top:6px;display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:10.5px;">
                          <span style="color:var(--text-muted);">${escapeHtml(t('host.needKeyAuth'))}</span>
                          <button type="button" id="copy-pairing-key-btn" class="win98-btn sm">${escapeHtml(t('host.copyPublicKey'))}</button>
                        </div>`
                      : ''
                  }
                  <div style="margin-top:8px;display:flex;gap:6px;">
                    <button type="button" id="remote-trust-connect-btn" class="win98-btn sm primary" ${draft.checking ? 'disabled' : ''}>
                      ${escapeHtml(draft.prepared.alreadyTrusted ? t('host.connectInspectBtn') : t('host.trustInspectBtn'))}
                    </button>
                  </div>
                </div>`
                  : ''
              }
              ${draft.error ? `<div style="margin-top:7px;color:#a40000;font-weight:bold;">${escapeHtml(draft.error)}</div>` : ''}
            </div>`
              : ''
          }
        </fieldset>
        ${state.hostModalStatus ? `<div style="margin-top:6px;font-weight:bold;">${escapeHtml(state.hostModalStatus)}</div>` : ''}
      </div>`;
  }

  return `
    <div class="modal-backdrop" id="modal-backdrop" role="dialog" aria-modal="true" aria-label="${escapeHtml(title)}">
      <div class="win98-window ${wide ? 'wide-window' : 'modal-window'}">
        <div class="win98-titlebar">
          <div class="win98-titlebar-left">
            ${renderAppIconSvg(16)}
            <span class="win98-titlebar-title">${escapeHtml(title)}</span>
          </div>
          <div class="win98-titlebar-controls">
            <button type="button" class="win98-ctrl-btn" id="close-modal-btn" title="Close (Esc)">×</button>
          </div>
        </div>
        <div class="modal-body">${body}</div>
      </div>
    </div>
  `;
}

function renderOracleToast() {
  if (!state.oracleMessage) return '';
  return `
    <div class="win98-window oracle-toast" role="status" aria-live="polite">
      <div class="win98-titlebar">
        <span class="win98-titlebar-title">The Oracle • Entry #${String(state.oracleEntryNumber || 1).padStart(3, '0')}</span>
        <button type="button" class="win98-ctrl-btn" id="close-oracle-btn" title="Dismiss (Esc)">×</button>
      </div>
      <div class="oracle-body-row">
        <div class="oracle-portrait-frame">
          <img class="oracle-portrait" src="${GENERATED_ASSETS.oracleBust}" alt="Classical Carrara marble bust" />
        </div>
        <div style="font-style:italic;font-size:12px;line-height:1.45;min-width:0;">
          “${escapeHtml(state.oracleMessage)}”
        </div>
      </div>
    </div>
  `;
}

function activateDesktopAction(action) {
  state.contextMenu = null;
  state.explorerNotice = null;
  if (action === 'focus-studio') {
    state.modal = null;
    if (windowUiState.mode === 'minimized') {
      windowUiState.mode = 'normal';
    }
    syncAdaptiveWindowLayout();
  } else if (action === 'open-audiobooks') {
    state.modal = 'audiobooks';
  } else if (action === 'open-computer') {
    state.modal = 'computer';
  } else if (action === 'open-documents') {
    state.modal = 'documents';
  } else if (action === 'open-readme') {
    state.notepadFileId = 'readme-1998';
    state.modal = 'notepad';
  } else if (action === 'open-media') {
    if (!state.mediaBookId && state.library.length) {
      state.mediaBookId = jobIdentityKey(state.library[0]);
    }
    state.modal = 'media';
  } else if (action === 'open-archives') {
    state.modal = 'archives';
  } else if (action === 'open-dreamscape') {
    state.modal = 'dreamscape';
  } else if (action === 'open-website') {
    state.visitorCount += 1;
    localStorage.setItem('as98_visitors', String(state.visitorCount));
    state.websiteSubpage = 'home';
    state.modal = 'website';
  } else if (action === 'open-recycle') {
    state.modal = 'recycle';
  }
  render();
}

function renderLanguageOnboardingOverlay() {
  if (state.languageSelected) return '';
  const draftLoc = normalizeLocale(state.onboardingLocaleDraft || state.interfaceLocale, 'en');
  const sugName = state.suggestedSystemLocale === 'it' ? 'Italiano (IT)' : 'English (EN)';
  return `
    <div class="lang-onboarding-backdrop" id="language-onboarding-screen" role="dialog" aria-modal="true" aria-label="${escapeHtml(translate(draftLoc, 'onboarding.windowTitle'))}">
      <div class="win98-window modal-window" style="max-width:620px;width:100%;">
        <div class="win98-titlebar">
          <div class="win98-titlebar-left">
            ${renderAppIconSvg(16)}
            <span class="win98-titlebar-title">${escapeHtml(translate(draftLoc, 'onboarding.windowTitle'))}</span>
          </div>
        </div>
        <div class="modal-body" style="font-size:11.5px;line-height:1.45;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:4px;">
            <strong style="font-size:14px;">${escapeHtml(translate(draftLoc, 'onboarding.heading'))}</strong>
            <span class="badge-tag ok">${escapeHtml(translate(draftLoc, 'onboarding.systemSuggested', { langName: sugName }))}</span>
          </div>
          <div style="color:var(--text-muted);margin-bottom:8px;">${escapeHtml(translate(draftLoc, 'onboarding.subheading'))}</div>

          <div class="lang-onboarding-grid" role="radiogroup" aria-label="Interface Language">
            <button type="button" role="radio" aria-checked="${draftLoc === 'it'}" class="lang-choice-card ${draftLoc === 'it' ? 'selected' : ''}" data-onboarding-locale="it">
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <strong style="font-size:13px;">${escapeHtml(translate(draftLoc, 'onboarding.langItTitle'))}</strong>
                ${draftLoc === 'it' ? '<span class="badge-tag ok">IT</span>' : '<span class="badge-tag">IT</span>'}
              </div>
              <div style="font-size:11px;color:var(--text-muted);">${escapeHtml(translate(draftLoc, 'onboarding.langItDesc'))}</div>
            </button>
            <button type="button" role="radio" aria-checked="${draftLoc === 'en'}" class="lang-choice-card ${draftLoc === 'en' ? 'selected' : ''}" data-onboarding-locale="en">
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <strong style="font-size:13px;">${escapeHtml(translate(draftLoc, 'onboarding.langEnTitle'))}</strong>
                ${draftLoc === 'en' ? '<span class="badge-tag ok">EN</span>' : '<span class="badge-tag">EN</span>'}
              </div>
              <div style="font-size:11px;color:var(--text-muted);">${escapeHtml(translate(draftLoc, 'onboarding.langEnDesc'))}</div>
            </button>
          </div>

          ${renderHardwareGuidanceBanner(getSelectedHost())}

          <div style="font-size:10.5px;color:var(--text-muted);margin-top:8px;">
            ${escapeHtml(translate(draftLoc, 'onboarding.independenceNote'))}
          </div>

          <div style="display:flex;justify-content:flex-end;margin-top:10px;">
            <button type="button" id="confirm-initial-locale-btn" class="win98-btn primary">${escapeHtml(translate(draftLoc, 'onboarding.continueBtn'))}</button>
          </div>
        </div>
      </div>
    </div>
  `;
}

const regionPatcher = createRegionPatcher();
let bindAbortController = null;
let appShellRefs = null;
let dreamCanvasRef = null;

const windowUiState = {
  mode: 'normal', // 'normal' | 'maximized' | 'minimized'
  dragOffset: null, // { dx, dy } relative to centered adaptive position
  lastLayout: null,
};
let viewportRafId = null;
let dprMediaQuery = null;

function syncAdaptiveWindowLayout() {
  if (typeof window === 'undefined' || typeof document === 'undefined') return null;
  const vw = document.documentElement?.clientWidth || window.innerWidth || 1280;
  const vh = document.documentElement?.clientHeight || window.innerHeight || 800;
  const layout = computeAdaptiveWindowLayout(vw, vh, {
    mode: windowUiState.mode,
    dragOffset: windowUiState.dragOffset,
  });
  windowUiState.lastLayout = layout;
  applyAdaptiveWindowLayout(document.documentElement, appShellRefs?.mainWindow || null, layout);
  const maxBtn = document.getElementById('main-win-max-btn');
  if (maxBtn) {
    const isMax = windowUiState.mode === 'maximized';
    maxBtn.textContent = isMax ? '❐' : '□';
    maxBtn.setAttribute('aria-pressed', isMax ? 'true' : 'false');
  }
  const restoreBtn = document.getElementById('taskbar-restore-studio-btn');
  if (restoreBtn) {
    restoreBtn.classList.toggle('hidden', windowUiState.mode !== 'minimized');
  }
  return layout;
}

function scheduleAdaptiveWindowLayout() {
  if (typeof window === 'undefined') return;
  if (viewportRafId !== null) return;
  viewportRafId = window.requestAnimationFrame(() => {
    viewportRafId = null;
    syncAdaptiveWindowLayout();
  });
}

function setupViewportWatchers() {
  if (typeof window === 'undefined') return;
  window.addEventListener('resize', scheduleAdaptiveWindowLayout, { passive: true });
  if (typeof ResizeObserver !== 'undefined' && document.documentElement) {
    const ro = new ResizeObserver(scheduleAdaptiveWindowLayout);
    ro.observe(document.documentElement);
  }
  const watchDpr = () => {
    if (dprMediaQuery) {
      dprMediaQuery.removeEventListener?.('change', handleDprChange);
    }
    if (typeof window.matchMedia === 'function') {
      dprMediaQuery = window.matchMedia(`(resolution: ${window.devicePixelRatio || 1}dppx)`);
      dprMediaQuery.addEventListener?.('change', handleDprChange);
    }
  };
  const handleDprChange = () => {
    watchDpr();
    scheduleAdaptiveWindowLayout();
  };
  watchDpr();
  window.__studio98NotifyViewportChange = () => {
    syncAdaptiveWindowLayout();
  };
  window.__studio98GetWindowLayout = () => windowUiState.lastLayout;
}

function ensureAppShell(app) {
  if (appShellRefs && appShellRefs.root === app && app.contains(appShellRefs.mainWindow)) {
    return appShellRefs;
  }
  regionPatcher.reset();
  app.innerHTML = `
    <div data-layer="desktop-icons" style="display:contents;"></div>
    <main class="win98-window main-app-window" aria-label="Audiobook Studio 98">
      <header class="win98-titlebar" data-region="titlebar"></header>
      <nav class="win98-menubar" aria-label="Application menu" data-region="menubar"></nav>
      <div class="hero-banner-wrap" data-region="hero-banner"></div>
      <div class="win98-tabs-bar" role="tablist" data-region="tabs-bar"></div>
      <section class="win98-tab-panel" data-region="tab-panel"></section>
      <footer class="win98-statusbar" data-region="statusbar"></footer>
    </main>
    <div data-layer="conversion-dialog" style="display:contents;"></div>
    <div data-layer="modal" style="display:contents;"></div>
    <div data-layer="onboarding" style="display:contents;"></div>
    <div data-layer="oracle-toast" style="display:contents;"></div>
    <div data-layer="context-menu" style="display:contents;"></div>
    <div class="win98-taskbar" aria-label="Desktop taskbar" data-region="taskbar"></div>
  `;
  appShellRefs = {
    root: app,
    desktopIcons: app.querySelector('[data-layer="desktop-icons"]'),
    mainWindow: app.querySelector('main.main-app-window'),
    titlebar: app.querySelector('[data-region="titlebar"]'),
    menubar: app.querySelector('[data-region="menubar"]'),
    heroBanner: app.querySelector('[data-region="hero-banner"]'),
    tabsBar: app.querySelector('[data-region="tabs-bar"]'),
    tabPanel: app.querySelector('[data-region="tab-panel"]'),
    statusbar: app.querySelector('[data-region="statusbar"]'),
    conversionDialog: app.querySelector('[data-layer="conversion-dialog"]'),
    modal: app.querySelector('[data-layer="modal"]'),
    onboarding: app.querySelector('[data-layer="onboarding"]'),
    oracleToast: app.querySelector('[data-layer="oracle-toast"]'),
    contextMenu: app.querySelector('[data-layer="context-menu"]'),
    taskbar: app.querySelector('[data-region="taskbar"]'),
  };
  return appShellRefs;
}

function render() {
  const activeTheme = THEMES[state.themeId] || THEMES['dream-corporation'];
  const app = document.getElementById('app');
  if (!app) return;
  const shell = ensureAppShell(app);

  const titlebarHtml = `
    <div class="win98-titlebar-left">
      ${renderAppIconSvg(18)}
      <span class="win98-titlebar-title">${escapeHtml(t('shell.windowTitle'))}</span>
    </div>
    <div class="win98-titlebar-controls">
      <button type="button" id="main-win-min-btn" class="win98-ctrl-btn" title="${escapeHtml(t('shell.minimize'))}" aria-label="${escapeHtml(t('shell.minimize'))}">_</button>
      <button type="button" id="main-win-max-btn" class="win98-ctrl-btn" title="${escapeHtml(t('shell.maximize'))}" aria-label="${escapeHtml(t('shell.maximize'))}" aria-pressed="${windowUiState.mode === 'maximized' ? 'true' : 'false'}">${windowUiState.mode === 'maximized' ? '❐' : '□'}</button>
      <button type="button" id="main-win-close-btn" class="win98-ctrl-btn" title="${escapeHtml(t('shell.close'))}" aria-label="${escapeHtml(t('shell.close'))}">×</button>
    </div>
  `;

  const menubarHtml = `
    <div class="win98-menu-items">
      <button type="button" class="win98-menu-btn" id="menu-open-file" title="${escapeHtml(t('menu.fileTip'))}">${escapeHtml(t('menu.file'))}</button>
      <button type="button" class="win98-menu-btn" id="menu-chapters" title="${escapeHtml(t('menu.chaptersTip'))}">${escapeHtml(t('menu.chapters'))}</button>
      <button type="button" class="win98-menu-btn" id="menu-voices" title="${escapeHtml(t('menu.voicesTip'))}">${escapeHtml(t('menu.voices'))}</button>
      <button type="button" class="win98-menu-btn" id="menu-themes" title="${escapeHtml(t('menu.viewTip'))}">${escapeHtml(t('menu.view'))}</button>
      <button type="button" class="win98-menu-btn" id="menu-about" title="${escapeHtml(t('menu.helpTip'))}">${escapeHtml(t('menu.help'))}</button>
    </div>
    <span id="corp-catalog-trigger" class="win98-corp-badge" title="Imaginary Multimedia Corporation — 1998 Hardware Catalog">
      IMC ’98
    </span>
  `;

  const tabsBarHtml = `
    <button type="button" role="tab" aria-selected="${state.activeTab === 'convert'}" class="win98-tab ${state.activeTab === 'convert' ? 'active' : ''}" data-tab="convert">${renderIcon('book', 14)} ${escapeHtml(t('tab.convert'))}</button>
    <button type="button" role="tab" aria-selected="${state.activeTab === 'voices'}" class="win98-tab ${state.activeTab === 'voices' ? 'active' : ''}" data-tab="voices">${renderIcon('disc', 14)} ${escapeHtml(t('tab.voices'))}</button>
    <button type="button" role="tab" aria-selected="${state.activeTab === 'library'}" class="win98-tab ${state.activeTab === 'library' ? 'active' : ''}" data-tab="library">${renderIcon('disc', 14)} ${escapeHtml(t('tab.library', { count: state.library.length }))}</button>
    <button type="button" role="tab" aria-selected="${state.activeTab === 'display'}" class="win98-tab ${state.activeTab === 'display' ? 'active' : ''}" data-tab="display">${renderIcon('palette', 14)} ${escapeHtml(t('tab.display'))}</button>
  `;

  const statusbarHtml = `
    <div class="win98-status-cell grow" id="statusbar-health-cell" style="cursor:${state.health.connected ? 'default' : 'pointer'};">
      ${renderHostStatusText()}
    </div>
    <div class="win98-status-cell" title="${escapeHtml(t('status.activeThemeTip'))}">${activeTheme.name}</div>
    <div class="win98-status-cell" title="Luca Alberti Edition" style="cursor:pointer;" id="statusbar-edition-btn">
      ${renderMonogramSvg(13)}
      <span>Luca Alberti Edition</span>
    </div>
  `;

  const taskbarHtml = `
    <div class="taskbar-left">
      <button type="button" id="taskbar-about-btn" class="win98-btn start-btn">
        ${renderAppIconSvg(14)}
        <span>Studio 98</span>
      </button>
      <button type="button" id="taskbar-restore-studio-btn" class="win98-btn sm primary ${windowUiState.mode === 'minimized' ? '' : 'hidden'}">${renderAppIconSvg(12)} Audiobook Studio 98</button>
      <button type="button" id="taskbar-audiobooks-btn" class="win98-btn sm">${escapeHtml(t('taskbar.myAudiobooks'))}</button>
      <button type="button" id="taskbar-voices-btn" class="win98-btn sm">${escapeHtml(t('taskbar.voiceLibrary'))}</button>
      <button type="button" id="taskbar-docs-btn" class="win98-btn sm">${escapeHtml(t('taskbar.documents'))}</button>
      <span style="color:var(--text-muted);margin-left:4px;">${SLOGANS[0]}</span>
    </div>
    <div class="taskbar-tray">
      <div class="taskbar-lang-switcher" id="taskbar-locale-switcher" role="group" aria-label="${escapeHtml(t('taskbar.langSwitcherLabel'))}" title="${escapeHtml(t('taskbar.langSwitcherLabel'))}">
        <button type="button" class="taskbar-lang-btn ${state.interfaceLocale === 'it' ? 'active' : ''}" data-set-locale="it" aria-pressed="${state.interfaceLocale === 'it'}">IT</button>
        <button type="button" class="taskbar-lang-btn ${state.interfaceLocale === 'en' ? 'active' : ''}" data-set-locale="en" aria-pressed="${state.interfaceLocale === 'en'}">EN</button>
      </div>
      <span class="taskbar-tray-pill" id="tray-computer-btn" title="${escapeHtml(t('taskbar.computerTip'))}">
        <span class="status-dot ${state.health.controllerConnected && getSelectedHost().state === 'ready' ? '' : 'err'}"></span>
        <span>${!state.health.controllerConnected ? escapeHtml(t('taskbar.offline')) : (getSelectedHost().state === 'ready' ? escapeHtml(t('taskbar.mlxReady')) : escapeHtml(translateHostState(state.interfaceLocale, getSelectedHost().state, getSelectedHost().stateLabel || t('taskbar.setup')).toUpperCase()))}</span>
      </span>
      <div class="taskbar-clock" id="taskbar-clock">19:98</div>
    </div>
  `;

  const modalViewKey = `${state.modal || ''}|${state.modal === 'notepad' ? state.notepadFileId : ''}|${state.modal === 'website' ? state.websiteSubpage : ''}`;
  const jobViewKey = `${state.jobOpen ? 'open' : 'closed'}|${state.activeJobId || ''}`;

  const changes = [
    regionPatcher.patch('desktop-icons', shell.desktopIcons, renderDesktopIconsRail()),
    regionPatcher.patch('titlebar', shell.titlebar, titlebarHtml),
    regionPatcher.patch('menubar', shell.menubar, menubarHtml),
    regionPatcher.patch('hero-banner', shell.heroBanner, renderBannerSvg()),
    regionPatcher.patch('tabs-bar', shell.tabsBar, tabsBarHtml),
    regionPatcher.patch('tab-panel', shell.tabPanel, renderMainTabContent(), {
      viewKey: state.activeTab,
      resetScrollOnViewChange: true,
    }),
    regionPatcher.patch('statusbar', shell.statusbar, statusbarHtml),
    regionPatcher.patch('conversion-dialog', shell.conversionDialog, renderConversionDialog(), {
      viewKey: jobViewKey,
      resetScrollOnViewChange: true,
    }),
    regionPatcher.patch('modal', shell.modal, renderActiveModal(), {
      viewKey: modalViewKey,
      resetScrollOnViewChange: true,
    }),
    regionPatcher.patch('onboarding', shell.onboarding, renderLanguageOnboardingOverlay(), {
      viewKey: state.languageSelected ? 'done' : 'open',
    }),
    regionPatcher.patch('oracle-toast', shell.oracleToast, renderOracleToast()),
    regionPatcher.patch('context-menu', shell.contextMenu, renderContextMenu()),
    regionPatcher.patch('taskbar', shell.taskbar, taskbarHtml),
  ];

  const anyChanged = changes.some((c) => c.changed);
  const modalChanged = changes[8].changed;

  if (anyChanged) {
    bindEvents();
    updateClock();
  }
  syncAdaptiveWindowLayout();

  if (state.modal === 'media' && modalChanged) {
    const canvas = document.getElementById('physical-media-canvas');
    const book = state.mediaBookId
      ? (state.library.find((b) => jobIdentityKey(b) === state.mediaBookId) || null)
      : null;
    const editions = getMediaEditions(state.mediaFormat);
    const activeEditionId = state.mediaEditionsByFormat[state.mediaFormat] || editions[0].id;
    if (canvas && book) renderPhysicalMediaCanvas(canvas, book, state.mediaFormat, activeEditionId);
  }

  const dreamActive = (state.jobOpen && state.dreamModeOpen) || state.modal === 'dreamscape';
  if (dreamActive) {
    const canvas = document.getElementById('dream-canvas');
    if (canvas) {
      if (!dreamRenderer || dreamCanvasRef !== canvas) {
        if (dreamRenderer) dreamRenderer.stop();
        dreamRenderer = new DreamModeRenderer(canvas);
        dreamCanvasRef = canvas;
        dreamRenderer.start();
      }
      dreamRenderer.setScene(state.dreamScene);
      dreamRenderer.setProgress(state.modal === 'dreamscape' ? 50 : state.jobProgress);
      dreamRenderer.setReduceMotion(state.reduceMotion);
    }
  } else if (dreamRenderer) {
    dreamRenderer.stop();
    dreamRenderer = null;
    dreamCanvasRef = null;
  }
}

function bindEvents() {
  bindAbortController?.abort();
  bindAbortController = new AbortController();
  const bindSignal = bindAbortController.signal;

  document.getElementById('chapter-profile-select')?.addEventListener('change', (e) => {
    applySelectionProfile(e.target.value);
    render();
  }, { signal: bindSignal });
  document.getElementById('restore-recommended-chapters-btn')?.addEventListener('click', () => {
    if (hasManualChapterEdits()) {
      state.chapterModal = { kind: 'confirm_restore' };
      render();
    } else {
      applySelectionProfile('recommended');
      render();
    }
  }, { signal: bindSignal });
  document.querySelectorAll('[data-chapter-edit]').forEach((input) => {
    input.addEventListener('change', () => {
      const id = input.dataset.chapterEdit;
      state.chapterEditSelected = state.chapterEditSelected.filter((x) => x !== id);
      if (input.checked) state.chapterEditSelected.push(id);
      render();
    }, { signal: bindSignal });
  });
  document.querySelectorAll('[data-chapter-expand]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const item = state.chapterPlan?.find((c) => c.id === btn.dataset.chapterExpand);
      if (item) {
        item.expanded = !item.expanded;
        render();
      }
    }, { signal: bindSignal });
  });
  document.querySelectorAll('[data-chapter-include]').forEach((input) => {
    input.addEventListener('change', () => {
      const item = state.chapterPlan?.find((c) => c.id === input.dataset.chapterInclude);
      if (item) {
        pushChapterUndo();
        item.included = input.checked;
        syncChapterSelectionFromPlan();
      }
      render();
    }, { signal: bindSignal });
  });
  document.querySelectorAll('[data-chapter-title]').forEach((input) => {
    input.addEventListener('change', () => {
      const item = state.chapterPlan?.find((c) => c.id === input.dataset.chapterTitle);
      const title = input.value.trim();
      if (item && title && title !== item.title) {
        pushChapterUndo();
        item.title = title;
        syncChapterSelectionFromPlan();
      }
    }, { signal: bindSignal });
  });
  document.getElementById('editor-merge-btn')?.addEventListener('click', () => {
    if (!consecutiveEditSelection()) return;
    const indices = state.chapterEditSelected.map((id) => state.chapterPlan.findIndex((c) => c.id === id)).sort((a, b) => a - b);
    const first = state.chapterPlan[indices[0]];
    state.chapterModal = { kind: 'merge', ids: indices.map((i) => state.chapterPlan[i].id), title: first.title };
    render();
  }, { signal: bindSignal });
  document.getElementById('editor-unmerge-btn')?.addEventListener('click', () => {
    if (state.chapterEditSelected.length !== 1) return;
    const idx = state.chapterPlan.findIndex((c) => c.id === state.chapterEditSelected[0]);
    const item = state.chapterPlan[idx];
    if (!item || item.sources.length <= 1) return;
    pushChapterUndo();
    const restored = item.sources.map((s, k) => ({
      id: `${item.id}-u${k}`,
      title: s.title,
      included: item.included,
      expanded: false,
      sources: [s],
    }));
    state.chapterPlan.splice(idx, 1, ...restored);
    state.chapterEditSelected = [];
    syncChapterSelectionFromPlan();
    render();
  }, { signal: bindSignal });
  document.getElementById('editor-preview-btn')?.addEventListener('click', async () => {
    if (state.chapterEditSelected.length !== 1 || !state.bookAnalysis?.jobId) return;
    const item = state.chapterPlan.find((c) => c.id === state.chapterEditSelected[0]);
    if (!item) return;
    try {
      const parts = await Promise.all(item.sources.map((s) => backend.fetchSectionText(state.bookAnalysis.jobId, s.section, undefined, { hostId: state.bookAnalysis.hostId || state.selectedHostId })));
      const text = parts.map((p, k) => p.text.slice(item.sources[k].start, item.sources[k].end ?? p.text.length)).join('\n\n');
      state.chapterModal = { kind: 'preview', title: item.title, text, words: text.split(/\s+/).filter(Boolean).length, characters: text.length };
      render();
    } catch (err) {
      state.analysisError = err.message || 'Unable to load preview text.';
      render();
    }
  }, { signal: bindSignal });
  document.getElementById('editor-split-btn')?.addEventListener('click', async () => {
    if (state.chapterEditSelected.length !== 1 || !state.bookAnalysis?.jobId) return;
    const item = state.chapterPlan.find((c) => c.id === state.chapterEditSelected[0]);
    if (!item || item.sources.length !== 1) return;
    const src = item.sources[0];
    try {
      const data = await backend.fetchSectionText(state.bookAnalysis.jobId, src.section, undefined, { hostId: state.bookAnalysis.hostId || state.selectedHostId });
      const minOff = src.start;
      const maxOff = src.end ?? data.text.length;
      const boundaries = (data.splitBoundaries || []).filter((b) => b.offset > minOff && b.offset < maxOff);
      state.chapterModal = {
        kind: 'split', id: item.id, title: item.title, text: data.text,
        boundaries, selectedOffset: boundaries[0]?.offset || 0,
      };
      render();
    } catch (err) {
      state.analysisError = err.message || 'Unable to load split boundaries.';
      render();
    }
  }, { signal: bindSignal });
  document.getElementById('editor-undo-btn')?.addEventListener('click', () => {
    if (!state.chapterUndoStack.length) return;
    state.chapterRedoStack.push(JSON.stringify({ plan: state.chapterPlan, profile: state.chapterSelection.profile }));
    const prev = JSON.parse(state.chapterUndoStack.pop());
    state.chapterPlan = prev.plan;
    state.chapterSelection.profile = prev.profile;
    state.chapterEditSelected = [];
    syncChapterSelectionFromPlan();
    render();
  }, { signal: bindSignal });
  document.getElementById('editor-redo-btn')?.addEventListener('click', () => {
    if (!state.chapterRedoStack.length) return;
    state.chapterUndoStack.push(JSON.stringify({ plan: state.chapterPlan, profile: state.chapterSelection.profile }));
    const next = JSON.parse(state.chapterRedoStack.pop());
    state.chapterPlan = next.plan;
    state.chapterSelection.profile = next.profile;
    state.chapterEditSelected = [];
    syncChapterSelectionFromPlan();
    render();
  }, { signal: bindSignal });
  document.getElementById('modal-cancel-btn')?.addEventListener('click', () => {
    state.chapterModal = null;
    render();
  }, { signal: bindSignal });
  document.getElementById('modal-confirm-restore-btn')?.addEventListener('click', () => {
    state.chapterModal = null;
    applySelectionProfile('recommended');
    render();
  }, { signal: bindSignal });
  document.getElementById('modal-confirm-merge-btn')?.addEventListener('click', () => {
    const m = state.chapterModal;
    if (!m || m.kind !== 'merge') return;
    const customTitle = document.getElementById('merge-title-input')?.value.trim() || m.title;
    const indices = m.ids.map((id) => state.chapterPlan.findIndex((c) => c.id === id)).filter((i) => i >= 0).sort((a, b) => a - b);
    if (indices.length < 2) return;
    pushChapterUndo();
    const mergedSources = indices.flatMap((i) => state.chapterPlan[i].sources);
    const mergedItem = {
      id: `merged-${Date.now()}`,
      title: customTitle,
      included: indices.some((i) => state.chapterPlan[i].included),
      expanded: true,
      sources: mergedSources,
    };
    state.chapterPlan.splice(indices[0], indices.length, mergedItem);
    state.chapterEditSelected = [mergedItem.id];
    state.chapterModal = null;
    syncChapterSelectionFromPlan();
    render();
  }, { signal: bindSignal });
  document.getElementById('modal-confirm-split-btn')?.addEventListener('click', () => {
    const m = state.chapterModal;
    if (!m || m.kind !== 'split') return;
    const offset = Number(document.getElementById('split-boundary-select')?.value);
    const idx = state.chapterPlan.findIndex((c) => c.id === m.id);
    const item = state.chapterPlan[idx];
    if (!item || item.sources.length !== 1 || !Number.isFinite(offset)) return;
    const src = item.sources[0];
    const maxOff = src.end ?? m.text.length;
    if (offset <= src.start || offset >= maxOff) return;
    pushChapterUndo();
    const w1 = m.text.slice(src.start, offset).split(/\s+/).filter(Boolean).length;
    const w2 = m.text.slice(offset, maxOff).split(/\s+/).filter(Boolean).length;
    const first = {
      id: `${item.id}-a`, title: `${item.title} (Part 1)`, included: item.included, expanded: false,
      sources: [{ ...src, end: offset, words: w1, title: `${item.title} (Part 1)` }],
    };
    const second = {
      id: `${item.id}-b`, title: `${item.title} (Part 2)`, included: item.included, expanded: false,
      sources: [{ ...src, start: offset, end: maxOff, words: w2, title: `${item.title} (Part 2)` }],
    };
    state.chapterPlan.splice(idx, 1, first, second);
    state.chapterEditSelected = [];
    state.chapterModal = null;
    syncChapterSelectionFromPlan();
    render();
  }, { signal: bindSignal });
  // Desktop Icons: single-click select, double-click open, keyboard arrows + Enter, right-click menu
  const iconBtns = Array.from(document.querySelectorAll('.desktop-icon-btn'));
  iconBtns.forEach((btn, idx) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      state.contextMenu = null;
      state.selectedDesktopIcon = btn.dataset.iconId;
      render();
      document.querySelector(`.desktop-icon-btn[data-icon-id="${state.selectedDesktopIcon}"]`)?.focus({ preventScroll: true });
    }, { signal: bindSignal });
    btn.addEventListener('dblclick', (e) => {
      e.stopPropagation();
      activateDesktopAction(btn.dataset.action);
    }, { signal: bindSignal });
    btn.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        activateDesktopAction(btn.dataset.action);
      } else if (e.key === 'ArrowDown' || e.key === 'ArrowRight') {
        e.preventDefault();
        const next = iconBtns[(idx + 1) % iconBtns.length];
        state.selectedDesktopIcon = next.dataset.iconId;
        render();
        document.querySelector(`.desktop-icon-btn[data-icon-id="${state.selectedDesktopIcon}"]`)?.focus({ preventScroll: true });
      } else if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') {
        e.preventDefault();
        const prev = iconBtns[(idx - 1 + iconBtns.length) % iconBtns.length];
        state.selectedDesktopIcon = prev.dataset.iconId;
        render();
        document.querySelector(`.desktop-icon-btn[data-icon-id="${state.selectedDesktopIcon}"]`)?.focus({ preventScroll: true });
      }
    }, { signal: bindSignal });
    btn.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      e.stopPropagation();
      state.selectedDesktopIcon = btn.dataset.iconId;
      state.contextMenu = { x: e.clientX, y: e.clientY, type: 'icon', iconId: btn.dataset.iconId };
      render();
    }, { signal: bindSignal });
  });

  // Desktop background right-click & dismiss context menu
  const appEl = document.getElementById('app');
  if (appEl) {
    appEl.oncontextmenu = (e) => {
      if (e.target === appEl) {
        e.preventDefault();
        state.contextMenu = { x: e.clientX, y: e.clientY, type: 'desktop' };
        render();
      }
    };
    appEl.onclick = (e) => {
      if (state.contextMenu && !e.target.closest('.win98-context-menu')) {
        state.contextMenu = null;
        render();
      }
    };
  }

  // Context menu item clicks
  document.querySelectorAll('.win98-ctx-item').forEach((item) => {
    item.addEventListener('click', (e) => {
      e.stopPropagation();
      const act = item.dataset.ctx;
      state.contextMenu = null;
      if (act === 'open-icon') {
        const icon = DESKTOP_ICONS.find((i) => i.id === item.dataset.iconId);
        if (icon) activateDesktopAction(icon.action);
      } else if (act === 'toggle-hidden') {
        state.showHiddenFiles = !state.showHiddenFiles;
        localStorage.setItem('as98_show_hidden', state.showHiddenFiles ? '1' : '0');
        render();
      } else if (act === 'open-wallpaper') {
        state.modal = null;
        state.activeTab = 'display';
        render();
      } else if (act === 'open-computer') {
        state.modal = 'computer';
        render();
      } else if (act === 'open-about') {
        state.modal = 'about';
        render();
      } else {
        render();
      }
    }, { signal: bindSignal });
  });

  // Tabs
  document.querySelectorAll('.win98-tab').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.activeTab = btn.dataset.tab;
      render();
    }, { signal: bindSignal });
  });

  // Interface language onboarding, taskbar IT/EN switcher, and Voice Library controls
  document.querySelectorAll('[data-onboarding-locale]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const next = normalizeLocale(btn.dataset.onboardingLocale, 'en');
      state.onboardingLocaleDraft = next;
      state.interfaceLocale = next;
      render();
    }, { signal: bindSignal });
  });
  document.getElementById('confirm-initial-locale-btn')?.addEventListener('click', () => {
    setInterfaceLocale(state.onboardingLocaleDraft || state.interfaceLocale, { confirmOnboarding: true, persistBackend: true });
  }, { signal: bindSignal });
  document.querySelectorAll('[data-set-locale]').forEach((btn) => {
    btn.addEventListener('click', () => {
      setInterfaceLocale(btn.dataset.setLocale, { confirmOnboarding: true, persistBackend: true });
    }, { signal: bindSignal });
  });
  document.getElementById('menu-voices')?.addEventListener('click', () => {
    state.modal = null;
    state.activeTab = 'voices';
    render();
  }, { signal: bindSignal });
  document.getElementById('taskbar-voices-btn')?.addEventListener('click', () => {
    state.modal = null;
    state.activeTab = 'voices';
    render();
  }, { signal: bindSignal });
  document.getElementById('open-voice-library-inline-btn')?.addEventListener('click', () => {
    state.voiceLibrary.activeKey = `${state.language}_${state.narrator}`;
    state.voiceLibrary.passageLang = state.language;
    state.activeTab = 'voices';
    render();
  }, { signal: bindSignal });
  document.querySelectorAll('.voice-lib-play-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      toggleVoiceLibraryDemo(btn.dataset.voiceLang, btn.dataset.voiceId);
    }, { signal: bindSignal });
  });
  document.getElementById('voice-lib-deck-toggle-btn')?.addEventListener('click', (e) => {
    const btn = e.currentTarget;
    toggleVoiceLibraryDemo(btn.dataset.voiceLang, btn.dataset.voiceId);
  }, { signal: bindSignal });
  document.getElementById('voice-lib-seek-slider')?.addEventListener('input', (e) => {
    const sec = Number(e.currentTarget.value);
    state.voiceLibrary.currentTime = sec;
    if (voiceLibraryAudio && Number.isFinite(sec)) {
      try {
        voiceLibraryAudio.currentTime = sec;
      } catch {
        // ignore seek before metadata load
      }
    }
    const readout = document.getElementById('voice-lib-time-readout');
    if (readout) {
      readout.textContent = `${formatMmSs(sec)} / ${formatMmSs(state.voiceLibrary.duration)}`;
    }
  }, { signal: bindSignal });
  document.querySelectorAll('.voice-lib-use-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const nextLang = btn.dataset.voiceLang === 'en' ? 'en' : 'it';
      const nextId = btn.dataset.voiceId;
      if (state.language !== nextLang) {
        state.language = nextLang;
        if (state.selectedFile && getSelectedHost().state === 'ready') {
          state.narrator = nextId;
          analyzeBook();
          return;
        }
        invalidateAnalysis();
      }
      state.narrator = nextId;
      render();
    }, { signal: bindSignal });
  });
  document.querySelectorAll('.voice-passage-lang-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.voiceLibrary.passageLang = btn.dataset.passageLang === 'en' ? 'en' : 'it';
      render();
    }, { signal: bindSignal });
  });

  // Main Win98 window controls (minimize, maximize/restore, close-to-taskbar, and titlebar drag)
  const toggleMaximizeMainWindow = () => {
    windowUiState.mode = windowUiState.mode === 'maximized' ? 'normal' : 'maximized';
    syncAdaptiveWindowLayout();
  };
  document.getElementById('main-win-min-btn')?.addEventListener('click', (e) => {
    e.stopPropagation();
    windowUiState.mode = 'minimized';
    syncAdaptiveWindowLayout();
  }, { signal: bindSignal });
  document.getElementById('main-win-max-btn')?.addEventListener('click', (e) => {
    e.stopPropagation();
    toggleMaximizeMainWindow();
  }, { signal: bindSignal });
  document.getElementById('main-win-close-btn')?.addEventListener('click', (e) => {
    e.stopPropagation();
    windowUiState.mode = 'minimized';
    syncAdaptiveWindowLayout();
  }, { signal: bindSignal });
  document.getElementById('taskbar-restore-studio-btn')?.addEventListener('click', () => {
    windowUiState.mode = 'normal';
    syncAdaptiveWindowLayout();
  }, { signal: bindSignal });

  const mainTitlebar = appShellRefs?.titlebar;
  if (mainTitlebar) {
    mainTitlebar.addEventListener('dblclick', (e) => {
      if (e.target.closest('.win98-titlebar-controls')) return;
      toggleMaximizeMainWindow();
    }, { signal: bindSignal });

    mainTitlebar.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      if (e.target.closest('.win98-titlebar-controls')) return;
      if (windowUiState.mode !== 'normal') return;
      const winEl = appShellRefs?.mainWindow;
      const startLayout = windowUiState.lastLayout || syncAdaptiveWindowLayout();
      if (!winEl || !startLayout) return;

      const baseLayout = computeAdaptiveWindowLayout(startLayout.viewportWidth, startLayout.viewportHeight, {
        mode: 'normal',
        dragOffset: null,
      });
      const startLeft = startLayout.left;
      const startTop = startLayout.top;
      const startX = e.clientX;
      const startY = e.clientY;

      winEl.classList.add('is-dragging');
      mainTitlebar.setPointerCapture?.(e.pointerId);

      const onMove = (mv) => {
        const nextLeft = startLeft + (mv.clientX - startX);
        const nextTop = startTop + (mv.clientY - startY);
        windowUiState.dragOffset = {
          dx: nextLeft - baseLayout.left,
          dy: nextTop - baseLayout.top,
        };
        syncAdaptiveWindowLayout();
      };
      const onUp = () => {
        winEl.classList.remove('is-dragging');
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        window.removeEventListener('pointercancel', onUp);
      };
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
      window.addEventListener('pointercancel', onUp);
    }, { signal: bindSignal });
  }

  // Menu bar & taskbar
  document.getElementById('menu-open-file')?.addEventListener('click', () => {
    state.activeTab = 'convert';
    render();
    document.getElementById('book-file-input')?.click();
  }, { signal: bindSignal });
  document.getElementById('menu-chapters')?.addEventListener('click', () => {
    if (!state.bookLoaded) return;
    state.modal = 'chapters';
    render();
  }, { signal: bindSignal });
  document.getElementById('menu-themes')?.addEventListener('click', () => {
    state.activeTab = 'display';
    render();
  }, { signal: bindSignal });
  const openAbout = () => {
    state.modal = 'about';
    render();
  };
  document.getElementById('menu-about')?.addEventListener('click', openAbout, { signal: bindSignal });
  document.getElementById('taskbar-about-btn')?.addEventListener('click', openAbout, { signal: bindSignal });
  document.getElementById('statusbar-edition-btn')?.addEventListener('click', openAbout, { signal: bindSignal });
  document.getElementById('desktop-la-emblem')?.addEventListener('click', openAbout, { signal: bindSignal });
  document.getElementById('taskbar-audiobooks-btn')?.addEventListener('click', () => activateDesktopAction('open-audiobooks'), { signal: bindSignal });
  document.getElementById('taskbar-docs-btn')?.addEventListener('click', () => activateDesktopAction('open-documents'), { signal: bindSignal });
  document.getElementById('tray-computer-btn')?.addEventListener('click', () => activateDesktopAction('open-computer'), { signal: bindSignal });
  document.getElementById('open-explorer-from-tab')?.addEventListener('click', () => activateDesktopAction('open-audiobooks'), { signal: bindSignal });

  document.getElementById('statusbar-health-cell')?.addEventListener('click', async () => {
    if (!state.health.connected) {
      state.health = await backend.checkHealth();
      render();
    }
  }, { signal: bindSignal });

  // Secret 7 — Product Catalog 1998
  document.getElementById('corp-catalog-trigger')?.addEventListener('click', () => {
    state.modal = 'catalog';
    render();
  }, { signal: bindSignal });

  // Secret 4 — The Oracle (deterministic session-seeded shuffle, no repeats in cycle)
  document.getElementById('oracle-bust-trigger')?.addEventListener('click', () => {
    const draw = oracleDeck.next();
    state.oracleMessage = draw.message;
    state.oracleEntryNumber = draw.entryNumber;
    render();
  }, { signal: bindSignal });
  document.getElementById('close-oracle-btn')?.addEventListener('click', () => {
    state.oracleMessage = null;
    render();
  }, { signal: bindSignal });

  // Convert tab controls
  const dropzone = document.getElementById('book-dropzone');
  const fileInput = document.getElementById('book-file-input');
  if (dropzone && fileInput) {
    dropzone.addEventListener('click', () => fileInput.click(), { signal: bindSignal });
    dropzone.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        fileInput.click();
      }
    }, { signal: bindSignal });
    dropzone.addEventListener('dragover', (e) => {
      e.preventDefault();
      dropzone.classList.add('drag-over');
    }, { signal: bindSignal });
    dropzone.addEventListener('dragleave', () => dropzone.classList.remove('drag-over'), { signal: bindSignal });
    dropzone.addEventListener('drop', (e) => {
      e.preventDefault();
      dropzone.classList.remove('drag-over');
      const file = e.dataTransfer?.files?.[0];
      if (file) handleFileSelected(file);
    }, { signal: bindSignal });
    fileInput.addEventListener('change', (e) => {
      const file = e.target.files?.[0];
      if (file) handleFileSelected(file);
    }, { signal: bindSignal });
  }
  document.getElementById('browse-book-btn')?.addEventListener('click', () => fileInput?.click(), { signal: bindSignal });
  document.getElementById('clear-book-btn')?.addEventListener('click', () => {
    invalidateAnalysis();
    state.metadataOverrides = {};
    state.bookLoaded = false;
    state.selectedFile = null;
    state.bookTitle = '';
    state.bookAuthor = '';
    render();
  }, { signal: bindSignal });
  document.getElementById('retry-analysis-btn')?.addEventListener('click', () => analyzeBook(), { signal: bindSignal });
  document.getElementById('inspect-chapters-btn')?.addEventListener('click', () => {
    state.modal = 'chapters';
    render();
  }, { signal: bindSignal });

  for (const [field, inputId, stateKey] of [
    ['title', 'book-title-input', 'bookTitle'],
    ['author', 'book-author-input', 'bookAuthor'],
  ]) {
    document.getElementById(inputId)?.addEventListener('change', (event) => {
      const value = event.target.value.trim();
      if (state.selectedFile && value !== state[stateKey]) {
        state.metadataOverrides[field] = value;
        if (getSelectedHost().state === 'ready') {
          analyzeBook();
        } else {
          state[stateKey] = value;
          render();
        }
      }
    }, { signal: bindSignal });
  }

  // Language cards
  document.querySelectorAll('.lang-card').forEach((btn) => {
    btn.addEventListener('click', () => {
      changeLanguage(btn.dataset.lang);
    }, { signal: bindSignal });
    btn.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
        e.preventDefault();
        changeLanguage(state.language === 'it' ? 'en' : 'it');
        document.querySelector(`.lang-card[data-lang="${state.language}"]`)?.focus({ preventScroll: true });
      }
    }, { signal: bindSignal });
  });

  const selectProcessingHost = async (nextHost) => {
    if (nextHost === '__add_remote__') {
      await openHostsModal({ addRemote: true });
      return;
    }
    const gen = (state._hostSelectionGen = (state._hostSelectionGen || 0) + 1);
    state.selectedHostId = nextHost;
    state.remoteNarrators = null;
    const priorChain = state._hostSelectWriteChain || Promise.resolve();
    const run = async () => {
      if ((state._hostSelectionGen || 0) !== gen) return;
      try {
        const res = await backend.selectHost(nextHost);
        if ((state._hostSelectionGen || 0) !== gen) return;
        const health = await backend.checkHealth();
        if ((state._hostSelectionGen || 0) !== gen) return;
        let narrators = null;
        if (health.ready) {
          narrators = await backend.fetchNarrators();
          if ((state._hostSelectionGen || 0) !== gen) return;
        }
        if (res?.hosts) {
          state.hosts = res.hosts;
          state.selectedHostId = res.selectedHostId || nextHost;
        }
        state.health = health;
        state.remoteNarrators = narrators;
      } catch (err) {
        if ((state._hostSelectionGen || 0) !== gen) return;
        state.hostModalStatus = err.message;
      }
      ensureHostOperationPoller();
      const sel = getSelectedHost();
      if (state.selectedFile && (sel.readyForConversion || sel.state === 'ready')) {
        analyzeBook();
      } else {
        render();
      }
    };
    const next = priorChain.then(run, run);
    state._hostSelectWriteChain = next.then(() => undefined, () => undefined);
    return next;
  };

  const triggerHostProvision = async (hostId) => {
    state.hostModalStatus = `Starting setup on ${hostId === 'local' ? 'This Mac' : hostId}…`;
    render();
    try {
      const res = await backend.provisionHost(hostId);
      if (res?.hosts) state.hosts = res.hosts;
      state.health = await backend.checkHealth();
      state.hostModalStatus = res?.operation?.message || 'Setup started.';
      ensureHostOperationPoller();
    } catch (err) {
      state.hostModalStatus = err.message;
    }
    render();
  };

  const handleRunQualification = async () => {
    state.hostModalStatus = 'Starting 3-stage sequential Voxtral + ASR hardware qualification…';
    render();
    try {
      const res = await backend.qualifyLocalHost({ asyncRun: true });
      if (res?.hosts) state.hosts = res.hosts;
      state.health = await backend.checkHealth();
      state.hostModalStatus = res?.operation?.message || res?.qualification?.reason || 'Hardware qualification running…';
      ensureHostOperationPoller();
    } catch (err) {
      state.hostModalStatus = err.message;
    }
    render();
  };

  const handleRetrySamples = async () => {
    state.hostModalStatus = 'Regenerating optional Italian and English voice samples…';
    render();
    try {
      const res = await backend.generateLocalSamples();
      if (res?.hosts) state.hosts = res.hosts;
      state.health = await backend.checkHealth();
      state.hostModalStatus = res?.operation?.message || 'Generating optional voice samples…';
      ensureHostOperationPoller();
    } catch (err) {
      state.hostModalStatus = err.message;
    }
    render();
  };

  const handleOpenEnableLowMemory4Bit = () => {
    state.hostActionError = null;
    state.confirm4BitReturnModal = state.modal === 'hosts' ? 'hosts' : null;
    state.modal = 'confirm-4bit';
    render();
  };

  const handleConfirmEnableLowMemory4Bit = async () => {
    state.hostActionError = null;
    state.modal = state.confirm4BitReturnModal;
    state.confirm4BitReturnModal = null;
    state.hostModalStatus = 'Enabling Low-Memory 4-bit model (~2.37 GiB) and starting guarded 4-bit qualification…';
    render();
    try {
      const res = await backend.enableLowMemory4BitProfile('4bit');
      if (res?.hosts) state.hosts = res.hosts;
      state.health = await backend.checkHealth();
      state.hostModalStatus = res?.operation?.message || 'Downloading Low-Memory 4-bit model…';
      ensureHostOperationPoller();
    } catch (err) {
      state.hostActionError = err.message || 'Failed to start Low-Memory 4-bit provisioning.';
      state.hostModalStatus = state.hostActionError;
    }
    render();
  };

  const handleRefreshInterface = async () => {
    if (window.__STUDIO98_NATIVE__?.invoke) {
      await window.__STUDIO98_NATIVE__.invoke('refreshInterface');
    } else {
      window.location.reload();
    }
  };

  document.getElementById('host-select')?.addEventListener('change', (e) => {
    void selectProcessingHost(e.currentTarget.value);
  }, { signal: bindSignal });

  document.getElementById('switch-remote-host-btn')?.addEventListener('click', (e) => {
    const target = e.currentTarget.dataset.hostId;
    if (target) void selectProcessingHost(target);
  }, { signal: bindSignal });

  document.getElementById('open-hosts-modal-btn')?.addEventListener('click', () => {
    void openHostsModal({ addRemote: false });
  }, { signal: bindSignal });

  document.getElementById('add-remote-quick-btn')?.addEventListener('click', () => {
    void openHostsModal({ addRemote: true });
  }, { signal: bindSignal });

  document.getElementById('toggle-inline-diag-btn')?.addEventListener('click', () => {
    state.inlineDiagnosticsOpen = !state.inlineDiagnosticsOpen;
    render();
  }, { signal: bindSignal });

  document.getElementById('inline-host-action-btn')?.addEventListener('click', (e) => {
    const hid = e.currentTarget.dataset.hostId || state.selectedHostId;
    const act = e.currentTarget.dataset.hostAction || '';
    if (act === 'qualify_local') {
      void handleRunQualification();
    } else if (['install_local', 'provision_remote', 'update_remote'].includes(act)) {
      void triggerHostProvision(hid);
    } else if (act === 'add_remote') {
      void openHostsModal({ addRemote: true });
    } else {
      void backend.testHost(hid).then(() => refreshHostsAndHealth());
    }
  }, { signal: bindSignal });

  document.getElementById('inline-cancel-provision-btn')?.addEventListener('click', async (e) => {
    const hid = e.currentTarget.dataset.hostId || state.selectedHostId;
    const res = await backend.cancelHostProvision(hid);
    if (res?.hosts) state.hosts = res.hosts;
    state.health = await backend.checkHealth();
    render();
  }, { signal: bindSignal });

  document.getElementById('inline-retry-host-btn')?.addEventListener('click', async (e) => {
    const hid = e.currentTarget.dataset.hostId || state.selectedHostId;
    await backend.testHost(hid).catch(() => null);
    await refreshHostsAndHealth();
  }, { signal: bindSignal });

  document.getElementById('modal-install-local-btn')?.addEventListener('click', () => {
    void triggerHostProvision('local');
  }, { signal: bindSignal });

  document.getElementById('hosts-qualify-btn')?.addEventListener('click', handleRunQualification, { signal: bindSignal });
  document.getElementById('inline-enable-4bit-btn')?.addEventListener('click', handleOpenEnableLowMemory4Bit, { signal: bindSignal });
  document.getElementById('hosts-enable-4bit-btn')?.addEventListener('click', handleOpenEnableLowMemory4Bit, { signal: bindSignal });
  document.getElementById('confirm-4bit-cancel-btn')?.addEventListener('click', () => {
    state.modal = state.confirm4BitReturnModal;
    state.confirm4BitReturnModal = null;
    render();
  }, { signal: bindSignal });
  document.getElementById('confirm-4bit-proceed-btn')?.addEventListener('click', () => {
    void handleConfirmEnableLowMemory4Bit();
  }, { signal: bindSignal });
  document.getElementById('open-voice-dsp-modal-btn')?.addEventListener('click', () => {
    state.voiceDspConsent = false;
    state.voiceDspInstalling = false;
    state.voiceDspError = null;
    state.voiceDspStatus = null;
    state.modal = 'install-voice-dsp';
    render();
  }, { signal: bindSignal });
  document.getElementById('voice-dsp-consent-cb')?.addEventListener('change', (e) => {
    state.voiceDspConsent = Boolean(e.currentTarget.checked);
    render();
  }, { signal: bindSignal });
  document.getElementById('voice-dsp-cancel-btn')?.addEventListener('click', () => {
    state.modal = null;
    state.voiceDspError = null;
    state.voiceDspStatus = null;
    render();
  }, { signal: bindSignal });
  document.getElementById('voice-dsp-install-btn')?.addEventListener('click', async () => {
    if (!state.voiceDspConsent || state.voiceDspInstalling) return;
    state.voiceDspInstalling = true;
    state.voiceDspError = null;
    state.voiceDspStatus = `Installing optional Voice DSP packages on ${getSelectedHost().label || state.selectedHostId || 'This Mac'}...`;
    render();
    try {
      const res = await backend.installVoiceDsp(state.selectedHostId || 'local', true);
      if (Array.isArray(res?.narrators)) {
        state.remoteNarrators = res.narrators;
      } else {
        state.remoteNarrators = await backend.fetchNarrators();
      }
      state.voiceDspStatus = 'Optional Voice DSP enhancements installed and verified.';
      state.modal = null;
    } catch (err) {
      state.voiceDspError = err.message || 'Optional Voice DSP installation failed.';
    } finally {
      state.voiceDspInstalling = false;
      render();
    }
  }, { signal: bindSignal });
  document.getElementById('refresh-interface-btn')?.addEventListener('click', () => {
    void handleRefreshInterface();
  }, { signal: bindSignal });
  document.getElementById('inline-retry-samples-btn')?.addEventListener('click', handleRetrySamples, { signal: bindSignal });
  document.getElementById('hosts-retry-samples-btn')?.addEventListener('click', handleRetrySamples, { signal: bindSignal });

  document.querySelectorAll('.host-select-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const hid = btn.dataset.hostId;
      if (hid) void selectProcessingHost(hid);
    }, { signal: bindSignal });
  });

  document.querySelectorAll('.host-provision-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const hid = btn.dataset.hostId;
      if (hid) void triggerHostProvision(hid);
    }, { signal: bindSignal });
  });

  document.querySelectorAll('.host-cancel-op-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const hid = btn.dataset.hostId;
      if (!hid) return;
      const res = await backend.cancelHostProvision(hid);
      if (res?.hosts) state.hosts = res.hosts;
      state.hostModalStatus = 'Setup paused. Partial files were preserved so you can resume anytime.';
      render();
    }, { signal: bindSignal });
  });

  document.querySelectorAll('.host-diag-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const hid = btn.dataset.hostId;
      state.hostDiagnosticsOpenId = state.hostDiagnosticsOpenId === hid ? null : hid;
      render();
    }, { signal: bindSignal });
  });

  document.querySelectorAll('.host-test-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const hid = btn.dataset.hostId;
      state.hostModalStatus = `Checking ${hid === 'local' ? 'This Mac' : hid}…`;
      render();
      try {
        const probe = await backend.testHost(hid);
        state.hostModalStatus = probe?.explanation || probe?.reason || 'Status updated.';
      } catch (err) {
        state.hostModalStatus = err.message;
      }
      await refreshHostsAndHealth();
    }, { signal: bindSignal });
  });

  document.querySelectorAll('.host-remove-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const hid = btn.dataset.hostId;
      try {
        const res = await backend.removeHost(hid);
        if (res?.hosts) {
          state.hosts = res.hosts;
          state.selectedHostId = res.selectedHostId || 'local';
        }
        state.health = await backend.checkHealth();
        state.hostModalStatus = `Removed ${hid}.`;
      } catch (err) {
        state.hostModalStatus = err.message;
      }
      render();
    }, { signal: bindSignal });
  });

  document.getElementById('show-add-remote-btn')?.addEventListener('click', async () => {
    state.showAddRemoteForm = !state.showAddRemoteForm;
    state.remoteDraft.error = null;
    if (state.showAddRemoteForm) {
      state.sshDiscovery = await backend.discoverRemoteSsh();
    }
    render();
  }, { signal: bindSignal });

  document.querySelectorAll('.ssh-alias-chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      const alias = chip.dataset.sshAlias || '';
      state.remoteDraft.sshHost = alias;
      state.remoteDraft.label = state.remoteDraft.label || `Remote Mac (${alias})`;
      state.remoteDraft.prepared = null;
      state.remoteDraft.error = null;
      render();
    }, { signal: bindSignal });
  });

  document.getElementById('remote-prepare-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const sshHost = document.getElementById('remote-host-input')?.value.trim() || '';
    const label = document.getElementById('remote-label-input')?.value.trim() || '';
    const sshUser = document.getElementById('remote-user-input')?.value.trim() || '';
    const sshPort = document.getElementById('remote-port-input')?.value.trim() || '';
    state.remoteDraft = { sshHost, label, sshUser, sshPort, checking: true, prepared: null, error: null };
    render();
    try {
      const prep = await backend.prepareRemoteHost({ sshHost, sshUser, sshPort, label });
      state.remoteDraft.prepared = prep;
      state.hostModalStatus = `Reached ${prep.endpoint.hostname}:${prep.endpoint.port}. Verify the host fingerprint below.`;
    } catch (err) {
      state.remoteDraft.error = err.message;
    } finally {
      state.remoteDraft.checking = false;
      render();
    }
  }, { signal: bindSignal });

  document.getElementById('copy-pairing-key-btn')?.addEventListener('click', async () => {
    const key = state.remoteDraft.prepared?.pairingPublicKey || state.sshDiscovery.pairingPublicKey || '';
    if (!key) return;
    if (window.__STUDIO98_NATIVE__) {
      await window.__STUDIO98_NATIVE__.invoke('copyToClipboard', { text: key });
    } else if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(key);
    }
    state.hostModalStatus = 'Copied Studio SSH public key to clipboard. Add it to ~/.ssh/authorized_keys on the remote Mac.';
    render();
  }, { signal: bindSignal });

  document.getElementById('remote-trust-connect-btn')?.addEventListener('click', async () => {
    const prep = state.remoteDraft.prepared;
    if (!prep) return;
    state.remoteDraft.checking = true;
    state.remoteDraft.error = null;
    render();
    try {
      const res = await backend.connectRemoteHost({
        sshHost: state.remoteDraft.sshHost,
        sshUser: state.remoteDraft.sshUser,
        sshPort: state.remoteDraft.sshPort,
        label: state.remoteDraft.label,
        hostKey: prep.hostKey,
        trustHostKey: true,
        select: true,
      });
      if (res?.hosts) {
        state.hosts = res.hosts;
        state.selectedHostId = res.selectedHostId || res.connectedHostId || state.selectedHostId;
      }
      state.health = await backend.checkHealth();
      state.showAddRemoteForm = false;
      const added = state.hosts.find((h) => h.id === res.connectedHostId);
      state.hostModalStatus = added?.state === 'ready'
        ? `${added.label} is verified and Ready.`
        : `Connected to ${added?.label || state.remoteDraft.sshHost}. Click "${added?.nextStep?.label || 'Set Up Remote Mac'}" to deploy and provision it.`;
      state.remoteDraft = { sshHost: '', sshUser: '', sshPort: '', label: '', checking: false, prepared: null, error: null };
      if (added?.state === 'ready' && state.selectedFile) {
        void analyzeBook();
      }
    } catch (err) {
      state.remoteDraft.error = err.message;
    } finally {
      state.remoteDraft.checking = false;
      render();
    }
  }, { signal: bindSignal });

  document.getElementById('narrator-select')?.addEventListener('change', (e) => {
    state.narrator = e.currentTarget.value;
    state.previewStatus = null;
    if (state.selectedFile && state.language === 'en' && getSelectedHost().state === 'ready') {
      analyzeBook();
    } else {
      render();
    }
  }, { signal: bindSignal });

  document.getElementById('preview-narrator-btn')?.addEventListener('click', () => {
    const url = backend.getNarratorPreviewUrl(state.language, state.narrator);
    if (!url) return;
    if (previewAudio) {
      previewAudio.pause();
      previewAudio = null;
    }
    const narrators = getNarratorsForLanguage(state.language, state.remoteNarrators);
    const activeNarrator = narrators.find((n) => n.id === state.narrator) || narrators[0];
    state.previewStatus = `Playing ${activeNarrator.name} narrator preview...`;
    render();
    previewAudio = new Audio(url);
    previewAudio.addEventListener('ended', () => {
      state.previewStatus = null;
      render();
    }, { signal: bindSignal });
    previewAudio.addEventListener('error', () => {
      state.previewStatus = 'Narrator preview unavailable from backend.';
      render();
    }, { signal: bindSignal });
    previewAudio.play().catch(() => {
      state.previewStatus = 'Narrator preview playback block, { signal: bindSignal }ed or unavailable.';
      render();
    });
  });

  document.getElementById('start-convert-btn')?.addEventListener('click', startConversion, { signal: bindSignal });
  document.getElementById('retry-convert-analysis-btn')?.addEventListener('click', () => {
    if (state.selectedFile) analyzeBook();
    else if (state.bookAnalysis?.jobId) analyzeBook(state.bookAnalysis.jobId);
  }, { signal: bindSignal });
  document.getElementById('review-confirmation')?.addEventListener('change', (event) => {
    document.getElementById('approve-review-btn').disabled = !event.currentTarget.checked;
  }, { signal: bindSignal });
  document.getElementById('approve-review-btn')?.addEventListener('click', async (event) => {
    const op = state.dialogOperation || null;
    const id = state.jobReviewId;
    const evidenceSha256 = state.jobReview?.reviewEvidenceSha256;
    if (!id || !evidenceSha256 || !document.getElementById('review-confirmation')?.checked) return;
    event.currentTarget.disabled = true;
    try {
      const reviewHost = op?.hostId || state.jobHostId || state.bookAnalysis?.hostId || state.selectedHostId || null;
      const hostQuery = reviewHost ? `?hostId=${encodeURIComponent(reviewHost)}` : '';
      const job = await backend.analysisRequest(`/jobs/${encodeURIComponent(id)}/accept-review${hostQuery}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ accept: true, evidenceSha256, ...(reviewHost ? { hostId: reviewHost } : {}) }),
      });
      if (op && state.dialogOperation !== op) return;
      restoreJob(job);
    } catch (error) {
      if (op && state.dialogOperation !== op) return;
      state.jobError = error.message;
      render();
    }
  }, { signal: bindSignal });
  document.getElementById('resume-job-btn')?.addEventListener('click', async () => {
    const op = state.dialogOperation || null;
    const id = state.interruptedJobId;
    state.interruptedJobId = null;
    render();
    try {
      const resumeHost = op?.hostId || state.jobHostId || state.bookAnalysis?.hostId || state.selectedHostId || null;
      const hostQuery = resumeHost ? `?hostId=${encodeURIComponent(resumeHost)}` : '';
      const job = await backend.analysisRequest(`/jobs/${encodeURIComponent(id)}/resume${hostQuery}`, { method: 'POST' });
      if (op && state.dialogOperation !== op) return;
      restoreJob(job);
    } catch (error) {
      if (op && state.dialogOperation !== op) return;
      state.interruptedJobId = id;
      state.jobError = error.message;
      render();
    }
  }, { signal: bindSignal });

  // My Audiobooks Explorer interactions (keyed by hostId::jobId)
  document.querySelectorAll('.explorer-book-row').forEach((row) => {
    row.addEventListener('click', () => {
      const rawKey = row.dataset.bookKey || row.dataset.bookId;
      state.explorerSelectedBookId = row.dataset.hostId && rawKey && !rawKey.includes('::')
        ? jobIdentityKey({ id: rawKey, hostId: row.dataset.hostId })
        : rawKey;
      state.explorerNotice = null;
      render();
    }, { signal: bindSignal });
  });
  document.querySelectorAll('.explorer-action-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const key = state.explorerSelectedBookId;
      let book = key ? state.library.find((b) => jobIdentityKey(b) === key) : null;
      if (!book && key) {
        const matches = state.library.filter((b) => b.id === key);
        if (matches.length === 1) {
          book = matches[0];
        } else if (matches.length > 1) {
          const preferredHost = (state.bookAnalysis?.jobId === key && state.bookAnalysis?.hostId)
            || state.jobHostId
            || state.selectedHostId;
          book = matches.find((b) => (b.hostId || 'local') === preferredHost) || null;
        }
      }
      if (!book && !key) {
        book = state.library[0] || null;
      }
      if (!book) {
        state.explorerSelectedBookId = null;
        render();
        return;
      }
      const res = await backend.runLibraryAction(book, btn.dataset.libAction);
      state.explorerNotice = res.message;
      render();
    }, { signal: bindSignal });
  });

  // Virtual Documents & Notepad interactions
  document.getElementById('docs-show-hidden-toggle')?.addEventListener('change', (e) => {
    state.showHiddenFiles = e.target.checked;
    localStorage.setItem('as98_show_hidden', state.showHiddenFiles ? '1' : '0');
    render();
  }, { signal: bindSignal });
  document.querySelectorAll('.open-virtual-file-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.notepadFileId = btn.dataset.fileId;
      state.modal = 'notepad';
      render();
    }, { signal: bindSignal });
  });
  document.getElementById('notepad-back-docs')?.addEventListener('click', () => {
    state.modal = 'documents';
    render();
  }, { signal: bindSignal });

  // Library -> Physical Media & Job History actions (keyed by hostId::jobId)
  document.querySelectorAll('.open-media-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.mediaBookId = btn.dataset.bookId;
      state.modal = 'media';
      render();
    }, { signal: bindSignal });
  });
  document.querySelectorAll('.open-job-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const targetKey = btn.dataset.jobKey;
      const found = state.allJobs.find((j) => jobIdentityKey(j) === targetKey);
      if (found) restoreJob(found);
    }, { signal: bindSignal });
  });
  document.querySelectorAll('.archive-job-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const targetKey = btn.dataset.jobKey;
      if (targetKey && !state.archivedJobKeys.includes(targetKey)) {
        state.archivedJobKeys = [...state.archivedJobKeys, targetKey];
        try {
          localStorage.setItem('as98_archived_jobs', JSON.stringify(state.archivedJobKeys));
        } catch {
          // ignore storage quota errors
        }
        render();
      }
    }, { signal: bindSignal });
  });
  document.querySelectorAll('.unarchive-job-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const targetKey = btn.dataset.jobKey;
      state.archivedJobKeys = state.archivedJobKeys.filter((k) => k !== targetKey);
      try {
        localStorage.setItem('as98_archived_jobs', JSON.stringify(state.archivedJobKeys));
      } catch {
        // ignore storage quota errors
      }
      render();
    }, { signal: bindSignal });
  });

  // Themes, Wallpaper & Display
  document.querySelectorAll('.theme-card').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.themeId = btn.dataset.themeId;
      applyTheme(state.themeId);
      render();
    }, { signal: bindSignal });
  });
  document.getElementById('wallpaper-select')?.addEventListener('change', (e) => {
    state.wallpaperId = e.target.value;
    applyWallpaper(state.wallpaperId);
  }, { signal: bindSignal });
  document.getElementById('show-hidden-toggle')?.addEventListener('change', (e) => {
    state.showHiddenFiles = e.target.checked;
    localStorage.setItem('as98_show_hidden', state.showHiddenFiles ? '1' : '0');
  }, { signal: bindSignal });
  document.getElementById('reduce-motion-toggle')?.addEventListener('change', (e) => {
    state.reduceMotion = e.target.checked;
    localStorage.setItem('as98_reduce_motion', state.reduceMotion ? '1' : '0');
    applyMotionPreference();
    if (dreamRenderer) dreamRenderer.setReduceMotion(state.reduceMotion);
  }, { signal: bindSignal });
  document.getElementById('auto-close-toggle')?.addEventListener('change', (e) => {
    state.autoCloseAfterDelivery = e.target.checked;
    localStorage.setItem('as98_auto_close', state.autoCloseAfterDelivery ? '1' : '0');
  }, { signal: bindSignal });

  // Connection error banner actions
  document.getElementById('banner-retry-conn-btn')?.addEventListener('click', async () => {
    if (window.__STUDIO98_NATIVE__) {
      window.__STUDIO98_NATIVE__.invoke('retryConnection');
      return;
    }
    await refreshHostsAndHealth();
    if (state.health.controllerConnected) state.connectionError = null;
    render();
  }, { signal: bindSignal });
  document.getElementById('banner-diagnostics-btn')?.addEventListener('click', async () => {
    if (window.__STUDIO98_NATIVE__) {
      const report = await window.__STUDIO98_NATIVE__.invoke('runDiagnostics');
      state.diagnosticsReport = JSON.stringify(report, null, 2);
      render();
      return;
    }
    state.diagnosticsReport = JSON.stringify(state.health.diagnostics || state.health, null, 2);
    render();
  }, { signal: bindSignal });

  // Conversion dialog controls
  document.getElementById('toggle-logs-btn')?.addEventListener('click', () => {
    state.logsExpanded = !state.logsExpanded;
    render();
  }, { signal: bindSignal });
  document.getElementById('toggle-dream-btn')?.addEventListener('click', () => {
    state.dreamModeOpen = !state.dreamModeOpen;
    render();
  }, { signal: bindSignal });
  document.getElementById('dream-scene-select')?.addEventListener('change', (e) => {
    state.dreamScene = e.target.value;
    if (dreamRenderer) dreamRenderer.setScene(state.dreamScene);
  }, { signal: bindSignal });
  document.getElementById('pause-autoclose-btn')?.addEventListener('click', () => {
    clearAutoCloseTimer();
    render();
  }, { signal: bindSignal });
  document.getElementById('delivery-open-finder-btn')?.addEventListener('click', async () => {
    if (!state.jobResult) return;
    await backend.runLibraryAction(state.jobResult, 'open-finder');
  }, { signal: bindSignal });
  // Closing dialog via X disconnects local listener WITHOUT cancelling the remote synthesis job
  const disconnectDialog = () => {
    const op = state.dialogOperation || null;
    backend.disconnectStream(op);
    state.dialogOperation = null;
    clearAutoCloseTimer();
    state.jobRunning = false;
    state.jobOpen = false;
    state.dreamModeOpen = false;
    render();
  };
  // Explicit Cancel button sends POST /api/v1/jobs/:id/cancel when running
  const cancelOrDone = async () => {
    const op = state.dialogOperation || null;
    const ownsDialog = () => (!op || state.dialogOperation === op);
    const closeOwnedDialog = () => {
      if (!ownsDialog()) return;
      clearAutoCloseTimer();
      state.jobRunning = false;
      state.jobOpen = false;
      state.dreamModeOpen = false;
      render();
    };
    if (!state.jobRunning) {
      backend.disconnectStream(op);
      closeOwnedDialog();
      return;
    }
    const cancelHost = op?.hostId || state.jobHostId || backend.activeHostId || state.bookAnalysis?.hostId || state.selectedHostId || null;
    try {
      const receipt = await backend.cancelActiveJob({ hostId: cancelHost });
      if (!ownsDialog()) return;
      if (receipt?.status === 'stale') return;
      if (receipt?.status === 'cancel_pending') {
        state.jobStageLabel = 'Cancelling conversion...';
        render();
        if (receipt.completion) {
          const settled = await receipt.completion;
          if (!ownsDialog()) return;
          if (settled?.status === 'cancelled') {
            closeOwnedDialog();
          }
        }
        return;
      }
      const replyStatus = String(receipt?.status || '');
      if (ACTIVE_JOB_STATUSES.has(replyStatus)) {
        state.jobStageLabel = receipt?.cancelRequested ? 'Cancelling conversion...' : state.jobStageLabel;
        render();
        return;
      }
      if (replyStatus === 'needs_review' || replyStatus === 'review_required') {
        state.jobRunning = false;
        state.jobReview = receipt.verification || state.jobReview;
        state.jobReviewId = receipt.jobId || op?.jobId || state.jobReviewId;
        state.jobHostId = receipt.hostId || op?.hostId || state.jobHostId;
        state.jobError = receipt.error?.message || 'Review the flagged audio before approving delivery.';
        render();
        return;
      }
      if (replyStatus === 'cancelled' && (!op || op.terminal)) {
        closeOwnedDialog();
        return;
      }
      render();
    } catch (err) {
      if (!ownsDialog()) return;
      state.jobError = err?.message || 'Unable to cancel conversion.';
      render();
    }
  };
  document.getElementById('close-job-btn')?.addEventListener('click', disconnectDialog, { signal: bindSignal });
  document.getElementById('cancel-or-done-btn')?.addEventListener('click', cancelOrDone, { signal: bindSignal });
  document.getElementById('open-result-media-btn')?.addEventListener('click', () => {
    clearAutoCloseTimer();
    state.jobOpen = false;
    state.mediaBookId = state.jobResult
      ? jobIdentityKey({ hostId: state.jobResult.hostId || state.jobHostId || 'local', jobId: state.jobResult.id })
      : null;
    state.modal = 'media';
    render();
  }, { signal: bindSignal });

  // Modal close & Chapter Inspector controls
  document.getElementById('close-modal-btn')?.addEventListener('click', () => {
    state.modal = null;
    render();
  }, { signal: bindSignal });
  // Discreet secrets from About
  document.getElementById('open-splash-secret')?.addEventListener('click', () => {
    state.modal = 'splash';
    render();
  }, { signal: bindSignal });
  document.getElementById('splash-enter-btn')?.addEventListener('click', () => {
    state.modal = null;
    render();
  }, { signal: bindSignal });
  document.getElementById('open-archives-secret')?.addEventListener('click', () => {
    state.modal = 'archives';
    render();
  }, { signal: bindSignal });
  document.getElementById('open-mall-secret')?.addEventListener('click', () => {
    state.modal = 'mall';
    render();
  }, { signal: bindSignal });
  document.getElementById('open-website-secret')?.addEventListener('click', () => {
    state.visitorCount += 1;
    localStorage.setItem('as98_visitors', String(state.visitorCount));
    state.websiteSubpage = 'home';
    state.modal = 'website';
    render();
  }, { signal: bindSignal });

  // Archives item selector
  document.querySelectorAll('.archive-item-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.archiveDocId = btn.dataset.docId;
      render();
    }, { signal: bindSignal });
  });

  // Abandoned Mall wing switcher
  document.querySelectorAll('.mall-wing-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.mallWing = btn.dataset.wingId;
      render();
    }, { signal: bindSignal });
  });

  // Physical Media controls (in-place atomic canvas updates — zero DOM teardown / zero flicker)
  const updatePhysicalMediaInPlace = () => {
    const canvas = document.getElementById('physical-media-canvas');
    const stage = document.getElementById('physical-media-stage');
    const book = state.mediaBookId
      ? (state.library.find((b) => jobIdentityKey(b) === state.mediaBookId) || null)
      : null;
    const editions = getMediaEditions(state.mediaFormat);
    const activeEditionId = state.mediaEditionsByFormat[state.mediaFormat] || editions[0].id;
    const dims = getMediaCanvasDimensions(state.mediaFormat);
    if (stage) stage.dataset.orientation = dims.orientation;
    const modalTitle = document.querySelector('#modal-backdrop .win98-titlebar-title');
    if (modalTitle && book) modalTitle.textContent = `Physical Media Generator — ${book.title}`;
    if (canvas && book) renderPhysicalMediaCanvas(canvas, book, state.mediaFormat, activeEditionId);
  };

  document.getElementById('media-book-select')?.addEventListener('change', (e) => {
    state.mediaBookId = e.target.value;
    updatePhysicalMediaInPlace();
  }, { signal: bindSignal });
  document.getElementById('media-format-select')?.addEventListener('change', (e) => {
    state.mediaFormat = e.target.value;
    const editionSel = document.getElementById('media-edition-select');
    const editions = getMediaEditions(state.mediaFormat);
    const activeEditionId = state.mediaEditionsByFormat[state.mediaFormat] || editions[0].id;
    if (editionSel) {
      editionSel.innerHTML = editions
        .map((ed) => `<option value="${ed.id}" ${ed.id === activeEditionId ? 'selected' : ''}>${escapeHtml(ed.name)}</option>`)
        .join('');
    }
    updatePhysicalMediaInPlace();
  }, { signal: bindSignal });
  document.getElementById('media-edition-select')?.addEventListener('change', (e) => {
    state.mediaEditionsByFormat[state.mediaFormat] = e.target.value;
    updatePhysicalMediaInPlace();
  }, { signal: bindSignal });
  document.getElementById('export-media-png-btn')?.addEventListener('click', () => {
    const canvas = document.getElementById('physical-media-canvas');
    const book = state.mediaBookId
      ? (state.library.find((b) => jobIdentityKey(b) === state.mediaBookId) || null)
      : null;
    if (canvas && book) {
      const slug = safeSlug(book.title).toLowerCase();
      const duplicateId = state.library.filter((b) => b.id === book.id).length > 1;
      const hostTag = duplicateId && book.hostId ? `-${safeSlug(book.hostId).toLowerCase()}` : '';
      exportCanvasAsPng(canvas, `${slug}${hostTag}-${state.mediaFormat}.png`);
    }
  }, { signal: bindSignal });

  // Last Website guestbook & offline navigation
  document.getElementById('guestbook-form')?.addEventListener('submit', (e) => {
    e.preventDefault();
    const input = document.getElementById('guestbook-input');
    const msg = input?.value.trim();
    if (!msg) return;
    state.guestbook.unshift({ name: 'Visitor', date: '1998-11-01', message: msg });
    render();
  }, { signal: bindSignal });
  document.querySelectorAll('.web-nav-link').forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = btn.dataset.target;
      if (target === 'home' || target === 'specs' || target === 'webring') {
        state.websiteSubpage = target;
      } else {
        state.modal = target;
      }
      render();
    }, { signal: bindSignal });
  });
}

function invalidateAnalysis() {
  analysisRequest?.abort();
  analysisRequest = null;
  state.bookAnalysis = null;
  state.chapterSelection = { exclude: [], titles: {}, profile: 'recommended' };
  state.chapterPlan = null;
  state.chapterEditSelected = [];
  state.chapterUndoStack = [];
  state.chapterRedoStack = [];
  state.chapterModal = null;
  state.analysisStatus = 'idle';
  state.analysisError = null;
}

function changeLanguage(language) {
  if (state.language === language) return;
  state.language = language;
  state.narrator = getDefaultNarrator(language);
  state.previewStatus = null;
  if (state.selectedFile && getSelectedHost().state === 'ready') {
    analyzeBook();
  } else {
    invalidateAnalysis();
    render();
  }
}

async function analyzeBook(jobId = null, hostId = null) {
  invalidateAnalysis();
  const controller = new AbortController();
  analysisRequest = controller;
  state.analysisStatus = 'analyzing';
  if (state.selectedFile) {
    state.bookTitle = state.metadataOverrides.title || state.selectedFile.name.replace(/\.[^.]+$/, '');
    state.bookAuthor = state.metadataOverrides.author || '';
  }
  render();
  try {
    if (!backend.apiBase) throw new Error('Connect to the Studio backend to analyze the book.');
    const result = jobId
      ? await backend.fetchBookAnalysis(jobId, controller.signal, { hostId: hostId || state.selectedHostId })
      : await backend.stageBook(state.selectedFile, state.language, controller.signal, {
          ...state.metadataOverrides,
          narrator: state.narrator,
          hostId: state.selectedHostId,
        });
    if (controller.signal.aborted) return;
    state.bookAnalysis = result;
    applySelectionProfile(state.chapterSelection.profile || 'recommended');
    state.bookTitle = result.metadata.title || state.bookTitle;
    state.bookAuthor = result.metadata.author || '';
    state.bookFormat = result.metadata.format.toUpperCase();
    state.analysisStatus = 'ready';
  } catch (error) {
    if (controller.signal.aborted) return;
    state.analysisStatus = 'error';
    state.analysisError = error.message || 'Book analysis failed.';
  }
  analysisRequest = null;
  render();
}

function handleFileSelected(file) {
  state.metadataOverrides = {};
  state.bookLoaded = true;
  state.selectedFile = file;
  const extMatch = file.name.match(/\.([^.]+)$/);
  state.bookFormat = extMatch ? extMatch[1].toUpperCase() : 'BOOK';
  const cleanTitle = file.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ').trim();
  state.bookTitle = cleanTitle || file.name;
  state.bookAuthor = '';
  const palettes = [
    ['#52658f', '#b88cc9'],
    ['#2e7d99', '#8bd8ce'],
    ['#66877c', '#c993a0'],
    ['#4a1c6e', '#e04fb8'],
  ];
  state.bookCoverPalette = palettes[file.name.length % palettes.length];
  if (getSelectedHost().state === 'ready') {
    analyzeBook();
  } else {
    invalidateAnalysis();
    render();
  }
}

async function refreshHostsAndHealth() {
  if (state._hostRefreshInFlight) return;
  state._hostRefreshInFlight = true;
  const gen = (state._hostSelectionGen || 0);
  const prevHostId = state.selectedHostId;
  const prevReady = getSelectedHost().state === 'ready';
  const hostPollSignature = () => {
    try {
      return JSON.stringify({
        health: state.health,
        hosts: state.hosts,
        selectedHostId: state.selectedHostId,
        remoteNarrators: state.remoteNarrators,
        isStartingBroker: state.isStartingBroker,
        connectionError: state.connectionError,
      });
    } catch {
      return String(Date.now());
    }
  };
  const prevSignature = hostPollSignature();
  try {
    const health = await backend.checkHealth();
    if ((state._hostSelectionGen || 0) !== gen) return;
    state.health = health;
    if (state.health.controllerConnected) {
      state.isStartingBroker = false;
      state.connectionError = null;
      const hostsRes = await backend.fetchHosts();
      if ((state._hostSelectionGen || 0) !== gen) return;
      if (hostsRes?.hosts) {
        state.hosts = hostsRes.hosts;
        state.selectedHostId = hostsRes.selectedHostId || state.health.hostId || 'local';
      }
      const nowReady = getSelectedHost().state === 'ready';
      const hostOrReadyChanged = state.selectedHostId !== prevHostId || nowReady !== prevReady;
      if (!state.remoteNarrators || hostOrReadyChanged) {
        const narrators = await backend.fetchNarrators();
        if ((state._hostSelectionGen || 0) !== gen) return;
        state.remoteNarrators = narrators;
      }
    }
    const nowReady = getSelectedHost().state === 'ready';
    if (!prevReady && nowReady && state.selectedFile && state.analysisStatus !== 'analyzing' && state.analysisStatus !== 'ready') {
      void analyzeBook();
      return;
    }
    if (hostPollSignature() !== prevSignature) {
      render();
    }
  } finally {
    state._hostRefreshInFlight = false;
  }
}

function hasActiveHostOperation() {
  return getEffectiveHostList().some((h) => Boolean(h.operation && h.operation.active));
}

function ensureHostOperationPoller() {
  if (hostPollTimer) return;
  if (!hasActiveHostOperation()) return;
  hostPollTimer = setInterval(async () => {
    await refreshHostsAndHealth();
    if (!hasActiveHostOperation() && hostPollTimer) {
      clearInterval(hostPollTimer);
      hostPollTimer = null;
    }
  }, 1200);
}

async function openHostsModal({ addRemote = false } = {}) {
  const gen = (state._hostSelectionGen || 0);
  state.hostModalStatus = null;
  state.modal = 'hosts';
  state.showAddRemoteForm = Boolean(addRemote);
  render();
  if (state.health.controllerConnected) {
    try {
      const [inspRes, sshRes] = await Promise.all([
        backend.inspectLocalHost().catch(() => null),
        addRemote ? backend.discoverRemoteSsh() : Promise.resolve(state.sshDiscovery),
      ]);
      if ((state._hostSelectionGen || 0) !== gen || state.modal !== 'hosts') return;
      if (inspRes?.inspection) state.localInspection = inspRes.inspection;
      if (sshRes) state.sshDiscovery = sshRes;
      ensureHostOperationPoller();
      render();
    } catch {
      // Non-fatal modal enrichment
    }
  }
}

if (typeof window !== 'undefined') {
  window.__studio98OpenHostsModal = () => {
    void openHostsModal({ addRemote: false });
  };
}

function clearAutoCloseTimer() {
  if (autoCloseTimer) {
    clearInterval(autoCloseTimer);
    autoCloseTimer = null;
  }
  state.autoCloseCountdown = null;
}

function startConversion() {
  if (!canConvert()) return;
  clearAutoCloseTimer();
  const profile = getNarrationProfile(state.language);
  const includedChapters = includedEditorialChapters().length;
  state.jobOpen = true;
  state.jobRunning = true;
  state.jobStageKey = 'analyze';
  state.jobProgress = 0;
  state.jobStageLabel = `Preparing ${profile.name} job...`;
  state.jobChapter = 1;
  state.jobTotalChapters = includedChapters;
  state.jobEtaSeconds = 0;
  state.jobThroughput = 0;
  state.jobConnection = getSelectedHost().label || state.health.host || 'This Mac';
  state.jobError = null;
  state.interruptedJobId = null;
  state.jobDiagnostics = null;
  state.jobReview = null;
  state.jobQuality = null;
  state.jobReviewId = null;
  state.jobResult = null;
  state.jobLogs = [];
  render();

  const targetHostId = state.bookAnalysis?.hostId || state.selectedHostId || 'local';
  const op = typeof backend.beginOperation === 'function'
    ? backend.beginOperation({ hostId: targetHostId, uploadId: state.bookAnalysis?.jobId || null })
    : { hostId: targetHostId };
  state.dialogOperation = op;
  state.jobHostId = targetHostId;
  backend.startJob(
    {
      uploadId: state.bookAnalysis?.jobId,
      analysisSha256: state.bookAnalysis?.metadata.analysisSha256,
      chapterSelection: state.chapterSelection,
      title: state.bookTitle || 'Untitled Book',
      author: state.bookAuthor || 'Unknown Author',
      chapters: includedChapters,
      language: profile.language,
      hostId: targetHostId,
      narrator: state.narrator,
    },
    {
      onProgress(p) {
        if (state.dialogOperation !== op) return;
        updateJobQuality(p);
        state.jobProgress = p.progress;
        state.jobStageKey = p.stageKey || 'synthesize';
        state.jobSubState = p.subState || null;
        state.jobRecoveryInfo = p.recoveryInfo || null;
        state.jobStageLabel = p.stageLabel;
        state.jobChapter = p.currentChapter ?? state.jobChapter;
        state.jobTotalChapters = p.totalChapters ?? state.jobTotalChapters;
        state.jobEtaSeconds = p.etaSeconds;
        state.jobThroughput = p.throughputCharsPerSec;
        state.jobConnection = p.connectionStatus;
        if (dreamRenderer) dreamRenderer.setProgress(p.progress);
        render();
      },
      onLog(line) {
        if (state.dialogOperation !== op) return;
        state.jobLogs.push(line);
        if (state.logsExpanded) render();
      },
      async onComplete(result) {
        if (state.dialogOperation !== op) return;
        const isVerified = Boolean(result && (result.verified === true || result.status === 'completed_verified'));
        state.jobRunning = false;
        state.jobStageKey = 'deliver';
        state.jobProgress = 100;
        state.jobStageLabel = isVerified
          ? 'Verified M4B audiobook delivered to Desktop'
          : 'Transfer finished — verification receipt pending';
        updateJobQuality(result?.verification);
        state.jobResult = result;
        const lib = await backend.fetchLibrary();
        if (state.dialogOperation !== op) return;
        state.library = lib.items;

        // Only notify & auto-close after verified local delivery (never on incomplete/failed delivery)
        if (isVerified) {
          if (window.__STUDIO98_NATIVE__) {
            window.__STUDIO98_NATIVE__.invoke('notifyDelivery', {
              title: result.title || state.bookTitle,
              outputPath: result.outputPath || '',
            });
          }
          if (state.autoCloseAfterDelivery) {
            state.autoCloseCountdown = 5;
            autoCloseTimer = setInterval(() => {
              if (state.dialogOperation !== op) {
                clearAutoCloseTimer();
                return;
              }
              state.autoCloseCountdown -= 1;
              if (state.autoCloseCountdown <= 0) {
                clearAutoCloseTimer();
                state.jobOpen = false;
                state.dreamModeOpen = false;
                if (window.__STUDIO98_NATIVE__ && state.health.controllerConnected) {
                  window.__STUDIO98_NATIVE__.invoke('requestAutoClose', { verified: true });
                }
              }
              render();
            }, 1000);
          }
        }
        render();
      },
      onError(err) {
        if (state.dialogOperation !== op) return;
        if (err?.status === 'cancelled') {
          clearAutoCloseTimer();
          state.jobRunning = false;
          state.jobOpen = false;
          state.dreamModeOpen = false;
          render();
          return;
        }
        if (err?.cancelFailed) {
          state.jobError = err.message || String(err);
          state.jobLogs.push(`[ERROR] ${state.jobError}`);
          render();
          return;
        }
        state.jobRunning = false;
        state.jobSubState = err.diagnostics?.manualInterventionRequired ? 'manual_intervention_required' : null;
        if (err.diagnostics?.manualInterventionRequired) {
          state.jobStageLabel = 'Manual intervention required';
        }
        state.jobError = err.message || String(err);
        state.jobDiagnostics = err.diagnostics;
        updateJobQuality(err.verification);
        state.jobReview = err.verification;
        state.jobReviewId = err.jobId;
        state.interruptedJobId = (err.diagnostics?.verificationResumable || err.diagnostics?.synthesisResumable || err.diagnostics?.manualInterventionRequired) ? (err.jobId || state.bookAnalysis?.jobId) : null;
        state.jobLogs.push(`[ERROR] ${state.jobError}`);
        state.logsExpanded = true;
        render();
      },
    },
    { operation: op }
  );
}

function updateClock() {
  const el = document.getElementById('taskbar-clock');
  if (!el) return;
  const now = new Date();
  el.textContent = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function safeSlug(str) {
  return (
    String(str || 'Audiobook')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .replace(/[^a-z0-9]+/gi, '_')
      .replace(/^_|_$/g, '') || 'Audiobook'
  );
}

function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

// Track active native <select> interaction so background updates never close open dropdowns
document.addEventListener('mousedown', (e) => {
  if (e.target?.tagName === 'SELECT') {
    e.target.dataset.selectOpen = '1';
  }
}, true);
document.addEventListener('focusin', (e) => {
  if (e.target?.tagName === 'SELECT') {
    e.target.dataset.selectOpen = '1';
  }
});
document.addEventListener('change', (e) => {
  if (e.target?.tagName === 'SELECT') {
    delete e.target.dataset.selectOpen;
  }
}, true);
document.addEventListener('focusout', (e) => {
  if (e.target?.tagName === 'SELECT') {
    delete e.target.dataset.selectOpen;
  }
});

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    if (e.target?.tagName === 'SELECT') {
      delete e.target.dataset.selectOpen;
      return;
    }
    if (state.contextMenu) {
      state.contextMenu = null;
      render();
    } else if (state.modal) {
      state.modal = null;
      render();
    } else if (state.oracleMessage) {
      state.oracleMessage = null;
      render();
    } else if (state.jobOpen && !state.jobRunning) {
      clearAutoCloseTimer();
      state.jobOpen = false;
      state.dreamModeOpen = false;
      render();
    }
    return;
  }
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'o') {
    e.preventDefault();
    state.activeTab = 'convert';
    render();
    document.getElementById('book-file-input')?.click();
  } else if ((e.metaKey || e.ctrlKey) && e.key === 'Enter' && state.activeTab === 'convert' && !state.modal && !state.jobOpen) {
    if (canConvert()) {
      e.preventDefault();
      startConversion();
    }
  }
});

document.addEventListener('visibilitychange', () => {
  if (!dreamRenderer) return;
  if (document.hidden) dreamRenderer.stopLoop();
  else if (dreamRenderer.running && !state.reduceMotion) dreamRenderer.startLoop();
});

function restoreJob(active) {
  state.bookLoaded = true;
  state.bookTitle = active.title || active.jobId;
  state.bookAuthor = active.author || '';
  state.bookFormat = active.extension?.slice(1).toUpperCase() || 'BOOK';
  state.language = active.language === 'en' ? 'en' : 'it';
  state.narrator = active.narrator || getDefaultNarrator(state.language);
  state.jobOpen = true;
  state.jobRunning = !['failed', 'needs_review', 'cancelled'].includes(active.status);
  state.jobError = state.jobRunning ? null : active.error?.message || 'Conversion stopped.';
  state.jobDiagnostics = state.jobRunning ? null : active.error;
  state.jobQuality = null;
  updateJobQuality(active.verification);
  updateJobQuality(active.progress);
  state.jobReview = active.verification;
  state.jobReviewId = active.jobId;
  state.interruptedJobId = active.status === 'failed' ? active.jobId : null;
  state.jobResult = null;
  state.jobStageKey = active.progress?.stageKey || 'synthesize';
  state.jobSubState = active.progress?.subState || null;
  state.jobRecoveryInfo = active.progress?.recoveryInfo || null;
  state.jobStageLabel = active.progress?.stageLabel || 'Resumed active remote job';
  state.jobProgress = active.progress?.progress || 0;
  state.jobConnection = active.hostLabel || active.hostId || state.health.host;
  state.jobHostId = active.hostId || 'local';
  state.jobChapter = active.progress?.currentChapter ?? 0;
  state.jobTotalChapters = active.progress?.totalChapters ?? active.analysis?.chapterCount ?? 0;
  const op = typeof backend.beginOperation === 'function'
    ? backend.beginOperation({ hostId: state.jobHostId, jobId: active.jobId })
    : { hostId: state.jobHostId, jobId: active.jobId };
  state.dialogOperation = op;
  void analyzeBook(active.jobId, active.hostId || null);
  if (state.jobRunning) backend.attachToRemoteJob(active.jobId, {
    onProgress(p) {
      if (state.dialogOperation !== op) return;
      updateJobQuality(p);
      state.jobProgress = p.progress ?? state.jobProgress;
      state.jobStageKey = p.stageKey || state.jobStageKey;
      state.jobSubState = p.subState ?? state.jobSubState;
      state.jobRecoveryInfo = p.recoveryInfo ?? (p.subState === 'synthesizing' ? null : state.jobRecoveryInfo);
      state.jobStageLabel = p.stageLabel || state.jobStageLabel;
      state.jobChapter = p.currentChapter ?? state.jobChapter;
      state.jobTotalChapters = p.totalChapters ?? state.jobTotalChapters;
      state.jobEtaSeconds = p.etaSeconds ?? state.jobEtaSeconds;
      state.jobThroughput = p.throughputCharsPerSec ?? state.jobThroughput;
      render();
    },
    onLog(line) {
      if (state.dialogOperation !== op) return;
      state.jobLogs.push(line);
      if (state.logsExpanded) render();
    },
    async onComplete(result) {
      if (state.dialogOperation !== op) return;
      state.jobRunning = false;
      state.jobProgress = 100;
      updateJobQuality(result?.verification);
      state.jobResult = result;
      const updated = await backend.fetchLibrary();
      if (state.dialogOperation !== op) return;
      state.library = updated.items;
      const { jobs: refreshedJobs } = await backend.fetchJobs();
      if (state.dialogOperation !== op) return;
      state.allJobs = refreshedJobs;
      render();
    },
    onError(err) {
      if (state.dialogOperation !== op) return;
      if (err?.status === 'cancelled') {
        clearAutoCloseTimer();
        state.jobRunning = false;
        state.jobOpen = false;
        state.dreamModeOpen = false;
        render();
        return;
      }
      state.jobRunning = false;
      state.jobSubState = err.diagnostics?.manualInterventionRequired ? 'manual_intervention_required' : null;
      if (err.diagnostics?.manualInterventionRequired) {
        state.jobStageLabel = 'Manual intervention required';
      }
      state.jobError = err.message || String(err);
      state.jobDiagnostics = err.diagnostics;
      updateJobQuality(err.verification);
      state.jobReview = err.verification;
      state.jobReviewId = err.jobId;
      state.interruptedJobId = (err.diagnostics?.verificationResumable || err.diagnostics?.synthesisResumable || err.diagnostics?.manualInterventionRequired) ? active.jobId : null;
      state.logsExpanded = true;
      render();
    },
  }, { hostId: active.hostId || null, operation: op });
  render();
}

async function boot() {
  applyTheme(state.themeId);
  applyWallpaper(state.wallpaperId);
  applyMotionPreference();

  const qTheme = params.get('theme');
  if (qTheme && THEMES[qTheme]) {
    state.themeId = qTheme;
    applyTheme(qTheme);
  }
  const qWallpaper = params.get('wallpaper');
  if (qWallpaper && DESKTOP_WALLPAPERS.some((w) => w.id === qWallpaper)) {
    state.wallpaperId = qWallpaper;
    applyWallpaper(qWallpaper);
  }
  if (params.get('hidden') === '1') {
    state.showHiddenFiles = true;
  }
  const qLang = params.get('lang');
  if (qLang === 'it' || qLang === 'en') {
    state.language = qLang;
  }
  const qUiLang = params.get('ui_lang');
  if (qUiLang === 'it' || qUiLang === 'en') {
    state.interfaceLocale = qUiLang;
    state.onboardingLocaleDraft = qUiLang;
    state.languageSelected = true;
    persistLocalInterfacePreference(qUiLang, true);
  }
  if (params.get('welcome_lang') === '1') {
    state.languageSelected = false;
  }

  const view = params.get('view');
  if (view && params.get('welcome_lang') !== '1') {
    state.languageSelected = true;
  }
  if (view === 'themes') state.activeTab = 'display';
  else if (view === 'voices') state.activeTab = 'voices';
  else if (view === 'library') state.activeTab = 'library';
  else if (view === 'hosts') state.modal = 'hosts';
  else if (view === 'about') state.modal = 'about';
  else if (view === 'splash') state.modal = 'splash';
  else if (view === 'audiobooks') state.modal = 'audiobooks';
  else if (view === 'computer') state.modal = 'computer';
  else if (view === 'documents') state.modal = 'documents';
  else if (view === 'notepad') {
    state.modal = 'notepad';
    state.notepadFileId = params.get('file') || 'letter-1998';
  } else if (view === 'recycle') state.modal = 'recycle';
  else if (view === 'dreamscape') state.modal = 'dreamscape';
  else if (view === 'media') {
    if (!state.mediaBookId && state.library.length) {
      state.mediaBookId = jobIdentityKey(state.library[0]);
    }
    state.modal = 'media';
    state.mediaFormat = params.get('format') || 'jewel-case';
  } else if (view === 'archives') state.modal = 'archives';
  else if (view === 'mall') state.modal = 'mall';
  else if (view === 'catalog') state.modal = 'catalog';
  else if (view === 'website') {
    state.modal = 'website';
    state.websiteSubpage = params.get('sub') || 'home';
  } else if (view === 'oracle') {
    const draw = oracleDeck.next();
    state.oracleMessage = draw.message;
    state.oracleEntryNumber = draw.entryNumber;
  }

  const connErr = params.get('connectionError');
  if (connErr) {
    state.connectionError = connErr;
    state.isStartingBroker = false;
  } else if (params.get('starting') === '1') {
    state.isStartingBroker = true;
  }

  state.health = await backend.checkHealth();
  if (state.health.controllerConnected) {
    state.isStartingBroker = false;
    const [hostsRes, prefsRes] = await Promise.all([
      backend.fetchHosts(),
      backend.fetchUiPreferences(),
    ]);
    if (prefsRes && params.get('welcome_lang') !== '1' && !params.get('ui_lang')) {
      if (prefsRes.languageSelected && (prefsRes.interfaceLocale === 'it' || prefsRes.interfaceLocale === 'en')) {
        state.interfaceLocale = prefsRes.interfaceLocale;
        state.onboardingLocaleDraft = prefsRes.interfaceLocale;
        state.languageSelected = true;
        persistLocalInterfacePreference(prefsRes.interfaceLocale, true);
      } else if (state.languageSelected) {
        // Mirror previously saved localStorage locale into ui-preferences.json on upgrade
        void backend.saveUiPreferences({
          interfaceLocale: state.interfaceLocale,
          languageSelected: true,
        });
      }
    }
    if (hostsRes?.hosts) {
      state.hosts = hostsRes.hosts;
      state.selectedHostId = hostsRes.selectedHostId || state.health.hostId || 'local';
    }
    state.remoteNarrators = await backend.fetchNarrators();
    ensureHostOperationPoller();
    if (state.selectedFile && state.analysisStatus === 'idle' && getSelectedHost().state === 'ready') {
      void analyzeBook();
    }
  }

  state.voiceLibrary.manifest = await backend.fetchVoiceLibrary();
  if (typeof document !== 'undefined' && document.documentElement) {
    document.documentElement.lang = state.interfaceLocale;
  }

  const lib = await backend.fetchLibrary();
  state.library = lib.items;

  // Fetch all jobs for categorized history; only auto-restore genuinely running jobs.
  // Never auto-open historical needs_review, failed, or cancelled jobs on application startup.
  if (state.health.controllerConnected) {
    const { jobs } = await backend.fetchJobs();
    state.allJobs = jobs;
    if (!view) {
      const active = selectStartupAutoRestoreJob(jobs);
      if (active) restoreJob(active);
    }
  }

  setupViewportWatchers();
  render();
  setInterval(updateClock, 30000);
}

boot();
