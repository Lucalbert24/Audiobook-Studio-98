import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';

const ROOT_DIR = path.resolve(path.dirname(new URL(import.meta.url).pathname), '../..');

function createMockCodexApiV1() {
  let cancelCalledFor = null;
  let lastUploadFields = null;

  const server = http.createServer((req, res) => {
    const url = req.url || '/';

    if (req.method === 'GET' && url === '/api/v1/health') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(
        JSON.stringify({
          host: 'studio-server',
          ready: true,
          ttsBackend: 'Voxtral 4B TTS (6-bit) (MLX Metal)',
          unifiedMemory: '16 GB Unified Memory',
          harnessRevision: 'c44519c',
          capabilities: { narratorPreview: true },
        })
      );
      return;
    }

    if (req.method === 'GET' && url === '/api/v1/profiles') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(
        JSON.stringify({
          profiles: [
            { id: 'voxtral-it', language: 'it', version: 1 },
            { id: 'voxtral-en', language: 'en', version: 1 },
          ],
        })
      );
      return;
    }

    if (req.method === 'GET' && url === '/api/v1/jobs') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(
        JSON.stringify({
          jobs: [
            {
              jobId: 'job-verified-001',
              status: 'completed_verified',
              title: 'Il Giardino delle Lanterne',
              author: 'Studio 98',
              language: 'it',
              profileId: 'voxtral-it',
              delivery: {
                verified: true,
                outputPath: '/fixture/Desktop/The_Harbour.m4b',
                sha256: '7dd00a4bc3dc0cd5fa64f5d252cc2b606d35ed98ba757db345158b66fafe51a7',
                durationSeconds: 4136,
                sizeBytes: 42100000,
              },
            },
          ],
        })
      );
      return;
    }

    if (req.method === 'POST' && url === '/api/v1/jobs') {
      const chunks = [];
      req.on('data', (c) => chunks.push(c));
      req.on('end', () => {
        lastUploadFields = Buffer.concat(chunks).toString('utf8');
        res.writeHead(202, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ jobId: 'job-mock-42', profileId: 'voxtral-it' }));
      });
      return;
    }

    if (req.method === 'POST' && url === '/api/v1/jobs/job-mock-42/cancel') {
      cancelCalledFor = 'job-mock-42';
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ jobId: 'job-mock-42', status: 'cancelled' }));
      return;
    }

    if (req.method === 'GET' && url === '/api/v1/jobs/job-mock-42/events') {
      res.writeHead(200, {
        'Content-Type': 'text/event-stream',
        'Cache-Control': 'no-cache',
      });
      res.write(
        'id: 1\ndata: ' +
          JSON.stringify({
            type: 'progress',
            stageKey: 'synthesize',
            stageLabel: 'Generating narration',
            progress: 50,
            currentChapter: 2,
            totalChapters: 4,
          }) +
          '\n\n'
      );
      res.write(
        'id: 2\ndata: ' +
          JSON.stringify({
            type: 'complete',
            result: {
              jobId: 'job-mock-42',
              status: 'completed_verified',
              verified: true,
              outputPath: '/fixture/Desktop/Sample.m4b',
              sha256: 'abc123',
              durationSeconds: 1200,
            },
          }) +
          '\n\n'
      );
      res.end();
      return;
    }

    res.writeHead(404, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ error: { code: 'not_found', message: 'Route not found' } }));
  });

  return {
    server,
    getCancelCalledFor: () => cancelCalledFor,
    getLastUploadFields: () => lastUploadFields,
  };
}

test('Mock Codex API v1 integration: health, Voxtral profiles, library mapping, SSE completion & explicit cancel', async () => {
  const mock = createMockCodexApiV1();
  await new Promise((resolve) => mock.server.listen(0, '127.0.0.1', resolve));
  const { port } = mock.server.address();
  const base = `http://127.0.0.1:${port}`;

  try {
    // Health
    const health = await (await fetch(`${base}/api/v1/health`)).json();
    assert.equal(health.host, 'studio-server');
    assert.equal(health.capabilities.narratorPreview, true);

    // Profiles (Voxtral-only)
    const prof = await (await fetch(`${base}/api/v1/profiles`)).json();
    assert.deepEqual(
      prof.profiles.map((p) => p.id),
      ['voxtral-it', 'voxtral-en']
    );

    // Jobs & verified library
    const jobsRes = await (await fetch(`${base}/api/v1/jobs`)).json();
    assert.equal(jobsRes.jobs.length, 1);
    assert.equal(jobsRes.jobs[0].status, 'completed_verified');
    assert.equal(jobsRes.jobs[0].delivery.verified, true);

    // Submit job + verify SSE stream emits progress & verified complete frame
    const form = new FormData();
    form.append('title', 'Sample Book');
    form.append('language', 'it');
    const postRes = await (await fetch(`${base}/api/v1/jobs`, { method: 'POST', body: form })).json();
    assert.equal(postRes.jobId, 'job-mock-42');
    assert.ok(mock.getLastUploadFields().includes('Sample Book'));

    const sseText = await (await fetch(`${base}/api/v1/jobs/job-mock-42/events`)).text();
    assert.ok(sseText.includes('"type":"progress"'));
    assert.ok(sseText.includes('"status":"completed_verified"'));

    // Explicit cancellation endpoint
    const cancelRes = await (await fetch(`${base}/api/v1/jobs/job-mock-42/cancel`, { method: 'POST' })).json();
    assert.equal(cancelRes.status, 'cancelled');
    assert.equal(mock.getCancelCalledFor(), 'job-mock-42');
  } finally {
    mock.server.close();
  }
});

