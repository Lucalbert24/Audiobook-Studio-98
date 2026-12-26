# Changelog

## 1.0.0-beta.1 — First Public GitHub Beta, Integrated Voice Library & Complete IT/EN Localization

- Switched original source code and artwork license to **MIT** (`LICENSE`), explicitly attributed bundled Voxtral Voice Library demonstrations under **CC BY-NC 4.0** (`MODEL-LICENSES.md`), documented pinned `uv` & optional user-provisioned GPL-3.0 Voice DSP (`THIRD-PARTY-NOTICES.md`), and added `CONTRIBUTING.md`, `SECURITY.md`, GitHub issue templates, and bilingual English/Italian documentation (`README.md`, `docs/INSTALL.md`, `docs/INIZIA-QUI.md`, `docs/TROUBLESHOOTING.md`).
- Integrated Phase 25 `wrap_cancel_guard` phase-forwarding fix (`pipeline.py`, `recovery.py`), `VoxtralAccelerator` telemetry (`voxtral.py`, `voxtral_accel.py`), automatic SHA-256-verified ARM64 `uv 0.13.16` bootstrap (`uv_bootstrap.py`, `narrators.py`, `installer/provision.py`), and lexical venv-symlink DSP probing fix (`narrators.py`), while excluding all unvalidated Phase 26 acoustic/Euler experiments.
- Created the integrated **Voice Library** (`ui/src/assets/voice-library/`, `/api/v1/voice-library`, `/api/v1/voice-library/audio`) with 8 natural-tempo ~2-minute production demonstrations (`Original`, `Gravitas`, `Classic`, `Neutral Male`, `Neutral Female`, `Casual Male`, `Casual Female`, `Cheerful Female`) verified by Whisper (`0.94%–2.19%` WER) and Qwen3-ASR (`1.57%–3.14%` WER), complete with play/pause/seek/duration controls (`HTTP 206 Range` in `api.py` & `LocalAssetSchemeHandler.swift`) and zero-model instant playback.
- Implemented complete centralized **Italiano (`IT`) / English (`EN`)** localization (`ui/src/i18n/`, `scripts/studio98/preferences.py`, `/api/v1/ui-preferences`) with a pre-setup macOS-locale-aware language selection screen, live bottom-right Win98 taskbar `IT | EN` switcher, and independent `interfaceLocale` vs `audiobookLanguage` settings.
- Added 16 GB+ Apple Silicon recommendation and 8 GB experimental 4-bit Low-Memory hardware tier guidance (`runtime.py`, `provisioning.py`, onboarding, host setup, conversion settings, and docs) without imposing a hard 16 GB minimum.
- Bumped authoritative release version to `1.0.0-beta.1` (`PROTOCOL_VERSION = 19`, build prefix `98.19.*`) while preserving full RC17/RC18 checkpoint, job, model cache, and remote upgrade compatibility.

## 1.0.0-rc17 & 1.0.0-rc18 — Adaptive Memory Guard, Unified Low-Memory Supervision & VoxtralAccelerator

- Validated physical 8 GB Apple Silicon 4-bit execution (`PASSED_ON_PHYSICAL_8GB`), phase-aware `mlx_lease(adaptive=True)`, Adaptive Synthesis Supervisor (`supervisor.py`) with proactive checkpoint-boundary worker recycling across TTS, Whisper, Qwen3-ASR, and recovery, mathematically equivalent `VoxtralAccelerator` (`voxtral_accel.py`), and guided host-scoped optional Voice DSP installation.

## 1.0.0-rc16 — 4-bit GUI Provisioning Fix, Build-Aware Cache Invalidation & Responsive Host Panel

- Replaced `window.confirm()` in `ui/src/main.js` with an in-app Studio 98 confirmation modal (`#confirm-4bit-proceed-btn`) clearly contrasting the 6-bit Low-Memory Execution Profile vs the 4-bit Quantization Model, and implemented `WKUIDelegate` confirm/alert handlers in `MainWindowController.swift`.
- Fixed `scripts/studio98/api.py` `can_read_body` allowlist to accept JSON bodies on `POST /api/v1/hosts/local/low-memory-profile` and `POST /api/v1/hosts/local/samples`.
- Persisted `localQuantization` (`6bit` / `4bit`) in `hosts.json`, recorded `modelRepo`/`modelRevision`/`executionProfile` in `qualification.json`, added `setup.log` event logging in `ProvisioningManager`, and ensured **Retry Qualification** preserves 4-bit selection across restarts.
- Added supported diagnostic CLI fallback (`./installer/studio provision-4bit` / `studio98.cli provision-4bit`).
- Implemented build-aware `WKWebView` disk/memory/fetch cache invalidation on app build changes (preserving `localStorage`, cookies, jobs, and model caches), `?v=<buildId>` asset cache-busting, `buildInfo.js` stamping, Frontend/Controller/Backend build display, and safe **Refresh Interface** (`Cmd+R` + button).
- Rebuilt host panel and Manage Hosts modal with full-width `.host-panel-card` layout, independent `.host-progress-panel`, and collapsible `<details class="host-telemetry-details">` (verified at `820x680` and `1240x840`).
- Bumped authoritative version to `1.0.0-rc16` (`PROTOCOL_VERSION = 16`, `98.16.*`); added `tests/test_studio98_rc16_lowmem_4bit_e2e.py`.

