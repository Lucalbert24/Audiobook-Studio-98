#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
DIST_DIR="$ROOT_DIR/dist"
APP_NAME="Audiobook Studio 98"
APP_BUNDLE="$DIST_DIR/${APP_NAME}.app"
CONTENTS="$APP_BUNDLE/Contents"
MACOS_DIR="$CONTENTS/MacOS"
RES_DIR="$CONTENTS/Resources"
SRC_DIR="$ROOT_DIR/macos/AudiobookStudio98/Sources"
ICON_SRC="$ROOT_DIR/ui/src/assets/generated/app-icon.png"

RELEASE_VERSION="$(tr -d '[:space:]' < "$ROOT_DIR/VERSION")"
SHORT_VERSION="1.0.0"
BUILD_PREFIX="98.19"
PROTOCOL_VERSION="19"
ENGINE_ID="voxtral-tts-mlx"
if command -v python3 >/dev/null 2>&1; then
  eval "$(PYTHONPATH="$ROOT_DIR/scripts" python3 -c '
import shlex
from studio98.version import release_descriptor
d = release_descriptor()
print("RELEASE_VERSION=" + shlex.quote(str(d["version"])))
print("SHORT_VERSION=" + shlex.quote(str(d["shortVersion"])))
print("BUILD_PREFIX=" + shlex.quote(str(d["buildPrefix"])))
print("PROTOCOL_VERSION=" + shlex.quote(str(d["protocolVersion"])))
print("ENGINE_ID=" + shlex.quote(str(d["engine"])))
' 2>/dev/null || true)"
fi
BUILD_STAMP="$(date -u +%Y%m%d%H%M%S)"
BUILD_ID="${BUILD_PREFIX}.${BUILD_STAMP}"

echo "==> Building ${APP_NAME}.app ${RELEASE_VERSION} (build ${BUILD_ID}, ARM64 native Swift/WKWebView)"

rm -rf "$APP_BUNDLE"
mkdir -p "$MACOS_DIR" "$RES_DIR/ui"

# 1. Convert the bundled icon with macOS ImageIO.
sips -s format icns "$ICON_SRC" --out "$RES_DIR/AppIcon.icns" >/dev/null

