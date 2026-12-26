/**
 * Backend Integration Boundary for Audiobook Studio 98 (RC14 Consolidated Edition).
 *
 * Architecture guarantees:
 * - Zero Preview Mode, zero simulated books, zero fabricated conversion timers in production code.
 * - Lightweight local controller (`127.0.0.1:<port>`) is decoupled from heavy local/remote inference runtimes.
 * - Exposes the authoritative 12-state host lifecycle and resumable local/remote provisioning APIs.
 */

import { FRONTEND_BUILD_ID } from '../buildInfo.js';

export const RELEASE_VERSION = '1.0.0-beta.1';
export const PROTOCOL_VERSION = 19;
export const VOXTRAL_ENGINE_ID = 'voxtral-tts-mlx';
export { FRONTEND_BUILD_ID };

export const NARRATION_PROFILES = {
  it: {
    language: 'it',
    id: 'voxtral-it',
    engine: VOXTRAL_ENGINE_ID,
    name: 'Voxtral Italiano',
    nativeLabel: 'Italiano',
    subtitle: 'Backend-optimized Italian narration profile',
    tooltip: 'Uses the verified Voxtral Italiano profile with linguistic compilation, chapter repair, and M4B verification.',
  },
  en: {
    language: 'en',
    id: 'voxtral-en',
    engine: VOXTRAL_ENGINE_ID,
    name: 'Voxtral English',
    nativeLabel: 'English',
    subtitle: 'Backend-optimized English narration profile',
    tooltip: 'Uses the verified Voxtral English profile with linguistic compilation, chapter repair, and M4B verification.',
  },
};

export const NARRATION_LANGUAGES = [NARRATION_PROFILES.it, NARRATION_PROFILES.en];

export const HOST_STATE_LABELS = {
  not_configured: 'Not configured',
  connecting: 'Connecting',
  installation_required: 'Installation required',
  installing: 'Installing',
  downloading_models: 'Downloading models',
  validating: 'Validating',
  qualification_required: 'Qualification required',
  qualifying: 'Qualifying',
  ready: 'Ready',
  offline: 'Offline',
  update_required: 'Update required',
  failed: 'Failed',
};

export function formatFileSize(bytes) {
  if (!bytes || bytes <= 0) return 'Not Available';
  const mb = bytes / (1024 * 1024);
  if (mb >= 1024) return `${(mb / 1024).toFixed(2)} GB`;
  return `${mb.toFixed(1)} MB`;
}

export function formatDuration(totalSeconds) {
  const s = Math.max(0, Math.floor(totalSeconds || 0));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  if (hrs > 0) {
    return `${hrs}h ${String(mins).padStart(2, '0')}m ${String(secs).padStart(2, '0')}s`;
  }
  return `${mins}m ${String(secs).padStart(2, '0')}s`;
}

export const NARRATOR_CATALOG = {
  it: [
    { id: 'original', name: 'Original', description: 'Unprocessed Voxtral Italiano voice.', available: true },
    { id: 'gravitas', name: 'Gravitas', description: 'Deep, calm, warm literary narrator.', available: true },
    { id: 'classic', name: 'Classic', description: 'Natural, brisk, articulate narrator.', available: true },
  ],
  en: [
    { id: 'neutral_male', name: 'Neutral Male', description: 'Balanced, clear male Voxtral voice (default).', available: true },
    { id: 'neutral_female', name: 'Neutral Female', description: 'Balanced, clear female Voxtral voice.', available: true },
    { id: 'casual_male', name: 'Casual Male', description: 'Warm, conversational male Voxtral voice.', available: true },
    { id: 'casual_female', name: 'Casual Female', description: 'Warm, conversational female Voxtral voice.', available: true },
    { id: 'cheerful_female', name: 'Cheerful Female', description: 'Bright, expressive female Voxtral voice.', available: true },
  ],
};

export function getDefaultNarrator(language) {
  return language === 'en' ? 'neutral_male' : 'original';
}