## 1.0.0-rc15 — Low-Memory Qualification, Provisioning Order & Opt-In 4-bit Profile

- Fixed provisioning order: `installer/provision.py` now writes `dependencies.ready` and `models.ready` without running `installer/sample.py` or touching `local.ready`; `installer/setup` invokes `studio98.qualify --auto-provision` next and leaves dependencies/models intact on exit `20`.
- Consolidated qualification and optional voice sample generation in `scripts/studio98/qualify.py` using `StudioVoxtral.set_voice()` (single model load) and upgraded Stage 3 to 3 realistic literary chunks (~340–380 chars). Sample failures record `samples.json` without blocking conversion.
- Reduced low-memory MLX cache from `192 MiB` to `64 MiB` with unconditional `mx.clear_cache()` and `gc.collect()` after load and every chunk (`profiles.py`, `voxtral.py`, `pipeline.py`). Default 16 GB Mac mini 6-bit profile (`384 MiB` cache) remains unchanged.
- Added structured `GateStop.telemetry` (`runtime.py`) capturing trigger condition, baseline/current free RAM %, swap baseline/growth MiB, MLX active/peak/cache MiB, and stage timings across subprocess exits — without weakening any memory guard.
- Completed empirical 6-bit vs 4-bit research study (`benchmarks/voxtral_4bit_research/`, `docs/VOXTRAL_LOW_MEMORY_RESEARCH.md`): verified `mlx-community/Voxtral-4B-TTS-2603-mlx-4bit` (`f98fc91b9cb5adc7dab56102c690458276c14c6a`, `installer/models-lowmem.json`) passes all 8 empirical gate criteria (`-913.89 MiB` MLX peak, `+16.5%` speed, `+0.68 pp` Whisper WER, 0 screening issues, SHA-identical voice embeddings) and wired it as an explicit opt-in endpoint (`POST /api/v1/hosts/local/low-memory-profile`, requires `confirmQuantization='4bit'`).
- Added 4-stage badges (`Dependencies`, `Models`, `Qualification`, `Voice Samples`), failure telemetry panel, `Retry Qualification`, `Retry Voice Samples`, and explicit `Enable Low-Memory 4-bit…` UI controls (`ui/src/main.js`, `backendAdapter.js`).
- Bumped authoritative version to `1.0.0-rc15` (`PROTOCOL_VERSION = 15`, `98.15.*`); added `tests/test_studio98_rc15_lowmem_qualification.py`.

## 1.0.0-rc14 — Architecture Consolidation, Clean Bootstrap & Unified Host Lifecycle

- Separated the lightweight application controller (bundled PSF-licensed stdlib CPython 3.12 `controller-python`) from heavy local and remote MLX inference workers (`LocalSubprocessTransport` and `SSHTransport`).
- Removed all user-facing `Preview Mode` fallbacks, demo library records (`SEED_LIBRARY`), simulated conversion loops, and the duplicate AppKit/WKWebView `SetupWizard` (`SetupWizard.swift`, `SetupRemote.swift`, `SetupProcess.swift`, `ui/setup/*`).
- Consolidated host state into `hosts.json` (`schemaVersion: 2`) with automatic one-time migration from legacy `config.json` and an explicit 12-state host lifecycle (`not_configured` through `ready` / `offline` / `update_required` / `failed`).
- Added graphical OpenSSH host discovery, Ed25519 fingerprint verification, atomic remote deployment to `~/Library/Application Support/Studio98 Public/backends/1.0.0-rc14`, zero-download remote-only client operation, resumable HTTP `Range` + SHA-256 model installation, and empirical 3-stage MLX hardware qualification.
- Unified release version authority (`VERSION` = `1.0.0-rc14`, `PROTOCOL_VERSION = 14`) across `Info.plist`, `release-manifest.json`, controller, frontend, and remote backends; updated `Install Audiobook Studio 98.command` to archive superseded `.app` bundles as rollback `.zip` files.
- Fixed RC13 bugs: broken `messageHandlers.studio98` bridge calls in `ui/src/main.js`, missing `SSHTransport.repo` attribute in `transport.py`, undefined `BackendClient.authHeaders()` in `backendAdapter.js`, `/api/v1/health` HTTP 503 collapse when selected host is offline, and `$BASH_EXECUTION_STRING` stdin re-exec in `installer/remote-deploy`.

## 1.0.0-rc10–rc13 — Voice Design Presets, Multi-Host Routing & Hardware Qualification

- Completed Voice Design Research (`docs/VOICE_DESIGN_RESEARCH.md`): added Italian `Gravitas` (`v4-A`), `Classic` (`v4-D`), and `Original` presets plus all 5 native English Voxtral voices (`narrators.py`, `postprocess.py`, `/api/v1/narrators`, `/api/v1/preview`).
- Added decoupled `processed/` audio checkpoints, final-audio ASR verification, per-job host binding (`job_hosts.json`), and empirical 3-stage sequential MLX hardware qualification (`qualify.py`).

