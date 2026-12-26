# Audiobook Studio 98 (`v1.0.0-beta.1`)

**English** · **[Italiano](#italiano)** · [Installation Guide (EN)](docs/INSTALL.md) · [Guida all'Installazione (IT)](docs/INIZIA-QUI.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Release Notes](RELEASE-NOTES.md)

![Audiobook Studio 98 — Main Interface (English)](docs/screenshots/studio-en.png)

**Audiobook Studio 98** converts EPUB, PDF, and UTF-8 text books into chaptered, Apple Books-compatible **M4B** audiobooks on Apple Silicon Macs using **Mistral Voxtral (`Voxtral-4B-TTS-2603-mlx-6bit`)**, deterministic linguistic compilation, adaptive chapter intelligence, dual-ASR verification (**Whisper large-v3-turbo** + **Qwen3-ASR-0.6B**), automatic sentence-level recovery, and SHA-256 verified Desktop delivery.

---

## Key Features (`v1.0.0-beta.1`)

- **Zero-Dependency Native macOS Shell:** Swift/AppKit/`WKWebView` app with an embedded stdlib-only CPython 3.12 local controller (`127.0.0.1:<ephemeral>`). Opens immediately on a fresh Mac without pre-installed models, Homebrew, FFmpeg, global `uv`/`pip`, or Xcode Command Line Tools.
- **Complete Bilingual Interface (`Italiano` / `English`):**
  - Pre-setup language selection screen suggesting your macOS system locale (falling back to English for unsupported locales).
  - Compact live **`IT | EN`** switcher in the bottom-right Win98 desktop taskbar — switches the entire interface instantly without restarting the app, controller, audio playback, or active conversion jobs.
  - Separate `interfaceLocale` and `audiobookLanguage` settings: generate English audiobooks from an Italian interface, or Italian audiobooks from an English interface.
- **Integrated Voice Library (~2-Minute Production Narrations):**
  - Bundled offline AAC-LC demonstrations (~100–130s each at natural narrator tempo, `6.75 MiB` total) for all **8 supported production narrators**, verified with Whisper + Qwen3-ASR and playable immediately before installing any AI models:
    - **Italian (`Voxtral Italiano`):** `Original`, `Gravitas` (`v4-A`), `Classic` (`v4-D`)
    - **English (`Voxtral English`):** `Neutral Male`, `Neutral Female`, `Casual Male`, `Casual Female`, `Cheerful Female`
  - Built-in audio deck with play, pause, interactive seek bar, duration readout, original bilingual literary passage (*La lanterna dell'orologiaio* / *The Clockmaker's Lantern*), and one-click narrator selection.
- **Local & Remote OpenSSH Processing Hosts:**
  - Provision **This Mac** locally (with automatic pinned ARM64 `uv` bootstrap, resumable HTTP `Range` + SHA-256 model downloads, and `~/.cache/huggingface/hub` snapshot reuse), or connect a **Remote Apple Silicon Mac over OpenSSH** with Ed25519 fingerprint pinning and atomic versioned backend deployment (`~/Library/Application Support/Studio98 Public/backends/1.0.0-beta.1`). Remote-only client Macs download **zero** local AI models.
- **Chapter Inspector & Manual Editorial Structure Editor:**
  - 11 semantic chapter classes, `Recommended edition` / `Main work only` / `Complete edition` presets, custom Merge, Split at paragraph/sentence boundaries, Unmerge, Preview Text, and Undo/Redo.
- **Checkpoint Recovery & Dual-ASR Verification:**
  - Every synthesized chunk and verification window is checkpointed with SHA-256 receipts so interrupted conversions resume without regenerating valid audio.

---

## Hardware Compatibility & Recommendations

| Tier | Hardware | Execution Profile | Notes |
|---|---|---|---|
| **Recommended** | Apple Silicon Mac (`M1`–`M4`) with **16 GB+ unified memory**, macOS 26+, ~20 GiB free disk | **Default `6-bit` Voxtral** (`384 MiB` MLX cache) | Comfortable sustained audiobook synthesis and dual-ASR verification. |
| **Supported (Low-Memory)** | Apple Silicon Mac with **8 GB unified memory**, macOS 26+, ~20 GiB free disk | **Experimental opt-in `4-bit` Low-Memory** (`32 MiB` cache, `-914 MiB` MLX peak) or `6-bit` Low-Memory | **No hard 16 GB minimum.** Protected by sequential hardware qualification, adaptive memory guards, automatic checkpoint-boundary worker recycling, and full checkpoint recovery. |
| **Remote Client** | Any Apple Silicon Mac running macOS 26+ connected over OpenSSH to a 16 GB+ Mac | **Zero local models** | Runs all synthesis and ASR on the remote Mac and delivers verified `.m4b` files to the client's `~/Desktop`. |

> **Performance variability:** Synthesis throughput, worker recycling frequency, and memory headroom vary across Apple Silicon chip generations, available free unified memory, background applications, power/thermal state (e.g., fanless MacBook Air vs active-cooled Mac mini), and book length.

---

## Screenshots

| Language Selection & Onboarding | Integrated Voice Library (~2m Demos) |
|---|---|
| ![Language Setup](docs/screenshots/language-setup.png) | ![Voice Library](docs/screenshots/voice-library.png) |

| Italian Interface (`Converti Libro`) | Local & Remote OpenSSH Host Management |
|---|---|
| ![Italian Interface](docs/screenshots/studio-it.png) | ![Manage Hosts](docs/screenshots/hosts.png) |

---

## Quick Start

1. Download `Audiobook-Studio-98-1.0.0-beta.1-macos-arm64.dmg` (or `.zip`) and `SHA256SUMS` from **GitHub Releases**, then verify:
   ```sh
   shasum -a 256 -c SHA256SUMS
   ```
2. Drag **Audiobook Studio 98.app** to `/Applications` (or run `Install Audiobook Studio 98.command` next to the extracted `.app`).
3. **Code Signing & Gatekeeper Notice:** This public beta uses ad-hoc code signing (`codesign --verify --deep --strict`) and is **not Apple-notarized**. On first launch after downloading from a browser, macOS Gatekeeper may block opening the app until you either:
   - Open **System Settings → Privacy & Security → Open Anyway**, or
   - Clear the quarantine attribute after verifying `SHA256SUMS`:
     ```sh
     xattr -dr com.apple.quarantine "/Applications/Audiobook Studio 98.app"
     ```
4. Choose your interface language (**Italiano** or **English**), audition voices immediately in **Voice Library (8)**, prepare **This Mac** or a **Remote Mac**, drop an `.epub`, `.pdf`, or `.txt` book, inspect chapters, and click **Convert to Audiobook**.

---

<a id="italiano"></a>

## Italiano — Panoramica e Avvio Rapido (`v1.0.0-beta.1`)

**Audiobook Studio 98** converte libri EPUB, PDF e TXT UTF-8 in audiolibri **M4B** suddivisi in capitoli e compatibili con Apple Libri su Mac Apple Silicon, utilizzando **Mistral Voxtral (`Voxtral-4B-TTS-2603-mlx-6bit`)**, compilazione linguistica deterministica, analisi intelligente dei capitoli, doppia verifica ASR (**Whisper large-v3-turbo** + **Qwen3-ASR-0.6B**), recupero automatico a livello di frase e consegna verificata via SHA-256 sulla Scrivania.

### Novità principali della Beta Pubblica

- **Localizzazione completa Italiano / Inglese:** schermata iniziale di selezione della lingua (con suggerimento automatico dalla lingua di sistema macOS e fallback in inglese) e selettore rapido **`IT | EN`** sempre disponibile nella barra delle applicazioni Win98 in basso a destra, con cambio lingua istantaneo senza riavviare l'app o interrompere conversioni in corso. La lingua dell'interfaccia e la lingua dell'audiolibro sono completamente indipendenti.
- **Libreria Voci integrata (8 dimostrazioni complete di ~2 minuti):** ascolto immediato offline — anche prima di installare i modelli — per tutti i narratori di produzione:
  - **Italiano:** `Original`, `Gravitas`, `Classic`
  - **Inglese:** `Neutral Male`, `Neutral Female`, `Casual Male`, `Casual Female`, `Cheerful Female`
- **Compatibilità hardware trasparente:**
  - **Consigliato:** Mac Apple Silicon con almeno **16 GB di memoria unificata** (profilo predefinito `6-bit`).
  - **Mac da 8 GB supportati (nessun blocco minimo a 16 GB):** profilo sperimentale opzionale **Low-Memory a 4-bit**, qualifica hardware sequenziale, guardie adattive della memoria, riciclo automatico dei worker ai checkpoint e ripresa completa dei lavori interrotti (oppure elaborazione remota via OpenSSH su un secondo Mac). Le prestazioni variano in base a chip, memoria libera, alimentazione/temperatura e carico di sistema.
- **Nota su firma digitale e Gatekeeper:** questa beta pubblica utilizza firma ad-hoc (`notarized: false`). Dopo aver verificato `SHA256SUMS`, al primo avvio usa **Impostazioni di Sistema → Privacy e Sicurezza → Apri comunque** oppure esegui `xattr -dr com.apple.quarantine "/Applications/Audiobook Studio 98.app"`.

---

## Documentation & Licensing

- **English Guides:** [Installation & Host Setup](docs/INSTALL.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [FAQ](docs/FAQ.md) · [Architecture](docs/ARCHITECTURE.md)
- **Guide in Italiano:** [Guida Completa all'Installazione, Uso e Risoluzione Problemi](docs/INIZIA-QUI.md)
- **Engineering Studies:** [8 GB Adaptive Memory Audit](docs/ADAPTIVE_MEMORY_8GB_AUDIT.md) · [4-bit vs 6-bit Low-Memory Study](docs/VOXTRAL_LOW_MEMORY_RESEARCH.md) · [Voice Design Research](docs/VOICE_DESIGN_RESEARCH.md)
- **Community & Security:** [Contributing](CONTRIBUTING.md) · [Security Policy](SECURITY.md) · [Release Notes](RELEASE-NOTES.md) · [Changelog](CHANGELOG.md)
- **Licenses:**
  - Original source code & UI artwork: **[MIT License](LICENSE)**
  - Voxtral model weights, voice embeddings & bundled Voice Library `.m4a` demos: **[CC BY-NC 4.0](MODEL-LICENSES.md)** (Non-Commercial, attribution to Mistral AI & MLX Community)
  - Third-party tools & optional user-provisioned GPL-3.0 Voice DSP (`praat-parselmouth`): **[Third-Party Notices](THIRD-PARTY-NOTICES.md)**