test('Production adapter follows analysis pages and starts the same staged job and receipt', async (t) => {
  const { BackendClient } = await import('../src/api/backendAdapter.js');
  const client = new BackendClient();
  client.apiBase = 'http://127.0.0.1:8080';
  const analysisSha256 = 'a'.repeat(64);
  const metadata = { title: 'The Harbour', analysisSha256, embeddedCover: true };
  const fieldCounts = { chapters: 2, source_spans: 1, anomalies: 0 };
  const calls = [];
  t.mock.method(globalThis, 'fetch', async (input, options) => {
    const url = new URL(input);
    calls.push([url.pathname + url.search, options]);
    if (url.pathname === '/api/v1/uploads') return Response.json({ jobId: 'staged' });
    if (url.pathname === '/api/v1/jobs') return Response.json({ jobId: 'staged' });
    if (!url.search) return Response.json({ metadata, analysis: { included_words: 50 }, fieldCounts });
    const field = url.searchParams.get('field');
    const offset = Number(url.searchParams.get('offset'));
    const nextOffset = offset + 1 < fieldCounts[field] ? offset + 1 : null;
    return Response.json({ metadata, fieldCounts, nextOffset, analysis: { [field]: [{ offset }] } });
  });

  const book = new File(['Original text.'], 'book.txt');
  const completed = await client.stageBook(book, 'en');
  assert.equal(completed.metadata.title, 'The Harbour');
  assert.deepEqual(completed.analysis.chapters, [{ offset: 0 }, { offset: 1 }]);
  assert.deepEqual(completed.analysis.source_spans, [{ offset: 0 }]);
  assert.deepEqual(completed.analysis.anomalies, []);
  assert.equal(completed.coverUrl, 'http://127.0.0.1:8080/api/v1/jobs/staged/cover');
  assert.equal(calls[0][1].body.get('language'), 'en');
  assert.equal(calls[0][1].body.get('file').name, 'book.txt');

  const attach = t.mock.method(client, 'attachToRemoteJob', () => {});
  await client.startJob({ uploadId: completed.jobId, analysisSha256 }, { onError: assert.fail });
  assert.equal(attach.mock.calls[0].arguments[0], 'staged');
  assert.deepEqual(JSON.parse(calls.at(-1)[1].body), { uploadId: 'staged', analysisSha256 });
});

test('Production adapter rejects analysis pages from a different receipt', async (t) => {
  const { BackendClient } = await import('../src/api/backendAdapter.js');
  const client = new BackendClient();
  client.apiBase = 'http://127.0.0.1:8080';
  t.mock.method(globalThis, 'fetch', async (input) => {
    const isPage = new URL(input).search !== '';
    return Response.json({
      metadata: { analysisSha256: (isPage ? 'b' : 'a').repeat(64) },
      analysis: isPage ? { chapters: [{ title: 'Unexpected chapter' }] } : {},
      fieldCounts: { chapters: 1 },
      nextOffset: null,
    });
  });
  await assert.rejects(client.fetchBookAnalysis('staged'), /Book analysis changed/);
});

test('F09: cancelActiveJob retains job reference on failed cancel POST and clears on acknowledgement', async (t) => {
  const { BackendClient } = await import('../src/api/backendAdapter.js');
  const client = new BackendClient();
  client.apiBase = 'http://127.0.0.1:8080';
  client.activeJobId = 'a'.repeat(64);
  let shouldFail = true;
  t.mock.method(globalThis, 'fetch', async () => {
    if (shouldFail) return Response.json({ error: { code: 'unavailable', message: 'Host offline' } }, { status: 503 });
    return Response.json({ jobId: 'a'.repeat(64), status: 'cancelled' });
  });

  await assert.rejects(client.cancelActiveJob({ hostId: 'remote:mac' }), /Host offline/);
  assert.equal(client.activeJobId, 'a'.repeat(64));

  shouldFail = false;
  const receipt = await client.cancelActiveJob({ hostId: 'remote:mac' });
  assert.equal(receipt.status, 'cancelled');
  assert.equal(client.activeJobId, null);
});

