# Audiobook Studio 98 — `v1.0.0-beta.1` Public Beta Release Notes

`v1.0.0-beta.1` (`PROTOCOL_VERSION = 19`, build prefix `98.19.*`) is the **first public GitHub beta** of **Audiobook Studio 98 — Luca Alberti Edition** for Apple Silicon Macs (`arm64`, macOS 26+).

## Highlights

- **Validated Production Synthesis & Phase 25 Reliability Fixes:**
  - Retains the frozen, dual-ASR-validated **Mistral Voxtral 4B TTS** production synthesis engine (`mlx-community/Voxtral-4B-TTS-2603-mlx-6bit` rev `11682c79d1bdda7a500fa146276459e3c6e253ad` default; opt-in `4-bit` rev `f98fc91b9cb5adc7dab56102c690458276c14c6a` for 8 GB Macs) and mathematically equivalent `VoxtralAccelerator`.
  - Integrates Phase 25's `wrap_cancel_guard` memory-guard phase forwarding fix (`loading` → `stabilizing` → `inference` across synthesis and recovery), per-group accelerator telemetry, pinned ARM64 `uv 0.13.16` automatic bootstrap (`uv_bootstrap.py`, zero reliance on global `uv` or `pip`), and venv-symlink-safe Voice DSP capability probing (`narrators.py`).
  - Excludes all unvalidated Phase 26 experimental acoustic/Euler research harnesses.
- **Integrated Voice Library (8 Complete ~2-Minute Demonstrations):**
  - Bundles high-quality offline mono 24 kHz AAC-LC (`.m4a`, `64 kbps`, `6.75 MiB` total) demonstrations for every production narrator — **Italian:** `Original` (`106.6s`), `Gravitas` (`111.5s`), `Classic` (`98.3s`); **English:** `Neutral Male` (`103.8s`), `Neutral Female` (`126.7s`), `Casual Male` (`103.0s`), `Casual Female` (`111.0s`), `Cheerful Female` (`129.5s`) — preserving natural narrator tempo and verified with **Whisper large-v3-turbo** (`0.94%–2.19%` WER) and **Qwen3-ASR-0.6B** (`1.57%–3.14%` WER).
  - Includes a Win98 audio deck with play, pause, interactive HTTP `Range` (`206 Partial Content`) seek bar, duration counter, bilingual literary passage (*La lanterna dell'orologiaio* / *The Clockmaker's Lantern*), and instant zero-model playback.
- **Complete Italian (`IT`) & English (`EN`) Localization:**
  - Pre-setup language selection screen suggesting the macOS system language (falling back to English for unsupported locales) and persisting `interfaceLocale` in `~/Library/Application Support/Studio98 Public/ui-preferences.json`.
  - Compact **`IT | EN`** switcher in the bottom-right Win98 taskbar for instant live switching without restarting the app, controller, audio deck, or active conversions.
  - Strictly independent `interfaceLocale` and `audiobookLanguage` settings across centralized localization dictionaries (`220+` verified keys with 100% IT/EN parity).
- **Transparent Hardware Compatibility Guidance:**
  - Recommends Apple Silicon with **16 GB+ unified memory** while preserving full **8 GB experimental 4-bit Low-Memory** support (no hard 16 GB minimum), hardware qualification, adaptive memory guards, automatic checkpoint-boundary worker recycling, and checkpoint recovery across README, onboarding, host setup, and conversion settings.
- **MIT Open-Source Code License & Public Release Documentation:**
  - Original source code and UI artwork are now released under the **MIT License** ([LICENSE](LICENSE)), while preserving **CC BY-NC 4.0** attribution for Voxtral models and bundled Voice Library audio ([MODEL-LICENSES.md](MODEL-LICENSES.md)) and optional user-provisioned **GPL-3.0** Voice DSP ([THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)).
  - Added bilingual `README.md`, updated English ([docs/INSTALL.md](docs/INSTALL.md), [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)) and Italian ([docs/INIZIA-QUI.md](docs/INIZIA-QUI.md)) guides, [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), and GitHub issue templates.

## Signing & Upgrade Compatibility Notes

- **Code Signing:** `Audiobook Studio 98.app` is strictly ad-hoc signed (`codesign --verify --deep --strict`, `notarized: false`). Verify `SHA256SUMS` before launch; if Gatekeeper prompts, use **System Settings → Privacy & Security → Open Anyway** or `xattr -dr com.apple.quarantine "/Applications/Audiobook Studio 98.app"`.
- **RC17 / RC18 Compatibility:** Existing local installations, `hosts.json`, cached models, completed audiobooks, and interrupted job WAV/ASR checkpoints remain 100% compatible. Remote SSH hosts running RC18 display **Update to 1.0.0-beta.1** in **Manage Hosts…** and upgrade atomically while preserving remote `runtime/`, `models/`, and `jobs/`.