# 2. Compile the native wrapper without embedding checkout paths.
BUILD_CACHE="$(mktemp -d)"
trap 'rm -rf "$BUILD_CACHE"' EXIT
xcrun swiftc -module-cache-path "$BUILD_CACHE" -file-prefix-map "$ROOT_DIR"=. -O -whole-module-optimization -parse-as-library \
  -target arm64-apple-macosx26.0 \
  -framework AppKit -framework WebKit -framework UserNotifications \
  -framework UniformTypeIdentifiers -framework CryptoKit -framework AVFoundation -framework Network \
  "$SRC_DIR"/*.swift -o "$MACOS_DIR/AudiobookStudio98"

# 3. Bundle complete local frontend (unified main UI — zero separate setup app, zero test mocks)
cp "$ROOT_DIR/ui/index.html" "$RES_DIR/ui/"
cp -R "$ROOT_DIR/ui/src" "$RES_DIR/ui/"
cat > "$RES_DIR/ui/src/buildInfo.js" <<BUILDJS
export const FRONTEND_VERSION = '${RELEASE_VERSION}';
export const FRONTEND_BUILD_ID = '${BUILD_ID}';
export const PROTOCOL_VERSION = ${PROTOCOL_VERSION};
export const VOXTRAL_ENGINE_ID = '${ENGINE_ID}';
BUILDJS
cp "$ROOT_DIR/VERSION" "$RES_DIR/VERSION"
mkdir -p "$RES_DIR/scripts/studio98" "$RES_DIR/installer"
cp "$ROOT_DIR/scripts/studio98/"*.py "$RES_DIR/scripts/studio98/"
if [ -d "$ROOT_DIR/scripts/studio98/assets" ]; then
  cp -R "$ROOT_DIR/scripts/studio98/assets" "$RES_DIR/scripts/studio98/"
fi
cp "$ROOT_DIR/installer/"{activation,setup,studio,remote-deploy,provision.py,sample.py,models.json,models-lowmem.json,whispercpp-coreml.json,native.lock,tts.lock,whisper.lock,peer.lock,voice.in,native-manifest.json,python-manifest.json} "$RES_DIR/installer/"
WHISPERCPP_BIN_SRC="${STUDIO98_WHISPERCPP_BIN_DIR:-/tmp/studio98-research/exp-b/whisper.cpp/build-coreml-nogpu/bin}"
if [[ -x "$WHISPERCPP_BIN_SRC/whisper-server" ]]; then
  mkdir -p "$RES_DIR/whispercpp/bin"
  cp -a "$WHISPERCPP_BIN_SRC/whisper-server" "$RES_DIR/whispercpp/bin/"
  cp -a "$WHISPERCPP_BIN_SRC/"libwhisper*.dylib "$RES_DIR/whispercpp/bin/"
  cp -a "$WHISPERCPP_BIN_SRC/"libggml*.dylib "$RES_DIR/whispercpp/bin/"
  chmod 755 "$RES_DIR/whispercpp/bin/whisper-server"
fi
cp "$ROOT_DIR/"{LICENSE,MODEL-LICENSES.md,THIRD-PARTY-NOTICES.md} "$RES_DIR/"
chmod +x "$RES_DIR/installer/"{activation,setup,remote-deploy}
if [[ -d "$RES_DIR/whispercpp" ]]; then
  tar -C "$RES_DIR" -czf "$RES_DIR/Studio98-Backend.tgz" VERSION installer scripts whispercpp LICENSE MODEL-LICENSES.md THIRD-PARTY-NOTICES.md
else
  tar -C "$RES_DIR" -czf "$RES_DIR/Studio98-Backend.tgz" VERSION installer scripts LICENSE MODEL-LICENSES.md THIRD-PARTY-NOTICES.md
fi

# 4. Bundle stripped, PSF-licensed stdlib-only relocatable CPython 3.12 for zero-dependency controller startup
STANDALONE_PY="${STUDIO98_STANDALONE_PYTHON:-$HOME/.local/share/uv/python/cpython-3.12-macos-aarch64-none}"
if [[ ! -x "$STANDALONE_PY/bin/python3.12" ]]; then
  echo "ERROR: Relocatable CPython 3.12 not found at $STANDALONE_PY" >&2
  exit 1
fi
CTRL_PY="$RES_DIR/controller-python"
mkdir -p "$CTRL_PY/bin" "$CTRL_PY/lib"
cp -L "$STANDALONE_PY/bin/python3.12" "$CTRL_PY/bin/python3.12"
chmod 755 "$CTRL_PY/bin/python3.12"
ln -s python3.12 "$CTRL_PY/bin/python3"
ln -s python3.12 "$CTRL_PY/bin/python"
cp -RL "$STANDALONE_PY/lib/python3.12" "$CTRL_PY/lib/python3.12"
rm -rf \
  "$CTRL_PY/lib/python3.12/test" \
  "$CTRL_PY/lib/python3.12/tkinter" \
  "$CTRL_PY/lib/python3.12/idlelib" \
  "$CTRL_PY/lib/python3.12/turtledemo" \
  "$CTRL_PY/lib/python3.12/ensurepip" \
  "$CTRL_PY/lib/python3.12/pydoc_data" \
  "$CTRL_PY/lib/python3.12/config-3.12-darwin" \
  "$CTRL_PY/lib/python3.12/lib-dynload/_tkinter"* \
  "$CTRL_PY/lib/python3.12/site-packages/"*
mkdir -p "$CTRL_PY/lib/python3.12/site-packages"
find "$CTRL_PY" -name "__pycache__" -type d -prune -exec rm -rf {} +
find "$CTRL_PY" -name "*.pyc" -delete

# 5. Write Info.plist and synchronized release-manifest.json from single authoritative VERSION
cat > "$CONTENTS/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>en</string>
  <key>CFBundleDisplayName</key>
  <string>Audiobook Studio 98</string>
  <key>CFBundleExecutable</key>
  <string>AudiobookStudio98</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>app.studio98.public</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>Audiobook Studio 98</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>1.0.0</string>
  <key>StudioReleaseVersion</key>
  <string>${RELEASE_VERSION}</string>
  <key>CFBundleVersion</key>
  <string>${BUILD_ID}</string>
  <key>LSMultipleInstancesProhibited</key>
  <true/>
  <key>LSMinimumSystemVersion</key>
  <string>26.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>CFBundleDocumentTypes</key>
  <array>
    <dict>
      <key>CFBundleTypeName</key>
      <string>E-Book Manuscript</string>
      <key>CFBundleTypeRole</key>
      <string>Viewer</string>
      <key>CFBundleTypeExtensions</key>
      <array>
        <string>epub</string>
        <string>pdf</string>
        <string>txt</string>
        <string>md</string>
      </array>
    </dict>
  </array>
  <key>NSBonjourServices</key>
  <array><string>_ssh._tcp</string></array>
  <key>NSLocalNetworkUsageDescription</key>
  <string>Studio can connect to remote Macs over OpenSSH when you add a Remote Processing Host.</string>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
</dict>
</plist>
PLIST

FRONTEND_COMMIT="$(git -C "$ROOT_DIR" rev-parse --short HEAD 2>/dev/null || echo 'unknown')"
BUILD_TIME="$(date -u +"%Y-%m-%dT%H:%M:%SZ")"

# Write inside-bundle metadata prior to signing so codesign seals an immutable resource tree
# without embedding a stale pre-sign executable hash.
cat > "$RES_DIR/release-manifest.json" <<JSON
{
  "appName": "Audiobook Studio 98",
  "edition": "Luca Alberti Edition",
  "version": "${RELEASE_VERSION}",
  "build": "${BUILD_ID}",
  "protocolVersion": ${PROTOCOL_VERSION},
  "engine": "${ENGINE_ID}",
  "architecture": "arm64",
  "builtAtUtc": "${BUILD_TIME}",
  "sourceCommit": "${FRONTEND_COMMIT}",
  "signing": "ad-hoc",
  "notarized": false
}
JSON

# 6. Sign inner Mach-O binaries first, then sign and strictly verify the .app bundle
find "$CTRL_PY" -type f \( -name "*.so" -o -name "python3.12" \) -exec codesign --force --sign - {} +
if [[ -d "$RES_DIR/whispercpp/bin" ]]; then
  find "$RES_DIR/whispercpp/bin" -type f \( -name "*.dylib" -o -name "whisper-server" \) -exec codesign --force --sign - {} +
fi
codesign --force --deep --sign - "$APP_BUNDLE"
codesign --verify --deep --strict "$APP_BUNDLE"

# 7. Compute binarySha256 on the final signed executable and write dist/release-manifest.json
BIN_SHA="$(shasum -a 256 "$MACOS_DIR/AudiobookStudio98" | awk '{print $1}')"
cat > "$DIST_DIR/release-manifest.json" <<JSON
{
  "appName": "Audiobook Studio 98",
  "edition": "Luca Alberti Edition",
  "version": "${RELEASE_VERSION}",
  "build": "${BUILD_ID}",
  "protocolVersion": ${PROTOCOL_VERSION},
  "engine": "${ENGINE_ID}",
  "architecture": "arm64",
  "builtAtUtc": "${BUILD_TIME}",
  "sourceCommit": "${FRONTEND_COMMIT}",
  "binarySha256": "${BIN_SHA}",
  "signing": "ad-hoc",
  "notarized": false
}
JSON

echo "==> Built: $APP_BUNDLE"
echo "==> Manifest: $DIST_DIR/release-manifest.json (${RELEASE_VERSION} / ${BUILD_ID})"