test('F09: cancelActiveJob during async start cancels late jobId instead of attaching', async (t) => {
  const { BackendClient } = await import('../src/api/backendAdapter.js');
  const client = new BackendClient();
  client.apiBase = 'http://127.0.0.1:8080';
  const jobId = 'b'.repeat(64);
  const calls = [];
  let releaseStart;
  const startGate = new Promise((resolve) => { releaseStart = resolve; });

  t.mock.method(globalThis, 'fetch', async (input) => {
    const url = new URL(input);
    calls.push(url.pathname + url.search);
    if (url.pathname === '/api/v1/jobs') {
      await startGate;
      return Response.json({ jobId, sourceUploadId: jobId });
    }
    return Response.json({ jobId, status: 'cancelled' });
  });

  const attach = t.mock.method(client, 'attachToRemoteJob', () => {});
  const startPromise = client._startRemoteJob(
    { uploadId: jobId, analysisSha256: 'c'.repeat(64), hostId: 'remote:mac' },
    { onError: assert.fail }
  );
  const pending = await client.cancelActiveJob({ hostId: 'remote:mac' });
  assert.equal(pending.status, 'cancel_pending');
  releaseStart();
  await startPromise;

  assert.equal(attach.mock.calls.length, 0);
  assert.deepEqual(calls, ['/api/v1/jobs', `/api/v1/jobs/${jobId}/cancel?hostId=remote%3Amac`]);
});

test('F13: saveUiPreferences serializes rapid writes in FIFO order', async (t) => {
  const { BackendClient } = await import('../src/api/backendAdapter.js');
  const client = new BackendClient();
  client.apiBase = 'http://127.0.0.1:8080';
  const order = [];
  t.mock.method(globalThis, 'fetch', async (_input, options) => {
    const { interfaceLocale } = JSON.parse(options.body);
    order.push(`start:${interfaceLocale}`);
    await new Promise((r) => setTimeout(r, interfaceLocale === 'it' ? 25 : 2));
    order.push(`end:${interfaceLocale}`);
    return Response.json({ interfaceLocale });
  });

  await Promise.all([
    client.saveUiPreferences({ interfaceLocale: 'it' }),
    client.saveUiPreferences({ interfaceLocale: 'en' }),
  ]);
  assert.deepEqual(order, ['start:it', 'end:it', 'start:en', 'end:en']);
});

test('F09: late cancel reply never detaches a newer monitor and failed cancel-during-start retains jobId and stream', async () => {
  const { BackendClient } = await import('../src/api/backendAdapter.js');
  const prevES = globalThis.EventSource;
  globalThis.EventSource = class {
    constructor(url) { this.url = url; this.closed = false; }
    close() { this.closed = true; }
  };
  try {
    const j = '1'.repeat(64);
    const config = { uploadId: j, analysisSha256: 'a'.repeat(64), hostId: 'remote:mac', narrator: 'classic' };

    // 1. Failed cancel during async start preserves activeJobId, connected stream, and err.jobId.
    const errors = [];
    const c = new BackendClient();
    c.apiBase = 'http://127.0.0.1:8080';
    let releaseStart;
    c.analysisRequest = async () => new Promise((r) => { releaseStart = r; });
    c._jsonRequest = async () => { throw new Error('injected offline'); };
    const started = c.startJob(config, { onError: (e) => errors.push(e) });
    const pending = await c.cancelActiveJob({ hostId: 'remote:mac' });
    assert.equal(pending.status, 'cancel_pending');
    assert.equal(typeof pending.completion?.then, 'function');
    releaseStart({ jobId: j, hostId: 'remote:mac' });
    await started;
    assert.equal(errors.length, 1);
    assert.equal(errors[0].jobId, j);
    assert.equal(c.activeJobId, j);
    assert.equal(Boolean(c._activeEventSource), true);

    // 2. Starting a new job while previous cancel fails produces zero unhandled rejections.
    let unhandled = 0;
    const onUnhandled = () => { unhandled += 1; };
    process.on('unhandledRejection', onUnhandled);
    c.activeJobId = 'previous';
    c.activeHostId = 'local';
    c.analysisRequest = async () => ({ jobId: j, hostId: 'remote:mac' });
    await c.startJob(config, { onError: () => {} });
    await new Promise((r) => setImmediate(r));
    process.off('unhandledRejection', onUnhandled);
    assert.equal(unhandled, 0);

    // 3. Explicit cancel on old session resolving AFTER new same-digest session starts never clears new monitor.
    const race = new BackendClient();
    race.apiBase = 'http://127.0.0.1:8080';
    const resolvers = [];
    race._jsonRequest = () => new Promise((r) => { resolvers.push(r); });
    race.analysisRequest = async () => ({ jobId: j, hostId: 'remote:mac' });
    race.attachToRemoteJob(j, { onError: () => {} }, { hostId: 'local' });
    const oldCancel = race.cancelActiveJob({ hostId: 'local' });
    await race.startJob(config, { onError: () => {} });
    assert.equal(race.activeJobId, j);
    assert.equal(race.activeHostId, 'remote:mac');
    assert.equal(Boolean(race._activeEventSource), true);
    resolvers.forEach((r) => r({ status: 'cancelled', hostId: 'local' }));
    await oldCancel;
    assert.equal(race.activeJobId, j);
    assert.equal(race.activeHostId, 'remote:mac');
    assert.equal(Boolean(race._activeEventSource), true);
  } finally {
    globalThis.EventSource = prevES;
  }
});

