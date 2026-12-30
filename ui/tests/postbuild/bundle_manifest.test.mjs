import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT_DIR = path.resolve(__dirname, '../../..');

test('Built macOS .app bundle structure and release manifest are valid', () => {
  const appDir = path.join(ROOT_DIR, 'dist/Audiobook Studio 98.app');
  const binaryPath = path.join(appDir, 'Contents/MacOS/AudiobookStudio98');
  const manifestPath = path.join(ROOT_DIR, 'dist/release-manifest.json');

  assert.ok(fs.existsSync(binaryPath), 'Missing compiled macOS binary');
  assert.ok(fs.existsSync(path.join(appDir, 'Contents/Resources/AppIcon.icns')), 'Missing AppIcon.icns');
  assert.ok(fs.existsSync(path.join(appDir, 'Contents/Resources/ui/index.html')), 'Missing bundled UI index.html');
  assert.ok(fs.existsSync(path.join(appDir, 'Contents/Info.plist')), 'Missing Info.plist');
  assert.ok(fs.existsSync(manifestPath), 'Missing release-manifest.json');

  const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
  assert.equal(manifest.appName, 'Audiobook Studio 98');
  assert.equal(manifest.edition, 'Luca Alberti Edition');
  assert.equal(manifest.architecture, 'arm64');
  assert.match(manifest.binarySha256, /^[0-9a-f]{64}$/);

  const actualBinarySha = crypto
    .createHash('sha256')
    .update(fs.readFileSync(binaryPath))
    .digest('hex');
  assert.equal(
    manifest.binarySha256,
    actualBinarySha,
    'release-manifest.json binarySha256 must match the final signed executable'
  );
});
