# Beta 2 P0 Release Blockers — Implementation Plan

> **Branch:** `beta2/architecture-reliability` (branched from `release/v1.0.0-beta.1` / `56cb8d8`)
> **Constraint:** Zero rewrites, zero new frameworks, zero changes to frozen Voxtral/DSP/memory-guard/dual-ASR thresholds. Each blocker ships as an isolated, reversible commit sequence guarded by `tests/test_beta2_audit_reproductions.py`.

---

## Recommended Implementation Order

`F04 → F05 (prerequisite) → F01 → F06 (hardening) → F02 → F03`

1. **F04 first** (smallest, 1–3 days, Store/pipeline only): removes the broken terminal state window before routing/identity changes.
2. **F01 next** (4–7 days, broker/API/UI): ensures every request, receipt, cancellation, and install targets an exact `(hostId, jobId)` pair.
3. **F02 next** (3–5 days, CLI/API/UI): preserves narrator intent independently of raw audio fingerprint.
4. **F03 before shipping F02** (3–5 days, pipeline/quality/CLI): guarantees DSP-processed audio passes complete dual-ASR screening and fail-closed publication.

---

## F04 — Atomic Publication (`pipeline.py:991-1002`, `store.py:116-123`)

- **Confirmed defect:** `pipeline.ready()` commits `status='remote_ready'` via `store.progress()` and writes `artifact` / `verification` in a second `store.update()` transaction. A crash between commits leaves `remote_ready` with `artifact=None` after `store.recover()`.
- **Minimal change:**
  - Add `Store.publish_ready(ident, *, progress_metrics, verification, artifact, remote_completed_at)` using a single `BEGIN IMMEDIATE` SQLite transaction that writes event, progress, verification, artifact, `status='remote_ready'`, and checks `cancel` inside the same transaction.
  - Keep media file assembly (`assemble()`, `ffprobe`, `assembly.json`) strictly earlier and separate.
  - In `Store.recover()`, downgrade any pre-existing `remote_ready` row lacking a valid `artifact` back to `queued` (or explicit `needs_repair` if `assembly.json` is absent/invalid) so delivery never sees an unpublishable terminal row.
- **Preserved contracts:** Existing SQLite schema (`jobs`, `events`), `assembly.json`, Desktop delivery ACK protocol, and all checkpoint receipts.
- **Regression gate:** Remove `@unittest.expectedFailure` from `test_f04_recover_must_not_leave_remote_ready_without_artifact`; add crash-injection tests before/after commit and cancellation inside the publishing transaction.
- **Rollback:** Revert `publish_ready` caller independently; no schema migration required.

---

## F01 — Host-Scoped Job Identity (`broker.py:96-130`, `api.py`, `backendAdapter.js`)

- **Confirmed defects:**
  - `Broker.job_hosts` indexes `jobId -> hostId` globally; listing two hosts with identical bytes overwrites the binding.
  - `Broker._transport_for_id()` silently falls back to the single remaining transport when the requested `host_id` is absent.
  - Unscoped `POST /api/v1/jobs` and `stageBook()` drop the host reference.
- **Minimal change:**
  - Introduce controller-side `JobRef(hostId, jobId)` helper inside `broker.py`.
  - Keep worker-side canonical `jobId` digests completely unchanged (preserves RC17/RC18 checkpoints).
  - Change `_transport_for_id(host_id)` to raise `RemoteError("host_unavailable", ...)` whenever `host_id` is explicitly specified and missing—never silently fall back.
  - Key delivery cache receipts and watcher state by `(hostId, jobId)` with read-only fallback for unambiguous legacy single-host receipts verified by bytes/SHA-256.
  - Update `api.py` routes and `backendAdapter.js` to carry `hostId` explicitly across stage, start, events, review, cancel, preview, and DSP consent.
- **Preserved contracts:** Worker SQLite IDs, SSH Ed25519 trust pinning, single-host legacy callers when unambiguous.
- **Regression gate:** Flip `test_f01_job_identity_must_not_reroute_after_list` and `test_f01_missing_host_must_not_fallback_to_single_remaining_transport` green; verify unintended transport receives **zero** mutation RPCs.
- **Rollback:** Retain legacy single-host `job_hosts.json` read path; revert controller/UI pair together; block ambiguous collisions explicitly.