## 1.0.0-rc9.1 — Single Instance Enforcement Bugfix

- Added `LSMultipleInstancesProhibited` to `Info.plist` (`macos/scripts/build-app.sh`).
- Hardened `SingleInstanceGuard.swift` with cross-copy `NSRunningApplication` bundle-ID check, `DistributedNotificationCenter` delivery flush before exit, and CLI/Finder file-open forwarding to the primary window (`Main.swift`).
- Added `SingleInstanceGuard` mutual-exclusion & release/re-acquire test to `LifecycleRegressionTests.swift`.

## 1.0.0-rc9 — Narration Text Compiler, Adaptive Segmentation & RC8 Inspector Fix

- Fixed RC8 Chapter Inspector regression by restoring `semanticLabel(cls)` and null-safe `source_spans` handling in `ui/src/main.js`, plus `chapter_inspector.test.mjs` regression coverage.
- Added deterministic, LLM-free Narration Text Compiler (`scripts/studio98/compiler.py`) and equivalence-aware verifier (`scripts/studio98/equivalence.py`), integrated into `book.py` (`make_plan`, `policy="adaptive"`) and `recovery.py`.
- Generalized `s'apre` Italian elision rule (`normalize.py`) and fixed `assemble()` null-safe `leading_quiet_s` / `trailing_quiet_s` handling for deterministic silence chunks (`book.py`).
- Added candidate Parakeet Stage 1 screen (`hierarchical_stage1_suspect` in `recognize.py`) while retaining full independent verification until Stage 1 recall matches full dual-ASR.
- Verified 77/77 Python tests (0 skipped, including `pdftotext` PDF ingestion), 10/10 UI tests, 4/4 integration tests, and 25-cycle Swift ASan lifecycle tests.

## 1.0.0-rc8 — Manual Audiobook Structure Editor

- Added contextual Chapter Inspector structure editor (`ui/src/main.js`, `ui/src/api/backendAdapter.js`): separate edit selection, Merge with custom title modal, Expand/Collapse, Unmerge, Split at valid text boundaries, Preview Text, Undo/Redo, and Restore Automatic confirmation.
- Added `section-text` endpoint (`api.py`, `cli.py`) and lossless `chapterSelection.structure` validation & manifest mapping (`cli.py`, `pipeline.py`).
- Added real-EPUB structure editor test suite (`test_studio98_structure_editor.py`).
- Preserved RC7 Adaptive Chapter Intelligence, TTS engine, recovery, installer, and Pearl Disc wizard.

## 1.0.0-rc7 — Adaptive Chapter Intelligence

- Added `chapter_intelligence.py` with 11 semantic classes, multi-signal adaptive scoring (separating `boundary_confidence` from `semantic_confidence`), and lossless fragment merging.
- Added `Recommended edition`, `Main work only`, and `Complete edition` selection profiles in `ingest.py`, `cli.py`, and the Chapter Inspector (`ui/src/main.js`).
- Added 8-genre generalization benchmark (`test_studio98_chapter_intelligence_benchmark.py`).
- Preserved RC6 normalization, non-speech handling, recovery, Pearl Disc wizard, Voxtral model/voices, and UI aesthetics.

## 1.0.0-rc6 — Semantic ingestion, normalization & recovery generalization

- Preserved EPUB table row structure in `ingest.py` so table delimiters (`=`) are not isolated into standalone chunks.
- Added deterministic IT/EN narration normalization (`normalize.py`) with verifiable character-offset mappings (`spans`).
- Added deterministic non-speech handling (`nonspeech.py`) so typographic separators (`. . .`, `* * *`, `---`) emit deterministic silence without calling Voxtral.
- Added foreign-language quote detection (`multilingual.py`) and language-aware Whisper verification (`recognize.py`, `quality.py`) without disabling repetition checks.
- Added sentence-level recovery (`recovery.py`), splice/join quality checks, adaptive tail-omission duration gates, and traceable job migration (`migrate.py`).
- Preserved the RC5 Pearl Disc wizard, Voxtral model revision, voices, and UI.

## 1.0.0-rc5 — Guided installation

- Added the five-step Pearl Disc setup, original illustrations, model download display and Ready to Dream screen.
- Added guided SSH discovery, host-key comparison, local public-key pairing, a versioned server deployment and verified reconnect.
- Reused compatible model snapshots and pinned runtime profiles, with explicit retry and repair actions.
- Kept the RC4 Voxtral profile fingerprints, checkpoints and narration settings.

## 1.0.0-rc4 — Public distribution candidate

- Bundled the native macOS app and existing Studio 98 frontend with the bilingual Voxtral worker.
- Added first-run license review, isolated runtime installation, resumable pinned downloads and bilingual samples.
- Made Local Mode the default and added optional strict-host-key SSH configuration.
- Added a chapter selection and title editor with immutable analysis receipts, and retained checkpointed conversion and verified M4B delivery.
- Added portable release archives, package inventories, checksums and test/build automation.
