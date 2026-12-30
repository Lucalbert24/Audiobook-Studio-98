# Consolidated Architecture (`1.0.0-rc14` — Historical Snapshot)

> **Historical document:** This diagram and narrative reflect **`1.0.0-rc14`** (`PROTOCOL_VERSION = 14`). Current public baseline is **`1.0.0-beta.1`** (`VERSION`, `PROTOCOL_VERSION = 19`, build prefix `98.19`), which includes adaptive 4-bit low-memory supervision, automatic `uv` bootstrap, live `IT`/`EN` localization, and the 8-narrator offline Voice Library. See [PROJECT_STATE.md](PROJECT_STATE.md) and [COMPATIBILITY_RC17_RC18.md](COMPATIBILITY_RC17_RC18.md) for current state and compatibility rules.

```mermaid
flowchart TD
    subgraph ClientMac["Initiating Mac (Audiobook Studio 98.app)"]
        AppShell["Swift AppKit Shell + SingleInstanceGuard"]
        WebView["WKWebView (Unified Studio 98 UI — Zero Preview Mode)"]
        Controller["Lightweight Loopback Controller (Bundled Stdlib Python 3.12)"]
        Registry["Authoritative Host Registry (hosts.json + 12-State Lifecycle)"]
        Provisioner["Resumable Local & SSH Remote Provisioning Manager"]
        Delivery["SHA-256 Desktop M4B Delivery Watcher"]
    end

    subgraph LocalHost["Optional Local Host ('This Mac')"]
        LocalSub["LocalSubprocessTransport (installer/studio rpc)"]
        LocalEnv["runtime/{native,tts,whisper,peer} + models/ + qualification.json"]
        LocalJobs["Isolated Local jobs/ (SQLite + WAV Checkpoints + M4B)"]
    end

    subgraph RemoteHost["Optional Remote Mac (Pinned Ed25519 OpenSSH)"]
        SSHTr["SSHTransport (/usr/bin/ssh -F ssh/<id>.conf)"]
        ManagedBackend["backends/1.0.0-rc14/installer/studio rpc"]
        RemoteEnv["Shared Remote runtime/ + models/"]
        RemoteJobs["Isolated Remote jobs/ (SQLite + WAV Checkpoints + M4B)"]
    end

    AppShell -->|"Starts immediately (<200 ms)"| Controller
    AppShell -->|"Loads /launch#token -> HttpOnly session"| WebView
    WebView <-->|"Same-origin REST + SSE (/api/v1/*)"| Controller
    Controller --> Registry
    Controller --> Provisioner
    Controller --> Delivery
    Controller -->|"When This Mac == Ready"| LocalSub
    Controller -->|"When Remote Mac == Ready"| SSHTr
    LocalSub --> LocalEnv
    LocalSub --> LocalJobs
    SSHTr --> ManagedBackend
    ManagedBackend --> RemoteEnv
    ManagedBackend --> RemoteJobs
```

## 1. Separation of Lightweight Controller and Heavy Inference Runtime

- **Zero-dependency startup:** `Audiobook Studio 98.app` bundles a stripped, PSF-licensed stdlib-only CPython 3.12 runtime (`Contents/Resources/controller-python`) and starts the local loopback controller (`127.0.0.1:<ephemeral>`) unconditionally at launch.
- **No startup gates on ML dependencies:** Opening the application never requires Voxtral weights, Whisper/Qwen3-ASR models, FFmpeg, Poppler, Tesseract, Xcode Command Line Tools, Homebrew, or a reachable SSH server.
- **Zero Preview Mode in production:** All demo books (`SEED_LIBRARY`), simulated conversion timers, and `"Preview Mode"` states have been removed from the distributed application. When a host is unconfigured, installing, offline, or requires an update, the UI renders its exact lifecycle state and next step while keeping host management fully usable.

## 2. Single Authoritative Host Registry & 12-State Lifecycle

- All host configuration lives in `~/Library/Application Support/Studio98 Public/hosts.json` (`schemaVersion: 2`), migrating legacy `config.json` host fields once and removing obsolete `runtime/remote.ready` markers.
- Every host (`local` = **This Mac** and each `remote:<host>`) exposes one of 12 persistent lifecycle states:
  `not_configured` · `connecting` · `installation_required` · `installing` · `downloading_models` · `validating` · `qualification_required` · `qualifying` · `ready` · `offline` · `update_required` · `failed`
- Hosts remain selectable regardless of readiness; conversion is enabled only when the selected host is `ready` and chapter analysis is verified.

## 3. Managed Versioned Remote Deployment & Version Authority

- `VERSION` (`1.0.0-rc14`) and `scripts/studio98/version.py` (`PROTOCOL_VERSION = 14`) provide a single authoritative release identifier across `Info.plist`, `release-manifest.json`, `BackendClient`, `Broker`, `profiles.py`, and `installer/remote-deploy`.
- Remote provisioning deploys checksum-verified `Studio98-Backend.tgz` packages atomically to `~/Library/Application Support/Studio98 Public/backends/<version>/` while sharing `runtime/`, `models/`, and `jobs/` across upgrades. Unmanaged developer checkouts and obsolete backend versions are flagged `update_required`.

## 4. Validated Audiobook Synthesis & Verification Pipeline (Preserved)

The validated narration harness executes inside the selected host's isolated `studio98.cli` worker:
1. **Conservative Ingestion & Adaptive Chapter Intelligence** (`ingest.py`, `chapter_intelligence.py`): lossless Unicode ledger, 11 semantic classes, and Manual Chapter Inspector (`merge`, `split`, `unmerge`, `rename`, `exclude`) bound to immutable `analysisSha256`.
2. **Narration Text Compiler & Adaptive Segmentation** (`compiler.py`, `normalize.py`, `nonspeech.py`, `book.py`): reversible 4-layer normalization (`360`-char target, `540`-char cap) and deterministic non-speech silence handling.
3. **Voxtral 4B 6-bit Synthesis & Approved Voices** (`voxtral.py`, `narrators.py`, `postprocess.py`): sequential Metal lease (`mlx_lease`) with memory/swap guards (`384 MiB` standard MLX cache; `192 MiB` qualified low-memory profile), Italian `Original` / `Gravitas` / `Classic`, and 5 native English voices.
4. **Independent Dual-ASR Verification, Automatic Recovery & M4B Delivery** (`recognize.py`, `recovery.py`, `pipeline.py`, `transport.py`): `whisper-large-v3-turbo` + selective `Qwen3-ASR-0.6B-8bit`, up to 3 sentence-level recovery attempts, 24 kHz mono AAC-LC M4B assembly with chapter table & full FFmpeg decode check, and atomic `O_NOFOLLOW` SHA-256 verified Desktop delivery.
