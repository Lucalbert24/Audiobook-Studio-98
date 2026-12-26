#!/bin/bash
set -euo pipefail
app="Audiobook Studio 98.app"
source="$(cd "$(dirname "$0")" && pwd -P)/$app"
install_dir="${STUDIO98_INSTALL_DIR:-$HOME/Applications}"
target="$install_dir/$app"
data_home="${STUDIO98_HOME:-$HOME/Library/Application Support/Studio98 Public}"
rollback_dir="$data_home/rollbacks"

pause_if_interactive() {
  if [[ -z "${STUDIO98_NONINTERACTIVE:-}" ]]; then
    read -r -p "Press Return to close. " || true
  fi
}

if [[ ! -d "$source" || -L "$source" ]]; then
  printf '%s\n' "Extract the release ZIP next to this installer and run it again."
  pause_if_interactive
  exit 1
fi

new_ver="$(/usr/libexec/PlistBuddy -c 'Print :StudioReleaseVersion' "$source/Contents/Info.plist" 2>/dev/null || echo '1.0.0-beta.1')"

if [[ -z "${STUDIO98_NONINTERACTIVE:-}" ]]; then
  printf '%s\n' \
    "Verify the release ZIP against SHA256SUMS before installing." \
    "Install Audiobook Studio 98 (${new_ver}) in ${install_dir}?" \
    "(Existing user data, jobs, and model caches in Application Support are preserved.)"
  read -r -p "Type INSTALL to continue: " response
  [[ "$response" == INSTALL ]] || exit 0
fi

/usr/bin/codesign --verify --deep --strict "$source"
mkdir -p "$install_dir" "$rollback_dir"

staging="$(mktemp -d "$install_dir/.studio98.XXXXXX")"
trap 'rm -rf "$staging"' EXIT
/usr/bin/ditto "$source" "$staging/$app"
/usr/bin/codesign --verify --deep --strict "$staging/$app"

# Archive any existing .app bundle as a rollback ZIP (never leave loose backup .app bundles for LaunchServices).
if [[ -e "$target" || -L "$target" ]]; then
  if [[ -L "$target" ]]; then
    rm -f "$target"
  else
    prev_ver="$(/usr/libexec/PlistBuddy -c 'Print :StudioReleaseVersion' "$target/Contents/Info.plist" 2>/dev/null || echo 'previous')"
    stamp="$(date -u +%Y%m%d%H%M%S)"
    rollback_zip="$rollback_dir/Audiobook-Studio-98-rollback-${prev_ver}-${stamp}.zip"
    printf 'Archiving previous application (%s) to %s\n' "$prev_ver" "$rollback_zip"
    /usr/bin/ditto -c -k --keepParent "$target" "$rollback_zip"
    [[ -s "$rollback_zip" ]] || { echo "Failed to create rollback archive." >&2; exit 1; }
    rm -rf "$target"
  fi
fi

/bin/mv -n "$staging/$app" "$target"
if [[ -e "$staging/$app" ]]; then
  printf '%s\n' "An application appeared at the install path during upgrade. Retry installation."
  exit 1
fi

printf 'Installed Audiobook Studio 98 (%s) at %s\n' "$new_ver" "$target"
if [[ -z "${STUDIO98_NO_OPEN:-}" ]]; then
  /usr/bin/open "$target"
fi
