# Audiobook Studio 98 (`v1.0.0-beta.3`)

**English** · **[Italiano](#italiano)** · [Installation Guide (EN)](docs/INSTALL.md) · [Guida all'Installazione (IT)](docs/INIZIA-QUI.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Release Notes](RELEASE-NOTES.md)

![Audiobook Studio 98 — Main Interface (English)](docs/screenshots/studio-en.png)

**Audiobook Studio 98** converts EPUB, PDF, and UTF-8 text books into chaptered, Apple Books-compatible **M4B** audiobooks on Apple Silicon Macs using **Mistral Voxtral (`Voxtral-4B-TTS-2603-mlx-6bit`)**, deterministic **Text Normalization V2**, adaptive chapter intelligence, dual-ASR verification (**Whisper large-v3-turbo Core ML/ANE** default with explicit **MLX Whisper** fallback + **Qwen3-ASR-0.6B**), automatic sentence-level recovery, and SHA-256 verified Desktop delivery.

---

## What's New in `v1.0.0-beta.3`

- **Text Normalization V2 (Default ON):** Deterministic Italian and English linguistic compiler with symmetric ASR alignment and an independent semantic source guard (protecting numbers, signs, negations, Italian contrastive accents, and negative controls). Reduced measured Italian WER from `12.92%` (Beta 2) to **`2.31%`** (**5.6× lower WER**).
- **Sequential Core ML Whisper Default (Mode C) + Explicit MLX Fallback:** Bundles a zero-Metal ARM64 `whisper.cpp` Core ML server (`metal=0, coreml=1`) and provisions pinned SHA-256-verified `ggml-large-v3-turbo-q5_0.bin` + `.mlmodelc` encoder weights (`1.63 GiB`). Delivers **1.30× faster end-to-end conversion** (`2.3×` faster ASR) than Beta 2 with `0.0 MiB` swap growth. If Core ML assets are unavailable, verification falls back explicitly to `mlx-whisper` and records fallback telemetry in `matched-whisper.json`. Concurrent TTS+ASR remains **disabled by default on 16 GB Macs** based on physical qualification.
- **Adaptive Responsive Win98 Windowing:** Continuous responsive window sizing across desktop resolutions, live drag/maximize/minimize with viewport clamping, and WKWebView viewport synchronization.
- **Streaming O(1)-Memory TOCTOU-Safe M4B Assembly & Hardened Receipts:** Verifies immutable audio snapshots across scoring, DSP, and assembly; enforces `AssemblyProof` binding before Desktop delivery.

---

## Measured Performance (Physical Mac mini M2 Pro 16 GB)

All measurements executed end-to-end through the production `Store → upload → claim → pipeline.execute()` pipeline on a physical **Mac mini M2 Pro 16 GB** (`Voxtral-4B-TTS-2603-mlx-6bit`, `gravitas` IT / `neutral_male` EN):

| Workload / Mode | Wall Time | Audio Generated | RTF | Raw WER | Min Free RAM | Swap Growth | Status |
|---|---:|---:|---:|---:|---:|---:|---|
| Beta 2 Baseline (`8dd3b68`, seq MLX) | `105.93 s` | `90.90 s` | `1.165` | `12.92%` | `37%` | `0.0 MiB` | `remote_ready` (1/1) |
| **Beta 3 Default (`Mode C`, seq Core ML)** | **`81.64 s` median** (`81.42–82.01 s`) | `91.48 s` | **`0.892`** | **`2.31%`** | **`46–47%`** | **`0.0 MiB`** | **`remote_ready` (3/3)** |
| Long-Form Italian (`gravitas`, 85 chunks) | `22.84 min` | `57.21 min` | **`0.400`** | `1.78%` | `38%` | `0.0 MiB` | Verified (`157.1 MiB` raw WAV) |
| Long-Form English (`neutral_male`, 65 chunks) | `14.61 min` | `43.43 min` | **`0.336`** | `1.67%` | `49%` | `0.0 MiB` | Verified (`119.3 MiB` raw WAV) |
| **Sustained ~3-Hour Audiobook (269 chunks)** | **`70.63 min`** | **`183.03 min` (3.05 h)** | **`0.386`** | **`1.37%`** | **`40%`** | **`0.0 MiB`** | **Verified (`502.7 MiB` raw WAV, `0` resumes)** |

---

## Hardware Qualification Scope & Initial Downloads

| Tier | Hardware | Beta 3 Qualification Status | Execution Profile |
|---|---|---|---|
| **Physically Certified** | Apple Silicon **Mac mini M2 Pro 16 GB**, macOS 26+, ~20 GiB free disk | **Physically qualified for `v1.0.0-beta.3`** | Default `6-bit` Voxtral + **Mode C** sequential Core ML Whisper (`beta3_concurrent_pipeline=False`). |
| **Not Physically Certified (8 GB)** | Apple Silicon Mac with **8 GB unified memory** | **Not physically certified for `v1.0.0-beta.3`** | Kept strictly sequential (`mlx-whisper` + opt-in `4-bit` Low-Memory profile). |
| **Not Physically Certified (Multi-Mac)** | Remote OpenSSH multi-Mac processing setups | **Not physically certified for `v1.0.0-beta.3`** | Retained from Beta 2; remote clients download zero local AI models. |

- **Initial Local Model Downloads (Resumable HTTP `Range` + SHA-256 Verified):**
  - Core MLX models (~`6.1 GiB`): `Voxtral-4B-TTS-2603-mlx-6bit` (~3.5 GiB), `whisper-large-v3-turbo` (~1.6 GiB), `Qwen3-ASR-0.6B-8bit` (~1.0 GiB).
  - Core ML Whisper accelerator (~`1.63 GiB`): `ggml-large-v3-turbo-q5_0.bin` (`547 MiB`) + `ggml-large-v3-turbo-encoder.mlmodelc.zip` (`1.09 GiB`). If unavailable or offline, Studio 98 automatically falls back to `mlx-whisper` with explicit telemetry.

---

## Quick Start & Code Signing Notice

1. Download `Audiobook-Studio-98-1.0.0-beta.3-macos-arm64.dmg` (or `.zip`), `Install Audiobook Studio 98.command`, and `SHA256SUMS` from **GitHub Releases**, then verify checksums:
   ```sh
   shasum -a 256 -c SHA256SUMS
   ```
2. Drag **Audiobook Studio 98.app** to `/Applications` (or run `Install Audiobook Studio 98.command` next to the extracted `.app`). Upgrading over Beta 1 / Beta 2 preserves all existing audiobooks, cached models, and preferences under `~/Library/Application Support/Studio98 Public`.
3. **Code Signing & Non-Notarized Status:** `Audiobook Studio 98.app` uses **ad-hoc code signing** (`codesign --verify --deep --strict`, `Signature=adhoc`, `notarized: false`) and is **not Apple-notarized**. On first launch after downloading from a browser, macOS Gatekeeper will block opening the app until you either:
   - Open **System Settings → Privacy & Security → Open Anyway**, or
   - Clear the quarantine attribute after verifying `SHA256SUMS`:
     ```sh
     xattr -dr com.apple.quarantine "/Applications/Audiobook Studio 98.app"
     ```
4. Choose your interface language (**Italiano** or **English**), audition voices immediately in **Voice Library (8)**, run local provisioning on **This Mac**, drop an `.epub`, `.pdf`, or `.txt` book, inspect chapters, and click **Convert to Audiobook**.

---

<a id="italiano"></a>

## Italiano — Panoramica e Avvio Rapido (`v1.0.0-beta.3`)

**Audiobook Studio 98** converte libri EPUB, PDF e TXT UTF-8 in audiolibri **M4B** suddivisi in capitoli e compatibili con Apple Libri su Mac Apple Silicon, utilizzando **Mistral Voxtral (`Voxtral-4B-TTS-2603-mlx-6bit`)**, **Normalizzazione Testuale V2**, doppia verifica ASR (**Whisper large-v3-turbo Core ML/ANE** predefinito con fallback esplicito su **MLX Whisper** + **Qwen3-ASR-0.6B**), recupero automatico a livello di frase e consegna verificata via SHA-256 sulla Scrivania.

- **Novità `v1.0.0-beta.3`:**
  - **Normalizzazione Testuale V2 (attiva di default):** riduzione del WER italiano da `12,92%` (Beta 2) a **`2,31%`** (**5,6× migliore**), con guardia semantica indipendente su numeri, segni, negazioni e accenti contrastivi.
  - **Whisper Core ML sequenziale di default (Mode C) con fallback esplicito MLX:** server `whisper.cpp` Core ML zero-Metal integrato nell'app, **1,30× più veloce end-to-end** rispetto a Beta 2 (`RTF 0,892` nel pilot, **`RTF 0,386`** su audiolibro continuo da **3,05 ore** con **`0,0 MiB`** di crescita swap). La concorrenza resta **disattivata di default sui Mac da 16 GB**.
  - **Finestra Win98 adattiva:** ridimensionamento fluido e sincronizzazione viewport WKWebView.
- **Ambito di qualifica hardware:** certificato fisicamente su **Mac mini M2 Pro 16 GB**. I Mac da **8 GB** (mantenuti rigorosamente sequenziali) e le configurazioni **multi-Mac SSH** non sono certificati fisicamente per `v1.0.0-beta.3`.
- **Download iniziali:** ~`6,1 GiB` modelli MLX + `1,63 GiB` pacchetto Core ML Whisper (riprendibili e verificati via SHA-256).
- **Firma digitale e Gatekeeper:** questa beta utilizza **firma ad-hoc** e **non è notarizzata da Apple** (`notarized: false`). Dopo aver verificato `SHA256SUMS`, al primo avvio usa **Impostazioni di Sistema → Privacy e Sicurezza → Apri comunque** oppure `xattr -dr com.apple.quarantine "/Applications/Audiobook Studio 98.app"`.

---

## Documentation & Licensing

- **English Guides:** [Installation & Host Setup](docs/INSTALL.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [FAQ](docs/FAQ.md) · [Architecture](docs/ARCHITECTURE.md)
- **Guide in Italiano:** [Guida Completa all'Installazione, Uso e Risoluzione Problemi](docs/INIZIA-QUI.md)
- **Community & Security:** [Contributing](CONTRIBUTING.md) · [Security Policy](SECURITY.md) · [Release Notes](RELEASE-NOTES.md) · [Changelog](CHANGELOG.md)
- **Licenses:**
  - Original source code & UI artwork: **[MIT License](LICENSE)**
  - Voxtral model weights, voice embeddings & bundled Voice Library `.m4a` demos: **[CC BY-NC 4.0](MODEL-LICENSES.md)**
  - Bundled `whisper.cpp` (MIT), third-party tools & optional user-provisioned GPL-3.0 Voice DSP (`praat-parselmouth`): **[Third-Party Notices](THIRD-PARTY-NOTICES.md)**
