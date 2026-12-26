#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
SRC_DIR="$ROOT_DIR/macos/AudiobookStudio98/Sources"
TEST_SRC="$ROOT_DIR/macos/tests/LifecycleRegressionTests.swift"
OUT_DIR="$(mktemp -d)"
trap 'rm -rf "$OUT_DIR"' EXIT
OUT_BIN="$OUT_DIR/test"

echo "==> Compiling native Swift lifecycle regression tests with Address Sanitizer (-sanitize=address -g)"
xcrun swiftc -module-cache-path "$OUT_DIR/cache" \
  -g \
  -sanitize=address \
  -target arm64-apple-macosx26.0 \
  -framework AppKit \
  -framework WebKit \
  -framework UserNotifications \
  -framework UniformTypeIdentifiers \
  -framework CryptoKit \
  -framework AVFoundation -framework Network \
  "$SRC_DIR/Config.swift" \
  "$SRC_DIR/LocalAssetSchemeHandler.swift" \
  "$SRC_DIR/SingleInstanceGuard.swift" \
  "$SRC_DIR/BrokerSupervisor.swift" \
  "$SRC_DIR/NativeBridge.swift" \
  "$SRC_DIR/MainWindowController.swift" \
  "$SRC_DIR/Main.swift" \
  "$TEST_SRC" \
  -o "$OUT_BIN"

echo "==> Running native lifecycle tests (25 reopen cycles) under Address Sanitizer + NSZombieEnabled=YES"
NSZombieEnabled=YES MallocScribble=1 ASAN_OPTIONS=detect_leaks=0 "$OUT_BIN" --headless-lifecycle-test --allow-multiple-for-test
rm -f "$OUT_BIN"