export function getNarratorsForLanguage(language, remoteNarrators) {
  const lang = language === 'en' ? 'en' : 'it';
  if (Array.isArray(remoteNarrators) && remoteNarrators.length > 0) {
    const filtered = remoteNarrators.filter((n) => n.language === lang);
    if (filtered.length > 0) return filtered;
  }
  return NARRATOR_CATALOG[lang];
}

export function evaluateBackendCompatibility(healthData) {
  const caps = healthData?.capabilities || {};
  const remoteRepo = String(healthData?.backendPath || healthData?.remoteRepo || '');
  const version = String(healthData?.version || '').trim();
  const legacyRepo = Boolean(remoteRepo && remoteRepo.includes('Audiobook-Studio-98-Public'));
  const unmanagedDevRepo = Boolean(
    remoteRepo &&
    !remoteRepo.includes('/backends/') &&
    !remoteRepo.includes('/backend/') &&
    /(?:^|\/)(?:Projects|Developer|Repos|git|src)\/Audiobook-Studio-98(?:\/|$)/.test(remoteRepo)
  );
  const hasNarrators = Boolean(caps.narrators && caps.narratorPreview);
  const explicitLegacy = healthData?.legacyBackend === true || healthData?.backendCompatible === false;
  const protoOk = caps.protocolVersion == null || Number(caps.protocolVersion) >= PROTOCOL_VERSION;
  const versionMismatch = Boolean(version && version !== RELEASE_VERSION && caps.protocolVersion != null && Number(caps.protocolVersion) < PROTOCOL_VERSION)
    || Boolean(version && /^1\.0\.0-rc[0-9]+(?:\.|$)/.test(version));

  if (legacyRepo || unmanagedDevRepo || !hasNarrators || explicitLegacy || !protoOk || versionMismatch) {
    let detail;
    if (legacyRepo) {
      detail = `Obsolete repository path configured (${remoteRepo}).`;
    } else if (unmanagedDevRepo) {
      detail = `Unmanaged development checkout configured (${remoteRepo}).`;
    } else if (versionMismatch) {
      detail = `Backend version ${version || 'unknown'} is older than ${RELEASE_VERSION}.`;
    } else {
      detail = healthData?.compatibilityError || `Backend ${version || 'unknown'} is missing required ${RELEASE_VERSION} capabilities.`;
    }
    return {
      compatible: false,
      updateRequired: true,
      reason: `${detail} Update the host to ${RELEASE_VERSION} in Manage Hosts (existing jobs and model caches are preserved).`,
    };
  }
  return { compatible: true, updateRequired: false, reason: null };
}

export function getNarrationProfile(language) {
  return NARRATION_PROFILES[language] || NARRATION_PROFILES.it;
}

function getApiBase() {
  if (typeof window !== 'undefined' && window.__AUDIOBOOK_STUDIO_API_BASE__) {
    return window.__AUDIOBOOK_STUDIO_API_BASE__.replace(/\/$/, '');
  }
  return null;
}

export class BackendClient {
  constructor() {
    this.apiBase = getApiBase();
    this._activeEventSource = null;
    this.activeJobId = null;
  }

