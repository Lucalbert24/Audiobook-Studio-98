# Phase 23 — Adaptive Memory Management & Physical 8 GB Hardware Qualification Audit

> **Status:** **PASSED_ON_PHYSICAL_8GB** (commit `ea9d8d1`, physical 8 GB Apple Silicon MacBook Air). Full 6-stage progressive qualification including 10-minute sustained narration, sequential dual-ASR, sentence-split recovery, and AAC M4B validation passed with zero memory guard aborts. Frozen for **`v1.0.0-rc17`** (`PROTOCOL_VERSION = 17`). Packaged GUI audiobook acceptance on the physical MacBook Air remains a separate user-side acceptance step after installing RC17.

---

## 1. Root Cause Audit: macOS Memory Pressure & Fixed Guard Behavior

Initial RC16 physical 8 GB MacBook Air telemetry (`mlx-community/Voxtral-4B-TTS-2603-mlx-4bit`, rev `f98fc91b9cb5adc7dab56102c690458276c14c6a`):

| Metric | 6-bit (aborted) | 4-bit (aborted under fixed guard) |
| --- | --- | --- |
| MLX load memory | `3304.92 MiB` | `2393.55 MiB` (3.024 s) |
| MLX peak during inference | — | `3077.20 MiB` |
| Initial / Final `memory_pressure -Q` | — | `47%` → `29%` |
| Initial / Final swap | — | `1037.69 MiB` → `2362.06 MiB` (`+1324.37 MiB`) |
| MLX cache limit | `64 MiB` | `64 MiB` |

1. **`memory_pressure -Q` ("System-wide memory free percentage") is NOT unused physical RAM.** It is a synthetic macOS reclaimability score. Wiring a `2.39 GiB` Metal model on an 8 GB unified-memory Mac triggers a one-time XNU background page eviction while `sysctl -n kern.memorystatus_vm_pressure_level` stays `1` (`NORMAL`) or `2` (`WARN`), not `4` (`CRITICAL`).
2. **Flat pre-load vs post-load swap comparison** conflated one-time model loading eviction with sustained inference memory leaks.

---

## 2. Frozen Production Configurations (RC17)

| Parameter | Mac mini 16 GB (Frozen 6-bit) | MacBook Air 8 GB (Frozen 4-bit Low-Memory) |
| --- | --- | --- |
| Model | `Voxtral-4B-TTS-2603-mlx-6bit` (`11682c79...`) | `Voxtral-4B-TTS-2603-mlx-4bit` (`f98fc91b...`) |
| `cache_bytes` | `384 MiB` | `32 MiB` |
| `target` / `max_input` / `chars` | `360 / 540 / 540` | `220 / 320 / 340` |
| `max_tokens` | `4096` | `2048` |
| Memory guard | Fixed `mlx_lease(adaptive=False)` (`30%` free / `512 MiB` swap) | Phase-aware `mlx_lease(adaptive=True)` (`loading` → `stabilizing` → `inference`) |
| Emergency stops | Active | Active in all phases (`CRITICAL` VM pressure ×2, `< 10%` free, `> 2560 MiB` total swap); post-load inference `> 384 MiB` swap or `< 18%` free ×3 |
| TTS / ASR lifecycle | Sequential subprocesses | Strict process exit between TTS, Whisper, and Qwen3-ASR; `adaptive=True` wired through `pipeline.py`, `recognize.py`, and `recovery.py` |

---

## 3. Physical 8 GB MacBook Air Qualification Results (`ea9d8d1`)

Source reports: `~/Studio98-diagnostics/diagnostics-8gb.json` (full 6-stage run) and `~/Studio98-diagnostics/diagnostics-8gb-stage6.json` (standalone Stage 6).
Host: `arm64`, `8.0 GB` unified RAM, `93.2 GB` free disk, `32 MiB` MLX cache, adaptive guard enabled.

