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

test('Built macOS .app bundle structure and release manifest are valid', () => {
  const appDir = path.join(ROOT_DIR, 'dist/Audiobook Studio 98.app');
  const manifestPath = path.join(ROOT_DIR, 'dist/release-manifest.json');
  assert.ok(fs.existsSync(path.join(appDir, 'Contents/MacOS/AudiobookStudio98')), 'Missing compiled macOS binary');
  assert.ok(fs.existsSync(path.join(appDir, 'Contents/Resources/AppIcon.icns')), 'Missing AppIcon.icns');
  assert.ok(fs.existsSync(path.join(appDir, 'Contents/Resources/ui/index.html')), 'Missing bundled UI index.html');
  assert.ok(fs.existsSync(path.join(appDir, 'Contents/Info.plist')), 'Missing Info.plist');
  assert.ok(fs.existsSync(manifestPath), 'Missing release-manifest.json');

  const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
  assert.equal(manifest.appName, 'Audiobook Studio 98');
  assert.equal(manifest.edition, 'Luca Alberti Edition');
  assert.equal(manifest.architecture, 'arm64');
  assert.ok(manifest.binarySha256 && manifest.binarySha256.length === 64);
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
