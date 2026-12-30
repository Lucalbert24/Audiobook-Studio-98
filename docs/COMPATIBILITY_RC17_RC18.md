# Legacy RC17 / RC18 Compatibility Contract (Beta 2 Baseline)

> **Status:** Active compatibility guardrail for `beta2/architecture-reliability` (branched from `release/v1.0.0-beta.1`, commit `56cb8d8`).

This document defines what **must remain compatible** across the Beta 2 incremental reliability refactor so existing user data, interrupted jobs, checkpoints, and validated audio remain intact.

## 1. Preserved Identity & Storage Formats

| Artifact | Path / Owner | Compatibility Rule |
|---|---|---|
| Host Registry | `~/Library/Application Support/Studio98 Public/hosts.json` (`schemaVersion: 2`) | Preserve existing `local`, `localQuantization` (`"6bit"` / `"4bit"`), and pinned SSH remote aliases. Do not silently retarget an alias whose pinned Ed25519 identity changed. |
| UI Preferences | `ui-preferences.json` (`schemaVersion: 1`) | Keep `interfaceLocale` independent of audiobook language (`it`/`en`). Never discard or overwrite a user's confirmed locale during migration. |
| Job Database | Host `jobs/jobs.sqlite3` (SQLite WAL) | Read existing RC17/RC18 rows without destructive schema rewrites. Never drop `jobs` or `events` columns or alter existing job IDs. |
| Job Digest & Profile | `cli.py`, `profiles.py`, `manifest.json` | Preserve existing canonical job ID hashing and frozen `profile` / `config` serialization. **Do not** recalculate a stored job's profile using the current release version when resuming. |
| Raw & Processed WAVs | Per-job checkpoint directories | Raw WAV receipts bind `(jobId, chunk, sha256)`; processed WAV receipts also bind `preset` and `rawSha256`. Valid receipts must never be regenerated due to internal refactoring. |
| Dual-ASR & Review Evidence | `recognize.py`, `recovery.py`, `verification.json`, `reviewAcceptance.evidenceSha256` | Keep legacy evidence readers intact. Missing or corrupt evidence must never be interpreted as a clean screen. Prior raw approval must never clear newly flagged processed bytes. |
| Delivery Receipts | `delivery/job_hosts.json`, `delivery.json`, Desktop `.m4b` | Preserve existing unambiguous single-host mappings during migration. Import legacy receipts only after verifying ownership and SHA-256 bytes. |

## 2. Frozen Production Components

During the initial Beta 2 reliability increments, the following remain frozen unless explicitly approved with independent evidence:

- `scripts/studio98/voxtral.py` & `scripts/studio98/voxtral_accel.py` (validated RC18 accelerator + Phase 25 lifecycle fix)
- `scripts/studio98/postprocess.py` (approved Italian `Gravitas` / `Classic` DSP parameters)
- `scripts/studio98/runtime.py` (`mlx_lease` and adaptive memory guard thresholds: `384 MiB` standard 6-bit, `64 MiB` low-memory 6-bit, `32 MiB` 4-bit)
- `scripts/studio98/supervisor.py` (bounded recycle / no-progress / emergency thresholds)
- `installer/*.lock`, `installer/models*.json`, and `ui/src/assets/voice-library/`
- Visual identity (`ui/src/styles/win98-vaporwave.css`, bundled artwork, and `IT`/`EN` dictionaries)

## 3. Baseline Test Matrix

- **Source-only tests (`make test`):** Must pass from a clean checkout with no `dist/` build artifacts.
  - Python unit/integration suite: `unittest discover -s tests -p "test_*.py"`
  - Node UI/adapter/i18n suite: `node --test ui/tests/*.test.mjs`
- **Post-build tests (`make test-postbuild`):** Run after `bash macos/scripts/build-app.sh`.
  - Verifies `.app` bundle structure, `release-manifest.json`, and that `binarySha256` matches the **final signed** executable.
- **Native lifecycle tests:** `bash macos/scripts/test-native-lifecycle.sh` (ASan + NSZombie).
- **Physical acceptance (milestone / release gates only):** Clean macOS 26+ arm64 install, 8 GB MacBook Air 4-bit long-form, 16 GB+ 6-bit IT/EN corpus, live SSH pair, and sanitized RC17/RC18 fixture replay.

## 4. Compatibility Fixture Checklist & Verification Tiers

### Verification Tier Classification
- **Mocked / Unit:** Isolated Python (`unittest`) and Node (`node --test`) suites using temp SQLite stores, simulated transports, and mock EventSource.
- **Simulated / Integration:** Loopback HTTP (`api.py` + `broker.py` + `cli.py` + `store.py`), transactional remote-deploy rollback simulations, and real WAV checkpoint preservation replay (`tests/test_beta2_astra_remediation.py`).
- **Native (macOS ARM64):** `bash macos/scripts/build-app.sh` + strict `codesign --verify --deep --strict` + `make test-postbuild` + `bash macos/scripts/test-native-lifecycle.sh` (ASan + NSZombie).
- **Physical (Two-Mac Hardware Acceptance — Required Before Public Release):**

### Physical Hardware Acceptance Commands

#### A. MacBook Air (8 GB Apple Silicon — Low-Memory 4-Bit Profile)
```bash
# 1. Opt-in 4-bit 6-stage hardware qualification & memory trace
./installer/setup local --accept-licenses --low-memory-4bit
.venv/bin/python -m studio98.qualify --low-memory-4bit

# 2. Packaged GUI conversion with live IT/EN switch during synthesis
open "dist/Audiobook Studio 98.app"
```

#### B. Mac mini (16 GB+ Apple Silicon — 6-Bit Corpus & Dual-Host SSH)
```bash
# 1. Verify 6-bit Italian (Original, Gravitas, Classic) and English corpus + dual-ASR gates
.venv/bin/python tests/run_rc14_acceptance_suite.py

# 2. Dual-host identical-upload + targeted cancellation over pinned Ed25519 SSH
#    Upload the same book to both 'local' and 'remote:<macmini>', restart controller,
#    then issue targeted cancel to remote:<macmini> and confirm local job stays untouched:
curl -sS -X POST -H "Authorization: Bearer $TOKEN" \
  "http://127.0.0.1:$PORT/api/v1/jobs/$JOB_ID/cancel?hostId=remote%3Amacmini"

# 3. Transactional remote upgrade rollback drill (interrupt setup/qualify, reconnect,
#    and verify previous backend opens existing jobs with zero checkpoint regeneration).
```

### Sanitized RC17/RC18 Replay Scenarios (7 Cases)
1. Partial raw WAV checkpoint (interrupted mid-synthesis) — zero regeneration of valid checkpoints.
2. Processed DSP WAV checkpoint (`Gravitas` and `Classic`).
3. Primary Whisper + peer Qwen3-ASR receipts (clean and suspect windows).
4. Accepted recovery journal entry.
5. `needs_review` job awaiting explicit checksum-bound approval (raw vs processed distinct).
6. `remote_ready` job before Desktop delivery ACK.
7. Completed verified job with `delivery.json` (no duplicate verified delivery).

> **Note:** No private user books or personal paths may be committed to regression fixtures.