---

## F02 — Narrator Intent Preservation (`cli.py:97-113,185-202`, `main.js`)

- **Confirmed defects:**
  - `cli.selected_job()` copies `fields = ("sourceName", "extension", "sourceSha256", "language", "profile", "titleOverride", "authorOverride", "title", "author")` — **`"narrator"` is omitted**, so edited child jobs silently fall back to `Original` (no Italian DSP).
  - Repeating an upload of the same source with `it-classic` after `it-gravitas` hits `Store.insert` ignore on the shared raw profile digest and silently returns `it-gravitas`.
- **Minimal change:**
  - Add `"narrator"` to `fields` in `cli.selected_job()` so every derived child inherits the parent's narrator intent.
  - Accept explicit `narrator` in `POST /api/v1/jobs` start payload and validate capability on the bound host.
  - When `upload`/`start` requests a different `narrator` for an existing identical raw `jobId`, return an explicit `conflict` error (never silently drop or overwrite an already-completed job's evidence).
  - Preserve raw synthesis fingerprint unchanged so reusable raw audio requires zero extra TTS synthesis.
- **Preserved contracts:** All 8 narrator IDs, `postprocess.py` DSP presets, existing RC17/RC18 raw fingerprints and WAV receipts.
- **Regression gate:** Flip `test_f02_selected_child_job_must_preserve_narrator` green; test all 8 voices through rename, split, merge, exclusion, repeat upload, and resume.
- **Rollback:** Disable new start parameter while keeping `"narrator"` copy on child jobs; never relabel historical rows.

---

## F03 — Complete Processed-Audio Verification (`pipeline.py:937-959`, `quality.py:89-109`)

- **Confirmed defects:**
  - `pipeline.py:947` calls `quality.screening(pp_records, pp_primary, {}, ...)` with an empty peer map; `quality.py:97` indexes `secondary[ident]` unconditionally, crashing with `KeyError` on any suspect processed window.
  - `pipeline.can_publish()` (`pipeline.py:837-841`) only checks `asrContentScreen` and ignores `postprocessScreen` and `unresolved`.
  - When `approval` is already present for raw audio, the processed screen is skipped entirely.
- **Minimal change:**
  - Extract a small `score_audio_set()` helper (or reuse `verify_content()`'s sequential suspect-selection + peer-scoring path) for DSP-processed audio so every suspect processed window receives real Qwen3-ASR peer scoring.
  - In `quality.screening()`, treat a missing peer entry for a suspect window as an explicit unresolved issue (`code: "missing_peer_evidence"`) instead of crashing with `KeyError` or passing silently.
  - Update `can_publish()` to fail closed whenever `postprocessScreen == "needs_review"` or `unresolved` is non-empty without explicit approval bound to the **current** combined `verification.json` SHA-256.
  - Reuse the exact same `can_publish()` predicate in `execute()`, fast-reuse path, and `cli.open_book_artifact()`.
- **Preserved contracts:** Isolated Whisper / Qwen3-ASR runtimes, sequential execution, legacy evidence reader, valid historical finals.
- **Regression gate:** Flip `test_f03_dsp_screening_must_not_keyerror_without_peer_evidence` and `test_f03_can_publish_must_reject_unresolved_postprocess_screen` green; add missing-peer, contradictory-peer, changed-DSP, and stale-approval tests.
- **Rollback:** Retain evidence and fail closed on disagreement; revert candidate scorer without falling back to a weaker single-ASR gate.

---

## Companion P1 Hardening Scheduled Next

- **F05 (`store.py:103-105`):** Add indexed status existence check & bounded pending-delivery query separate from 200-row history pagination.
- **F06 (`broker.py:151-164`, `text.py:19-26`):** Validate/quarantine corrupt `delivery.json` receipts and use unique sibling temp files in `atomic_json()`.
- **F15 (`cli.py:166-170`):** Track monotonic `(section, offset)` ordering in `selected_job()`.
