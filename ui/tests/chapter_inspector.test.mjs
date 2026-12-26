import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const MAIN_JS = path.resolve(__dirname, '../src/main.js');

test('RC8 chapterInspector renders real analysis schema without ReferenceError', () => {
  const source = fs.readFileSync(MAIN_JS, 'utf8');
  // Strip ES module import/export statements to evaluate chapterInspector helpers in a lightweight VM
  const stripped = source
    .replace(/^import\s+[\s\S]*?;\s*$/gm, '')
    .replace(/^export\s+/gm, '');

  const stub = {
    production: true,
    DEFAULT_SAMPLE_CHAPTERS: [{ title: 'Sample 1', words: 100 }],
    escapeHtml: (v) => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'),
    formatDuration: (s) => `${s}s`,
    state: {
      bookLoaded: true,
      chapterSelection: { exclude: [], titles: {}, profile: 'recommended' },
      chapterPlan: null,
      chapterEditSelected: [],
      chapterUndoStack: [],
      chapterRedoStack: [],
      chapterModal: null,
      analysisStatus: 'ready',
      analysisError: null,
      bookAnalysis: {
        jobId: 'job-rc8-test',
        analysis: {
          completeness_verified: true,
          manual_review_required: false,
          excluded_words: 120,
          source_spans: [
            { section_id: 'sec-1', source: 'ch1.xhtml', start: 0, end: 120, status: 'included', word_count: 20 },
            { section_id: 'sec-0', source: 'copyright.xhtml', start: 0, end: 600, status: 'excluded', reason: 'frontmatter_copyright', word_count: 120, confidence: 0.95 },
          ],
          selection_profiles: {
            recommended: { exclude: [] },
            main_work_only: { exclude: [] },
            complete: { exclude: [] },
          },
          anomalies: [],
          chapters: [
            {
              section_id: 'sec-1',
              title: 'Leggerezza',
              word_count: 4200,
              characters: 26000,
              semantic_class: 'main_work',
              decision_reason: 'Main narrative chapter',
              depth: 1,
              boundary_reason: 'heading',
              boundary_confidence: 0.98,
              semantic_confidence: 0.97,
              recommended_profiles: { recommended: true, main_work_only: true, complete: true },
              signals: { position: 0.15, length_ratio: 1.2, lexical_density: 0.62, link_ratio: 0.01 },
            },
          ],
        },
      },
    },
    analysisMessage: () => '',
  };

  // Extract the chapter-inspector helper block (from readableCode through chapterInspector)
  const startIdx = stripped.indexOf('function readableCode(code)');
  const endIdx = stripped.indexOf('function renderMainTabContent()');
  assert.ok(startIdx >= 0 && endIdx > startIdx, 'Could not locate chapterInspector block in main.js');
  const snippet = stripped.slice(startIdx, endIdx);

  const ctx = vm.createContext(stub);
  vm.runInContext(snippet, ctx);
  const html = vm.runInContext('chapterInspector()', ctx);

  assert.ok(html.includes('<table class="chapter-table">'), 'Expected chapter-table to render');
  assert.ok(html.includes('Leggerezza'), 'Expected chapter title to render');
  assert.ok(html.includes('Main work'), 'Expected semanticLabel output to render');
  assert.ok(html.includes('id="chapter-profile-select"'), 'Expected profile selector to render');
  assert.ok(html.includes('id="editor-merge-btn"'), 'Expected merge button to render');
  assert.ok(html.includes('id="editor-split-btn"'), 'Expected split button to render');
  assert.ok(html.includes('id="editor-preview-btn"'), 'Expected preview button to render');
});