test('F12: evaluateBackendCompatibility rejects protocol below PROTOCOL_VERSION even if backendCompatible is true', async () => {
  const { evaluateBackendCompatibility } = await import('../src/api/backendAdapter.js');
  const res = evaluateBackendCompatibility({
    backendCompatible: true,
    version: '1.0.0-beta.1',
    capabilities: { protocolVersion: 18, narrators: true, narratorPreview: true },
  });
  assert.equal(res.compatible, false);
  assert.equal(res.updateRequired, true);
});

test('F13 & F01/F02: stale host poll cannot overwrite newer selection and startConversion forwards hostId and narrator', async () => {
  const fs = await import('node:fs');
  const vm = await import('node:vm');
  const src = fs.readFileSync(new URL('../src/main.js', import.meta.url), 'utf8');
  const extractFn = (marker, endMarker) => {
    const start = src.indexOf(marker);
    assert.ok(start >= 0, `Missing ${marker}`);
    const end = src.indexOf(endMarker, start);
    assert.ok(end > start, `Missing ${endMarker}`);
    return src.slice(start, end);
  };
  const selectSrc = extractFn('const selectProcessingHost = async (nextHost) => {', '\n  const triggerHostProvision');
  const refreshSrc = extractFn('async function refreshHostsAndHealth() {', '\nfunction hasActiveHostOperation()');
  const startSrc = extractFn('function startConversion() {', '\nfunction updateClock()');

  const startedConfigs = [];
  const state = {
    selectedHostId: 'local',
    remoteNarrators: ['local'],
    language: 'it',
    narrator: 'classic',
    bookAnalysis: { hostId: 'remote:mac', jobId: '1'.repeat(64), metadata: { analysisSha256: 'c'.repeat(64) } },
    chapterSelection: {},
    health: {},
  };
  let respondOldPoll;
  const delayed = new Promise((r) => { respondOldPoll = r; });
  const backend = {
    fetchHosts: async () => delayed,
    checkHealth: async () => ({ controllerConnected: true, ready: true, hostId: state.selectedHostId }),
    selectHost: async (id) => ({ hosts: [{ id }], selectedHostId: id }),
    fetchNarrators: async () => [state.selectedHostId],
    startJob: (cfg) => startedConfigs.push(cfg),
  };
  const noop = () => {};
  const env = {
    state,
    backend,
    getSelectedHost: () => ({ state: 'ready', id: state.selectedHostId, label: state.selectedHostId }),
    render: noop,
    ensureHostOperationPoller: noop,
    canConvert: () => true,
    clearAutoCloseTimer: noop,
    getNarrationProfile: () => ({ language: 'it', name: 'Voxtral Italiano' }),
    includedEditorialChapters: () => [1],
  };
  vm.createContext(env);
  vm.runInContext([selectSrc, refreshSrc, startSrc, 'this.choose = selectProcessingHost;'].join('\n'), env);

  const stalePoll = env.refreshHostsAndHealth();
  await new Promise((r) => setImmediate(r));
  await env.choose('remote:mac');
  assert.equal(state.selectedHostId, 'remote:mac');

  env.startConversion();
  assert.equal(startedConfigs.length, 1);
  assert.equal(startedConfigs[0].hostId, 'remote:mac');
  assert.equal(startedConfigs[0].narrator, 'classic');

  respondOldPoll({ hosts: [{ id: 'local' }], selectedHostId: 'local' });
  await stalePoll;
  assert.equal(state.selectedHostId, 'remote:mac');
  assert.equal(state.health.hostId, 'remote:mac');
  assert.deepEqual(state.remoteNarrators, ['remote:mac']);
});
