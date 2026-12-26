"""Controller-scoped persistent UI preferences (`ui-preferences.json`).

Uses Python stdlib only so it runs inside bundled `controller-python` before any
local inference runtime or SSH host is configured.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import time

SUPPORTED_INTERFACE_LOCALES = ("en", "it")


def _resolve_home(home: Path | str | None = None) -> Path:
    if home is not None:
        return Path(home)
    env = os.environ.get("STUDIO98_HOME", "").strip()
    if env:
        return Path(env)
    return Path.home() / "Library/Application Support/Studio98 Public"


def preferences_path(home: Path | str | None = None) -> Path:
    return _resolve_home(home) / "ui-preferences.json"


def load_ui_preferences(home: Path | str | None = None) -> dict:
    path = preferences_path(home)
    default = {
        "schemaVersion": 1,
        "interfaceLocale": None,
        "languageSelected": False,
        "updatedAt": None,
    }
    if not path.is_file():
        return default
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return default
        locale = raw.get("interfaceLocale")
        if locale not in SUPPORTED_INTERFACE_LOCALES:
            locale = None
        return {
            "schemaVersion": 1,
            "interfaceLocale": locale,
            "languageSelected": bool(raw.get("languageSelected") and locale in SUPPORTED_INTERFACE_LOCALES),
            "updatedAt": raw.get("updatedAt") if isinstance(raw.get("updatedAt"), (int, float)) else None,
        }
    except (OSError, ValueError):
        return default


def save_ui_preferences(updates: dict, home: Path | str | None = None) -> dict:
    if not isinstance(updates, dict):
        raise ValueError("Preferences payload must be a JSON object.")
    current = load_ui_preferences(home)
    locale = updates.get("interfaceLocale", current["interfaceLocale"])
    if locale is not None:
        locale = str(locale).strip().lower()
        if locale not in SUPPORTED_INTERFACE_LOCALES:
            raise ValueError(f"Unsupported interfaceLocale '{locale}'. Choose 'it' or 'en'.")
    language_selected = (
        bool(updates["languageSelected"])
        if "languageSelected" in updates
        else (locale in SUPPORTED_INTERFACE_LOCALES)
    )
    if locale not in SUPPORTED_INTERFACE_LOCALES:
        language_selected = False

    record = {
        "schemaVersion": 1,
        "interfaceLocale": locale,
        "languageSelected": language_selected,
        "updatedAt": round(time.time(), 3),
    }
    target = preferences_path(home)
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".ui-prefs-", suffix=".json", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, 0o600)
        tmp_path.replace(target)
    finally:
        tmp_path.unlink(missing_ok=True)
    return record