  async _jsonRequest(path, options = {}) {
    if (!this.apiBase) {
      throw new Error('Local Audiobook Studio 98 controller is not connected.');
    }
    const headers = { ...(options.headers || {}) };
    if (options.body && typeof options.body === 'string' && !headers['Content-Type']) {
      headers['Content-Type'] = 'application/json';
    }
    const response = await fetch(`${this.apiBase}${path}`, {
      cache: 'no-store',
      credentials: 'same-origin',
      ...options,
      headers,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const err = new Error(data.error?.message || `Controller request failed (HTTP ${response.status}).`);
      err.code = data.error?.code;
      err.status = response.status;
      throw err;
    }
    return data;
  }

  async checkHealth() {
    if (!this.apiBase) {
      return {
        controllerConnected: false,
        connected: false,
        ready: false,
        hostState: 'offline',
        hostStateLabel: 'Controller Offline',
        explanation: 'Waiting for local Audiobook Studio 98 controller startup.',
        nextStep: { action: 'retry_controller', label: 'Retry Connection' },
        executionMode: 'local',
        host: 'This Mac',
        hostId: 'local',
        hostLabel: 'This Mac',
        version: RELEASE_VERSION,
        controllerVersion: RELEASE_VERSION,
        backendCompatible: true,
        compatibilityError: null,
        hardware: null,
        viable: false,
        viabilityReason: 'Local controller has not started yet.',
        gpuStatus: 'Controller Unavailable',
        ttsBackend: null,
        unifiedMemory: null,
        harnessRevision: null,
        narratorPreview: false,
        capabilities: {},
      };
    }

    try {
      const data = await this._jsonRequest('/api/v1/health');
      const hostConnected = data.connected !== false;
      const hostReady = Boolean(data.ready);
      const hostState = data.hostState || (hostReady ? 'ready' : (hostConnected ? 'installation_required' : 'offline'));
      const compat = hostConnected && data.capabilities && Object.keys(data.capabilities).length > 0
        ? evaluateBackendCompatibility(data)
        : { compatible: data.backendCompatible !== false, reason: data.compatibilityError || null };

      return {
        controllerConnected: true,
        controllerVersion: data.controllerVersion || data.version || RELEASE_VERSION,
        buildId: data.buildId || null,
        frontendBuildId: FRONTEND_BUILD_ID,
        controllerBuildId: data.controllerBuildId || data.buildId || null,
        backendBuildId: data.backendBuildId || data.buildId || null,
        protocolVersion: data.protocolVersion || PROTOCOL_VERSION,
        connected: hostConnected,
        ready: hostReady && compat.compatible,
        hostState: !compat.compatible && hostConnected ? 'update_required' : hostState,
        hostStateLabel: HOST_STATE_LABELS[!compat.compatible && hostConnected ? 'update_required' : hostState] || data.hostStateLabel || 'Ready',
        subState: data.subState || null,
        stages: data.stages || null,
        failureTelemetry: data.failureTelemetry || null,
        lowMemory4BitReady: Boolean(data.lowMemory4BitReady),
        selectedQuantization: data.selectedQuantization || data.quantizationTier || '6bit',
        quantizationTier: data.quantizationTier || '6bit',
        executionProfile: data.executionProfile || 'standard',
        modelRepo: data.modelRepo || null,
        modelRevision: data.modelRevision || null,
        explanation: (!compat.compatible && compat.reason) || data.explanation || data.viabilityReason || 'Ready.',
        nextStep: data.nextStep || { action: 'none', label: '' },
        canRetry: Boolean(data.canRetry),
        operation: data.operation || null,
        diagnostics: data.diagnostics || {},
        executionMode: data.executionMode || 'local',
        host: data.host || data.remoteHost || 'This Mac',
        hostId: data.hostId || 'local',
        hostLabel: data.hostLabel || data.host || 'This Mac',
        remoteRepo: data.backendPath || data.remoteRepo || null,
        backendPath: data.backendPath || data.remoteRepo || null,
        version: data.version || RELEASE_VERSION,
        backendCompatible: compat.compatible,
        compatibilityError: compat.reason,
        hardware: data.hardware || null,
        viable: Boolean(hostReady && compat.compatible && data.viable !== false),
        viabilityReason: data.viabilityReason || data.explanation || null,
        gpuStatus: data.gpuStatus || (hostReady ? 'Voxtral TTS Ready (MLX Metal)' : (HOST_STATE_LABELS[hostState] || 'Not Ready')),
        ttsBackend: data.ttsBackend || (hostReady ? 'Voxtral 4B TTS (6-bit) (MLX Metal)' : 'Not Ready'),
        unifiedMemory: data.unifiedMemory || (data.hardware?.ramGb ? `${data.hardware.ramGb} GB Unified Memory` : null),
        harnessRevision: data.harnessRevision || data.revision || data.version || RELEASE_VERSION,
        narratorPreview: true,
        capabilities: data.capabilities || {},
      };
    } catch (err) {
      return {
        controllerConnected: false,
        connected: false,
        ready: false,
        hostState: 'offline',
        hostStateLabel: 'Offline',
        explanation: err.message || 'Could not reach the local Studio 98 controller.',
        nextStep: { action: 'retry_controller', label: 'Retry Connection' },
        executionMode: 'local',
        host: 'This Mac',
        hostId: 'local',
        hostLabel: 'This Mac',
        error: err.message,
        gpuStatus: 'Disconnected',
        ttsBackend: null,
        unifiedMemory: null,
        harnessRevision: null,
        narratorPreview: false,
        capabilities: {},
      };
    }
  }

  async fetchJobs() {
    if (!this.apiBase) return { jobs: [] };
    try {
      const data = await this._jsonRequest('/api/v1/jobs');
      const jobs = Array.isArray(data.jobs) ? data.jobs : [];
      return { jobs };
    } catch (err) {
      return { jobs: [], error: err.message };
    }
  }

  async fetchLibrary() {
    if (!this.apiBase) return { items: [] };
    const { jobs, error } = await this.fetchJobs();
    if (error) return { items: [], error };
    const items = jobs
      .filter((j) => j.status === 'completed_verified' || j.delivery?.verified)
      .map((j) => ({
        id: j.jobId,
        title: j.title || j.analysis?.title || j.jobId,
        author: j.author || j.analysis?.author || 'Unknown Author',
        language: j.language || 'it',
        narrator: j.narrator || null,
        hostId: j.hostId || 'local',
        hostLabel: j.hostLabel || 'This Mac',
        executionMode: j.executionMode || 'local',
        profile: j.profile?.name || j.profileId || getNarrationProfile(j.language).name,
        chapters: j.analysis?.chapterCount || j.progress?.totalChapters || null,
        durationSeconds: j.artifact?.durationSeconds || j.delivery?.durationSeconds || 0,
        fileSizeBytes: j.artifact?.sizeBytes || j.delivery?.sizeBytes || 0,
        completedAt: j.delivery?.completedAt || j.updatedAt || null,
        outputPath: j.delivery?.outputPath || 'Not Available',
        sha256: j.delivery?.sha256 || j.artifact?.sha256 || null,
        verified: Boolean(j.delivery?.verified || j.status === 'completed_verified'),
        coverPalette: j.language === 'en' ? ['#4a1c6e', '#e04fb8', '#38d3e3'] : ['#7ec4cf', '#b88cc9', '#f7d6e6'],
      }));
    return { items };
  }

  async runLibraryAction(book, action) {
    const native = typeof window !== 'undefined' ? window.__STUDIO98_NATIVE__ : null;
    if (native && action === 'open-finder' && book.outputPath) {
      const res = await native.invoke('openInFinder', { path: book.outputPath });
      return res?.ok
        ? { ok: true, message: `Revealed ${book.title} in Finder.` }
        : { ok: false, message: `Could not locate ${book.outputPath} on this Mac.` };
    }
    if (native && action === 'open-books' && book.outputPath) {
      const res = await native.invoke('openInAppleBooks', { path: book.outputPath });
      return res?.ok
        ? { ok: true, message: `Opened ${book.title} in Apple Books.` }
        : { ok: false, message: `Could not open ${book.outputPath} in Apple Books.` };
    }
    if (!this.apiBase) {
      return { ok: false, message: 'Connect to the local Studio 98 controller to access verified audiobooks.' };
    }
    if (action === 'download') {
      const url = `${this.apiBase}/api/v1/jobs/${encodeURIComponent(book.id)}/artifact`;
      window.open(url, '_blank', 'noopener');
      return { ok: true, message: `Downloading verified M4B artifact for ${book.title}.` };
    }
    return {
      ok: false,
      message: `Open ${book.outputPath} directly in Finder or Apple Books.`,
    };
  }

  getNarratorPreviewUrl(language, narratorId) {
    if (!this.apiBase) return null;
    const lang = language === 'en' ? 'en' : 'it';
    const narrator = narratorId || getDefaultNarrator(lang);
    return `${this.apiBase}/api/v1/preview?language=${encodeURIComponent(lang)}&narrator=${encodeURIComponent(narrator)}`;
  }

  getVoiceLibraryAudioUrl(language, narratorId) {
    const lang = language === 'en' ? 'en' : 'it';
    const narrator = narratorId || getDefaultNarrator(lang);
    if (this.apiBase) {
      return `${this.apiBase}/api/v1/voice-library/audio?language=${encodeURIComponent(lang)}&narrator=${encodeURIComponent(narrator)}`;
    }
    return `./src/assets/voice-library/${encodeURIComponent(lang)}_${encodeURIComponent(narrator)}.m4a`;
  }

  async fetchVoiceLibrary() {
    if (this.apiBase) {
      try {
        return await this._jsonRequest('/api/v1/voice-library');
      } catch {
        // fall through to bundled static JSON
      }
    }
    try {
      const resp = await fetch('./src/assets/voice-library/voice-library.json', { cache: 'no-store' });
      if (resp.ok) return await resp.json();
    } catch {
      // ignore offline test environments without fetch
    }
    return null;
  }

  async fetchUiPreferences() {
    if (!this.apiBase) return null;
    try {
      return await this._jsonRequest('/api/v1/ui-preferences');
    } catch {
      return null;
    }
  }

  async saveUiPreferences(payload) {
    if (!this.apiBase) return null;
    try {
      return await this._jsonRequest('/api/v1/ui-preferences', {
        method: 'POST',
        body: JSON.stringify(payload || {}),
      });
    } catch {
      return null;
    }
  }

  async fetchHosts() {
    if (!this.apiBase) {
      return { selectedHostId: 'local', hosts: [] };
    }
    try {
      return await this._jsonRequest('/api/v1/hosts');
    } catch {
      return null;
    }
  }

  async inspectLocalHost() {
    return this._jsonRequest('/api/v1/hosts/local/inspect');
  }

  async selectHost(hostId) {
    return this._jsonRequest('/api/v1/hosts/select', {
      method: 'POST',
      body: JSON.stringify({ hostId }),
    });
  }

  async upsertHost(payload) {
    return this._jsonRequest('/api/v1/hosts', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  }

  async discoverRemoteSsh() {
    if (!this.apiBase) return { aliases: [], pairingPublicKey: '' };
    try {
      return await this._jsonRequest('/api/v1/hosts/remote/discover');
    } catch {
      return { aliases: [], pairingPublicKey: '' };
    }
  }

  async prepareRemoteHost(payload) {
    return this._jsonRequest('/api/v1/hosts/remote/prepare', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  }

  async connectRemoteHost(payload) {
    return this._jsonRequest('/api/v1/hosts/remote/connect', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  }

  async provisionHost(hostId = 'local', { repair = false } = {}) {
    const route = hostId === 'local'
      ? '/api/v1/hosts/local/provision'
      : `/api/v1/hosts/${encodeURIComponent(hostId)}/provision`;
    return this._jsonRequest(route, {
      method: 'POST',
      body: JSON.stringify({ repair }),
    });
  }

  async cancelHostProvision(hostId = 'local') {
    return this._jsonRequest(`/api/v1/hosts/${encodeURIComponent(hostId)}/cancel-provision`, {
      method: 'POST',
    });
  }

  async removeHost(hostId) {
    return this._jsonRequest(`/api/v1/hosts/${encodeURIComponent(hostId)}`, {
      method: 'DELETE',
    });
  }

  async testHost(hostId) {
    return this._jsonRequest(`/api/v1/hosts/${encodeURIComponent(hostId)}/test`, {
      method: 'POST',
    });
  }

  async qualifyLocalHost({ asyncRun = true, quantization = null } = {}) {
    const payload = { async: asyncRun };
    if (quantization) payload.quantization = quantization;
    return this._jsonRequest('/api/v1/hosts/local/qualify', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  }

  async generateLocalSamples() {
    return this._jsonRequest('/api/v1/hosts/local/samples', {
      method: 'POST',
    });
  }

  async enableLowMemory4BitProfile(quantization = '4bit') {
    return this._jsonRequest('/api/v1/hosts/local/low-memory-profile', {
      method: 'POST',
      body: JSON.stringify({ confirmQuantization: quantization }),
    });
  }

  async installVoiceDsp(hostId, acceptLicenses = true) {
    const target = encodeURIComponent(hostId || 'local');
    return this._jsonRequest(`/api/v1/hosts/${target}/voice-dsp`, {
      method: 'POST',
      body: JSON.stringify({ acceptLicenses: Boolean(acceptLicenses) }),
    });
  }

  async fetchNarrators(language = null) {
    if (!this.apiBase) return getNarratorsForLanguage(language);
    try {
      const q = language ? `?language=${encodeURIComponent(language)}` : '';
      const data = await this._jsonRequest(`/api/v1/narrators${q}`);
      return Array.isArray(data.narrators) ? data.narrators : null;
    } catch {
      return null;
    }
  }

  startJob(jobConfig, callbacks) {
    this.cancelActiveJob();
    if (!this.apiBase) {
      callbacks.onError(new Error('Connect to a Ready processing host before starting conversion.'));
      return;
    }
    return this._startRemoteJob(jobConfig, callbacks);
  }

  disconnectStream() {
    if (this._activeEventSource) {
      this._activeEventSource.close();
      this._activeEventSource = null;
    }
  }

  async cancelActiveJob() {
    const jobId = this.activeJobId;
    this.disconnectStream();
    this.activeJobId = null;
    if (this.apiBase && jobId) {
      try {
        await this._jsonRequest(`/api/v1/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' });
      } catch {
        // Best-effort cancellation receipt
      }
    }
  }

  attachToRemoteJob(jobId, callbacks) {
    this.disconnectStream();
    this.activeJobId = jobId;
    const es = new EventSource(`${this.apiBase}/api/v1/jobs/${encodeURIComponent(jobId)}/events`);
    this._activeEventSource = es;

    es.onmessage = (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        if (payload.type === 'progress') callbacks.onProgress(payload);
        else if (payload.type === 'log') callbacks.onLog(payload.line);
        else if (payload.type === 'complete') {
          es.close();
          this._activeEventSource = null;
          this.activeJobId = null;
          callbacks.onComplete(payload.result);
        } else if (payload.type === 'error') {
          es.close();
          this._activeEventSource = null;
          this.activeJobId = null;
          const error = new Error(payload.message || 'Conversion stopped');
          error.jobId = jobId;
          error.diagnostics = payload.diagnostics;
          error.verification = payload.verification;
          callbacks.onError(error);
        }
      } catch (parseErr) {
        callbacks.onLog(`[WARN] Unparseable backend event: ${parseErr.message}`);
      }
    };

    es.onerror = () => {
      callbacks.onLog('[WARN] Connection to processing host interrupted; waiting to reconnect...');
    };
  }

  async analysisRequest(path, options = {}) {
    return this._jsonRequest(`/api/v1${path}`, options);
  }

  async stageBook(file, language, signal, { title, author, narrator, hostId } = {}) {
    const form = new FormData();
    form.append('file', file);
    const lang = getNarrationProfile(language).language;
    form.append('language', lang);
    form.append('narrator', narrator || getDefaultNarrator(lang));
    if (hostId) form.append('hostId', hostId);
    if (title) form.append('title', title);
    if (author) form.append('author', author);
    const { jobId } = await this.analysisRequest('/uploads', { method: 'POST', body: form, signal });
    return this.fetchBookAnalysis(jobId, signal);
  }

  async fetchBookAnalysis(jobId, signal) {
    const jobPath = `/jobs/${encodeURIComponent(jobId)}`;
    const path = `${jobPath}/analysis`;
    let result;
    for (let attempt = 0; ; attempt += 1) {
      try {
        result = await this.analysisRequest(path, { signal });
        break;
      } catch (error) {
        if (error.code !== 'analysis_pending' || attempt >= 120) throw error;
        await new Promise((resolve) => setTimeout(resolve, 1000));
        signal?.throwIfAborted();
      }
    }

    const { metadata, analysis, fieldCounts } = result;
    if (!/^[a-f0-9]{64}$/.test(metadata?.analysisSha256 || '') || !analysis) {
      throw new Error('The Studio backend must be updated to provide a verified chapter analysis.');
    }
    for (const field of ['chapters', 'source_spans', 'anomalies']) {
      if (Array.isArray(analysis[field])) continue;
      const count = fieldCounts?.[field];
      if (!Number.isSafeInteger(count) || count < 0) throw new Error('Incomplete chapter analysis response.');
      const rows = [];
      while (rows.length < count) {
        const page = await this.analysisRequest(`${path}?field=${field}&offset=${rows.length}`, { signal });
        const items = page.analysis?.[field];
        if (
          page.metadata?.analysisSha256 !== metadata.analysisSha256 ||
          page.fieldCounts?.[field] !== count ||
          !Array.isArray(items) ||
          !items.length ||
          rows.length + items.length > count
        ) {
          throw new Error('Book analysis changed or returned an incomplete page. Analyze the book again.');
        }
        rows.push(...items);
        if (page.nextOffset !== (rows.length < count ? rows.length : null)) {
          throw new Error('The backend returned an invalid chapter analysis offset.');
        }
      }
      analysis[field] = rows;
    }
    return { jobId, metadata, analysis, coverUrl: metadata.embeddedCover ? `${this.apiBase}/api/v1${jobPath}/cover` : null };
  }

  async fetchSectionText(jobId, sectionIndex, signal) {
    return this.analysisRequest(`/jobs/${encodeURIComponent(jobId)}/section-text?section=${encodeURIComponent(sectionIndex)}`, { signal });
  }

  async _startRemoteJob(jobConfig, callbacks) {
    try {
      const { uploadId, analysisSha256, chapterSelection } = jobConfig;
      if (!uploadId || !analysisSha256) throw new Error('Analyze the book before starting conversion.');
      const { jobId, sourceUploadId } = await this.analysisRequest('/jobs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ uploadId, analysisSha256, chapterSelection }),
      });
      if (jobId !== uploadId && (sourceUploadId !== uploadId || !/^[a-f0-9]{64}$/.test(jobId))) {
        throw new Error('The backend returned a different job from the analyzed upload.');
      }
      this.attachToRemoteJob(jobId, callbacks);
    } catch (err) {
      callbacks.onError(err);
    }
  }
}

export const ACTIVE_JOB_STATUSES = new Set([
  'queued',
  'analyzing',
  'synthesizing',
  'verifying',
  'recovering',
  'assembling',
  'remote_ready',
]);

export function jobIdentityKey(job) {
  const hostId = String(job?.hostId || 'local').trim() || 'local';
  const jobId = String(job?.jobId || job?.id || '').trim();
  return `${hostId}::${jobId}`;
}

export function categorizeJobs(jobs = [], archivedKeys = []) {
  const archivedSet = archivedKeys instanceof Set ? archivedKeys : new Set(archivedKeys || []);
  const active = [];
  const completed = [];
  const attention = [];
  const archived = [];

  for (const job of jobs || []) {
    if (!job || !job.jobId) continue;
    const key = jobIdentityKey(job);
    const status = String(job.status || '');
    if (ACTIVE_JOB_STATUSES.has(status)) {
      active.push(job);
    } else if (archivedSet.has(key)) {
      archived.push(job);
    } else if (status === 'completed_verified' || job.delivery?.verified) {
      completed.push(job);
    } else if (['needs_review', 'failed', 'cancelled'].includes(status)) {
      attention.push(job);
    }
  }
  return { active, completed, attention, archived };
}

export function selectStartupAutoRestoreJob(jobs = []) {
  // Only restore genuinely running jobs on application startup.
  // Never auto-open historical needs_review, failed, cancelled, or completed jobs.
  return (jobs || []).find((job) => job && job.jobId && ACTIVE_JOB_STATUSES.has(String(job.status || ''))) || null;
}