| Stage | Result | Chunks | Audio (s) | Decode / Wall (s) | RTF | Peak MLX (MiB) | Swap Start → End (MiB) | Max VM Pressure |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| 1. Short Italian (`it_male`) | **PASS** | 1 | `6.96` | `15.06` / `25.28` | `2.164` | `3298.90` | `2839.50` → `2837.19` (`+21.69` inf) | `2` (`WARN`) |
| 2. Short English (`neutral_male`) | **PASS** | 1 | `6.48` | `12.30` / `17.92` | `1.898` | `3271.32` | `2837.19` → `2908.75` (`0.0` inf) | `2` (`WARN`) |
| 3. Six consecutive chunks | **PASS** | 6 | `57.44` | `109.17` / `115.23` | `1.901` | `3480.79` | `2908.75` → `2732.69` (`0.0` inf) | `2` (`WARN`) |
| 4. Sustained narration (10 min) | **PASS** | 61 | **`608.00`** | **`1041.25`** / `1054.47` | **`1.713`** | **`3549.47`** | `2732.69` → **`2168.25`** (`0.0` inf) | `2` (`WARN`) |
| 5a. Whisper (`whisper-large-v3-turbo`) | **PASS** | 4 | — | `13.35` wall | — | — | `2072.25` → `2064.25` (`0.0` inf) | `1` (`NORMAL`) |
| 5b. Qwen3-ASR (`0.6B-8bit`) | **PASS** | 4 | — | `10.48` wall | — | — | `2064.25` → `2040.25` (`0.0` inf) | `1` (`NORMAL`) |
| 6. Recovery & M4B assembly | **PASS** | 2 split | `9.34` | `16.70` wall | — | — | `2040.25` → `2331.56` (`+12.12` inf) | `2` (`WARN`) |

- **Sustained narration highlights:** `608.00 s` (10 min 8 s) of continuous audio (`9,786` chars across 61 chunks) rendered at `9.40 chars/s` (`RTF 1.713`). Swap **decreased** from `2732.69 MiB` to `2168.25 MiB` (range `1660.19–2708.69 MiB`), free memory stayed `22%–33%`, and zero `CRITICAL` VM pressure events or emergency aborts occurred across 63 guard samples.
- **Dual-ASR verification (4 sample chunks, 101 words / 537 chars):**
  - Whisper: `WER = 0.009901` (`CER = 0.040968`, 1 numeric substitution `1928`, `0` deletions, `0` insertions, `0` repeated trigrams).
  - Qwen3-ASR: `WER = 0.0`, `CER = 0.0`, `0` edits across all 537 characters.
- **Recovery & M4B validation:** 2 sentence-split parts joined cleanly (`joinQuality.ok = true`, `dc = 1.48e-5`, `longest_quiet_s = 0.4`, `max_diff = 0.130`, `rms_ratio = 2.058`), `recovered.wav` (`448,178 B`) encoded to `diagnostic.m4b` (`73,448 B`), verified via `ffprobe` as 1 mono `24 kHz` `AAC-LC` (`mp4a.40.2`, `61.1 kbps`) stream. Standalone Stage 6 (`diagnostics-8gb-stage6.json`) produced identical results.

---

## 4. Known Limitations & Scope Boundaries

1. **Sample-based ASR vs. full-book verification:** Stage 5 verified 4 sample chunks (101 words / 537 chars), not all 61 sustained chunks or a multi-hour book. Full-book dual-ASR verification runs sequentially per chapter window in production and will add wall-clock time proportional to total duration.
2. **Throughput on 8 GB hardware:** Sustained 4-bit synthesis ran at `RTF 1.713` (~17.4 minutes of synthesis wall time per 10 minutes of finished audio, excluding dual-ASR verification). Multi-hour books are feasible sequentially, though longer jobs remain faster on a 16 GB+ Mac mini remote host.
3. **Thermal & concurrent app sensitivity:** Qualification ran with no competing heavy MLX/LLM workloads. Heavy background apps (browsers with many tabs, local LLMs) can still trigger the conservative emergency stops by design.
4. **Packaged GUI acceptance is separate:** `PASSED_ON_PHYSICAL_8GB` certifies the 4-bit runtime, adaptive memory guard, dual-ASR, recovery, and M4B stack via CLI. End-to-end packaged RC17 GUI acceptance (installing RC17 on the MacBook Air and converting a short real book through the UI to Desktop) remains a separate post-install verification step.
