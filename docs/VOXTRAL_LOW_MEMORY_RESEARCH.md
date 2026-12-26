# Voxtral 4B Low-Memory Research & 4-bit vs 6-bit Study (RC15)

Date: 2026-12-24
Host: Mac mini (M2 Pro, 16 GB unified memory, macOS 26)
Runtime baseline (`tts.lock`): `mlx==0.32.5`, `mlx-audio==0.6.10`, `mistral-common==1.13.1`
Manifest: [`installer/models-lowmem.json`](../installer/models-lowmem.json)

## 1. Root Cause of the 8 GB MacBook Air Failure

In RC14, `installer/sample.py` called `profile(language)["settings"]` (`low_memory=False`, `384 MiB` MLX cache) and ran **before** `qualify.py`, loading `StudioVoxtral` twice in a single loop without `gc.collect()`.

Even with low-memory settings (`cache_bytes = 64 MiB`, `batch = 1`, explicit `mx.clear_cache()` + `gc.collect()` after load and after every chunk, sequential TTS/ASR subprocesses), **6-bit Voxtral still peaks at `4,812.84 MiB` MLX memory during `engine.render()`** (vs `3,304.92 MiB` at load). Under the unchanged Studio memory guard (`free_pct >= 30%`, `swap_growth <= 512 MiB`), an 8,192 MiB Mac permits at most `5,734.4 MiB` occupied memory total:

- **6-bit MLX peak:** `4,812.84 MiB` → leaves only **`921.6 MiB`** for macOS kernel, WindowServer, and WKWebView.
- **4-bit MLX peak:** `3,898.95 MiB` → leaves **`1,835.4 MiB`** (**2× headroom**), lowering process peak RSS by **`923.21 MiB`**.

This explains why the physical 8 GB MacBook Air succeeded during model loading and tripped `GateStop` during `engine.render()`.

## 2. Isolated 4-bit Model Candidate

- Repository: `mlx-community/Voxtral-4B-TTS-2603-mlx-4bit`
- Pinned revision: `f98fc91b9cb5adc7dab56102c690458276c14c6a`
- Total snapshot size: `2,542,797,221` bytes (`2.37 GiB`; `model.safetensors` is `2,509,879,373` bytes vs `3,465,520,393` bytes for 6-bit, `-911.4 MiB` on disk)
- License: `CC BY-NC 4.0`
- Compatibility: loads and runs cleanly under the unchanged pinned `tts.lock` (`mlx==0.32.5`, `mlx-audio==0.6.10`, `mistral-common==1.13.1`).
- Voice embedding parity: all 6 required Studio voices (`it_male`, `neutral_male`, `neutral_female`, `casual_male`, `casual_female`, `cheerful_female`) are present and **bit-identical by SHA-256** to the 6-bit baseline.

## 3. Paired-Seed Comparison (`seed=2026`, `64 MiB` MLX cache, `batch=1`)

Corpus: 12 passages (6 Italian covering elision `s'apre`, Roman numeral `Capitolo XIV`, dates/numbers, abbreviations `Dott.`/`Sig.`/`Prof.ssa`, literary prose, and sustained paragraph; 6 English across `neutral_male` and `casual_female`, unmastered raw synthesis).

| Metric | 6-bit (`64 MiB` cache) | 4-bit (`64 MiB` cache) | Delta |
| --- | ---: | ---: | ---: |
| Model load time | `0.904 s` | `0.991 s` | `+0.087 s` |
| Load peak MLX | `3,304.92 MiB` | `2,393.55 MiB` | **`-911.37 MiB`** |
| Render peak MLX | `4,812.84 MiB` | `3,898.95 MiB` | **`-913.89 MiB`** |
| Process peak RSS | `3,659.38 MiB` | `2,736.17 MiB` | **`-923.21 MiB`** |
| Final MLX cache after cleanup | `57.16 MiB` | `26.58 MiB` | `-30.58 MiB` |
| 8 GB OS budget (`free_pct >= 30%`) | `921.6 MiB` | `1,835.4 MiB` | **`+913.8 MiB`** |
| Throughput (`chars/s`) | `27.82` | `32.42` | **`+16.5%`** |
| Overall RTF (lower is faster) | `0.522` | `0.452` | **`-13.4%`** |
| Whisper `large-v3-turbo` WER | `1.361%` | `2.041%` | `+0.680 pp` |
| Qwen3-ASR `0.6B-8bit` WER | `3.401%` | `5.102%` | `+1.701 pp` |
| `quality.screening()` issues | `0` | `0` | `0` |
| Dropouts / clipping | `0` | `0` | `0` |
| Recovery split & splice (`it_06`, `en_03`) | PASS (`ok: true`) | PASS (`ok: true`) | Parity |

### Notes on WER Delta and Acoustics

- Almost all of the raw Qwen3-ASR WER difference stems from orthographic number rendering (`14` → `quattordici`, `320` → `trecentoventi`, `12` → `dodici`, `7:30` → `seven thirty`, `catalogued` → `cataloged`). Whisper transcribed all of those with 0% WER on both 6-bit and 4-bit.
- Both models produced exact 0% Whisper WER on all literary and dialogue passages (`it_03`, `it_05`, `it_06`, `en_01`, `en_03`, `en_04`, `en_06`).
- Both models exhibit the same pre-existing `Prof.ssa` compiler expansion gap in `it_04_abbrev`.
- Raw 4-bit waveform RMS is modestly lower than 6-bit (e.g., `it_06` `0.0669 → 0.0540`, `en_01` `0.0241 → 0.0171`), and spectral centroid stays within ~`±200 Hz` across 11 of 12 passages (`it_01_elision` `+355.6 Hz`).

## 4. Empirical Gate & Product Decision

All 8 empirical gate criteria passed:

1. `voiceEmbeddingsCompleteAndMatch`: `true`
2. `runtimeCompatibleWithPinnedTtsLock`: `true`
3. `screeningClean`: `true`
4. `whisperWerDeltaWithin2Pct`: `true` (`+0.680 pp`)
5. `peerWerDeltaWithin2Pct`: `true` (`+1.701 pp`)
6. `zeroDropoutsOrClipping`: `true`
7. `recoveryVerified`: `true`
8. `mlxPeakReductionAtLeast800MiB`: `true` (`-913.89 MiB`)

**Decision:** Keep the validated **6-bit Voxtral** model as the default on all Macs (16 GB Mac mini production profile and fingerprint remain 100% unchanged). Add **4-bit Voxtral** strictly as an **explicit opt-in Low-Memory 4-bit profile** (`installer/models-lowmem.json`):

- Standard setup never downloads the 4-bit weights.
- Failed 6-bit qualification never silently downgrades to 4-bit.
- On 8 GB Macs whose 6-bit qualification fails under `mlx_lease`, the UI presents exact failure telemetry alongside two choices: **Use a Remote Mac** or explicitly opt in to **Low-Memory 4-bit Profile** (with confirmation dialog and empirical trade-offs), then re-run guarded qualification.
