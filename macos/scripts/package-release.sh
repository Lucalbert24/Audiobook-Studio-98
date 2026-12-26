#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd -P)"
RELEASE_VERSION="$(tr -d '[:space:]' < "$ROOT/VERSION")"
cd "$ROOT/dist"
app="Audiobook Studio 98.app"
base="Audiobook-Studio-98-${RELEASE_VERSION}-macos-arm64"
command="Install Audiobook Studio 98.command"

codesign --verify --deep --strict "$app"
cp "$ROOT/installer/$command" "$command"
chmod +x "$command"
rm -f "$base.zip"
ditto -c -k --keepParent "$app" "$base.zip"
items=("$base.zip" "$command" "release-manifest.json")

if [[ "${1:-}" == --dmg ]]; then
  stage="$(mktemp -d)"
  trap 'rm -rf "$stage"' EXIT
  ditto "$app" "$stage/$app"
  ln -s /Applications "$stage/Applications"
  touch "$stage/.metadata_never_index"
  vol="Audiobook Studio 98 ${RELEASE_VERSION}"
  dmg_ok=0
  for attempt in 1 2 3; do
    rm -f "$base.dmg"
    hdiutil detach "/Volumes/$vol" -force >/dev/null 2>&1 || true
    if hdiutil create -ov -fs HFS+ -format UDZO -volname "$vol" -srcfolder "$stage" "$base.dmg"; then
      dmg_ok=1
      break
    fi
    sleep 3
  done
  [[ "$dmg_ok" == 1 ]] || { echo "ERROR: hdiutil create failed after 3 attempts" >&2; exit 1; }
  hdiutil verify "$base.dmg"
  items+=("$base.dmg")
fi

source_archive="Audiobook-Studio-98-${RELEASE_VERSION}-source.zip"
if git -C "$ROOT" rev-parse --verify HEAD >/dev/null 2>&1; then
  rm -f "$source_archive"
  git -C "$ROOT" archive --format=zip --prefix="Audiobook-Studio-98-${RELEASE_VERSION}/" HEAD -o "$PWD/$source_archive"
  items+=("$source_archive")
fi

shasum -a 256 "${items[@]}" > SHA256SUMS
shasum -a 256 -c SHA256SUMS
