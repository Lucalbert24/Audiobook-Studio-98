# Audiobook Studio 98 — `v1.0.0-beta.3` Public Pre-Release Notes

`v1.0.0-beta.3` (commit `e18b9e1`, build `98.19.20261230162152`, `PROTOCOL_VERSION = 19`) is the **Beta 3 pre-release** of **Audiobook Studio 98 — Luca Alberti Edition** for Apple Silicon Macs (`arm64`, macOS 26+), physically qualified on **Mac mini M2 Pro 16 GB**.

## Highlights

- **Text Normalization V2 (Default ON):**
  - Pure-Python deterministic Italian & English linguistic compiler with symmetric ASR alignment and an independent semantic source guard (protecting numbers, signs, negations, Italian contrastive accents, elided articles, and negative controls).
  - Measured Italian WER dropped from `12.92%` (Beta 2 `8dd3b68`) to **`2.31%`** (**5.6× reduction**), with `1,591/1,591` frozen benchmark cases passing and zero negative-control corruptions.
- **Sequential Core ML Whisper Default (Mode C) + Explicit MLX Fallback:**
  - Bundles a signed zero-Metal ARM64 `whisper.cpp` Core ML server (`metal=0, coreml=1`) inside `Audiobook Studio 98.app` and provisions pinned SHA-256-verified `ggml-large-v3-turbo-q5_0.bin` (`547 MiB`) + `ggml-large-v3-turbo-encoder.mlmodelc.zip` (`1.09 GiB`) during standard local setup.
  - **1.30× faster end-to-end** than Beta 2 (`81.64 s` median vs `105.93 s`, `RTF 0.892`, **2.3× faster ASR** than MLX, `3/3` clean passes, `46–47%` min free RAM, `0.0 MiB` swap growth).
  - If Core ML is unavailable, `pipeline.score()` falls back **explicitly** to `mlx-whisper` and records fallback telemetry in `matched-whisper.json` (never silent degradation).
  - Concurrent TTS+ASR (`beta3_concurrent_pipeline`) remains **OFF by default on 16 GB Macs** after physical qualification showed `E1` failing 1/3 runs (`min_free = 28%`) and `E2`/`E4` exceeding 16 GB unified-memory headroom.
- **Long-Form & 3-Hour Sustained Qualification (Mac mini M2 Pro 16 GB, Mode C):**
  - **Italian Long-Form:** `57.21 min` audio (`85` chunks, `157.13 MiB` raw WAV) in `22.84 min` (`RTF 0.400`, `1.78%` WER, `min_free 38%`, `0.0 MiB` swap growth).
  - **English Long-Form:** `43.43 min` audio (`65` chunks, `119.29 MiB` raw WAV) in `14.61 min` (`RTF 0.336`, `1.67%` WER, `min_free 49%`, `0.0 MiB` swap growth).
  - **3-Hour Sustained Audiobook:** **`183.03 min` (3.05 h)** (`269` chunks, `502.71 MiB` raw WAV) in `70.63 min` (**`RTF 0.386`**, **`1.37%` WER**, `7` automatic recoveries, `0` resumes, `min_free 40%`, **`0.0 MiB` swap growth**, `max_vm_pressure_level = 1`).
- **Adaptive Responsive Win98 Windowing & Integrity Hardening:**
  - Continuous responsive window sizing across desktop resolutions, live drag/maximize/minimize with viewport clamping, and WKWebView viewport sync (`42/42` UI tests PASS).
  - Shared verified-snapshot primitive across ASR/DSP/promotion, streaming O(1)-memory TOCTOU-safe M4B assembly, generation-fenced fallback quiescence, and `222/222` Python tests + 25-cycle ASan native lifecycle PASS.

## Initial Model Downloads, Hardware Scope & Signing Limitations

- **Initial Local Model Downloads:** ~`6.1 GiB` MLX models (`Voxtral-4B-TTS-2603-mlx-6bit`, `whisper-large-v3-turbo`, `Qwen3-ASR-0.6B-8bit`) + `1.63 GiB` Core ML Whisper (`ggerganov/whisper.cpp` rev `5359861c739e955e79d9a303bcbc70fb988958b1`), all resumable HTTP `Range` + SHA-256 verified.
- **Hardware Qualification Scope:** Physically certified on **Mac mini M2 Pro 16 GB** (`Voxtral-4B-TTS-2603-mlx-6bit`, sequential Mode C). **8 GB Apple Silicon Macs** (kept strictly sequential) and **multi-Mac SSH setups** are **not physically certified** for `v1.0.0-beta.3`.
- **Code Signing & Notarization:** `Audiobook Studio 98.app` is **ad-hoc signed** (`codesign --verify --deep --strict`, `Signature=adhoc`, **`notarized: false`**) and **not Apple-notarized**. Verify `SHA256SUMS` before launch, then use `Install Audiobook Studio 98.command`, **System Settings → Privacy & Security → Open Anyway**, or `xattr -dr com.apple.quarantine "/Applications/Audiobook Studio 98.app"`.
- **Upgrade Compatibility:** Upgrading over Beta 1 / Beta 2 preserves all existing audiobooks, cached models, checkpoints, and `ui-preferences.json` under `~/Library/Application Support/Studio98 Public`.

## Verified Release Assets (`SHA256SUMS`)

- `Audiobook-Studio-98-1.0.0-beta.3-macos-arm64.dmg` — `b61ff66bd2c4e5e8fc960b6f46fb19327c5fd1b78afbc1783a5ec66cb0d8c0ec`
- `Audiobook-Studio-98-1.0.0-beta.3-macos-arm64.zip` — `d689877ae9e400931016a1d800fe61d8a58fb4aba2b112967c0b2ae65e7e4b1c`
- `Install Audiobook Studio 98.command` — `4168fcdb77dd6b704f7d7e6305a013044423d9ca0305566536c171157502c361`
- `release-manifest.json` — `f0d88a0d99a7787fcef6f66dcebd0d9531f61a6eed6cd91a663f80e978f6b291`
- `Audiobook-Studio-98-1.0.0-beta.3-source.zip` — `36323b16d9f27d88f9a821895ac2453d5fb8290d2a7b6db7543b055690bb57e0`
