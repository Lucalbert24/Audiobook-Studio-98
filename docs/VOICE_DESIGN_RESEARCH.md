# Voice Design Research — Voxtral Narrator Presets

**Date:** 2026-12-23  
**Status:** Research & Blind Listening Ready (Production defaults untouched)  
**Scope:** Local, deterministic audio post-processing on existing Voxtral 24 kHz mono PCM outputs without additional TTS inference or runtime LLMs.

---

## 1. Executive Summary

We investigated 9 audio post-processing dimensions across **FFmpeg 9.1**, **Rubber Band R3 (v4.0.0)**, **Praat/Parselmouth (0.4.7)**, and **permissive Python DSP (`SciPy 1.18.1`, `NumPy 2.5.5`, `pyloudnorm 0.2.0`)** using existing Italian and English Voxtral validation audio (`milestone7_listening` and `m8_longform_e2e`).

Key findings:
1. **Single-pass mastering alone (`01_studio_neutral`, 100% permissive)** fixes the large raw loudness gap between Italian (`-25.3 LUFS`) and English (`-32.6 LUFS`) Voxtral outputs, bringing both to `-18.6 LUFS` (`-2.1` to `-2.2 dBTP`, `0` clipped samples) at `0.0112 RTF` (~89× faster than real-time).
2. **Formant-preserving prosody shifts require Praat or Rubber Band R3, not FFmpeg `asetrate`**: FFmpeg's `asetrate+aresample+atempo` shifts formants inversely (`F1/F2` jumped from `316.4/1608.5 Hz` to `353.9/1714.8 Hz` on `-1.5 st`), whereas Praat `Change gender` (`314.4/1614.0 Hz`, `0.0036 RTF`) and Rubber Band R3 `--formant` (`322.1/1631.6 Hz`, `0.0130 RTF`) preserve vocal-tract resonance cleanly.
3. **Seven distinct narrator presets** (`01_studio_neutral` through `07_relaxed_evening`) achieve clear acoustic separation ($F_0$ `87.4–102.3 Hz`, pitch range `6.8–12.4 st`, speech rate `110.5–172.8 WPM`, spectral clarity `-15.0` to `-4.9 dB`) with **zero clipped samples** and **preserved ASR content fidelity** (`0.030 WER` across all 8 EN variants; `0.054 WER` across 7/8 IT variants, `0.065` on `04_brisk_paced`).
4. **M4B chapter timestamp recalculation** is verified sample-accurate (`0.000000s` max chapter error, `0.00000s` duration error) across all 16 multi-chapter M4Bs via `ffprobe` and `ffmpeg -xerror` decode checks.

---

## 2. Runtime Compatibility & License Audit

All research packages were installed in an isolated environment (`.venv-voice-research`, `132 MB` total) without modifying `.venv`, `.venv-bench`, or `installer/`.

| Component | Version | License | Size | Notes / Redistribution Impact |
|---|---|---|---|---|
| **FFmpeg** (`/opt/homebrew/bin/ffmpeg`) | `9.1` | `GPL-3.0` (`--enable-gpl --enable-version3`, no `--enable-nonfree`) | `54 MB` | Already bundled in Studio98 Conda runtime (`ffmpeg-9.1.0-gpl`); lacks `librubberband` and `libsoxr`. |
| **NumPy** | `2.5.5` | `BSD-3-Clause` | (in `.venv`) | Already in production runtime. |
| **SoundFile** | `0.14.0` | `BSD-3-Clause` | (in `.venv`) | Already in production runtime. |
| **SciPy** | `1.18.1` | `BSD-3-Clause` (bundles OpenBLAS `BSD-3-Clause`, libquadmath `LGPL-2.1-or-later`) | (in `.venv-bench`) | Permissive core; provides biquad EQ, Butterworth split-band de-esser, syllable/envelope DSP. |
| **pyloudnorm** | `0.2.0` | `MIT` | `< 1 MB` | Pure Python/SciPy ITU-R BS.1770-4 loudness normalization; 35× faster than FFmpeg `loudnorm` (`0.0006` vs `0.0209 RTF`). |
| **Praat / Parselmouth** | `0.4.7` | `GPL-3.0` (`GPLv3`) | `~8.2 MB` wheel | **Research-only** unless GPLv3 bundling is approved. Best speed/quality for single-pass pitch + formant + pitch-range PSOLA (`0.0036–0.0057 RTF`). |
| **Rubber Band R3** (`rubberband-r3` + `pyrubberband`) | `4.0.0` / `0.4.0` | `GPL-2.0-or-later` (CLI) / `ISC` (wrapper) | `2.0 MB` | **Research-only** unless GPL bundling or commercial license is approved. Best high-crispness time-stretching (`0.010–0.014 RTF`). |

**Architectural takeaway:** Invoking a GPL executable (`rubberband-r3`) via subprocess does not automatically eliminate GPL obligations if bundled/distributed as part of the app. Therefore:
- **Permissive-ready today (`01_studio_neutral` + EQ/compression/de-essing/pause-control/`pyloudnorm`)** requires only `SciPy` + `pyloudnorm` (MIT/BSD) on top of existing dependencies.
- **GPL-dependent prosody (`Praat/Parselmouth`, `Rubber Band R3`)** is benchmarked below with full evidence so the user can decide after blind listening whether the audible gain justifies GPLv3 compliance or keeping those presets optional/external.

---

## 3. Single-Transform Ablation Summary

Evaluated on `seg_it_continuous_adaptive_linguistic.wav` (`43.42s`, IT) and `seg_en_continuous_adaptive_linguistic.wav` (`25.34s`, EN) via `run_ablation.py` and `ablation_summary.json`.

### Key Italian (`seg_it`) Comparisons

| Transform | Library | RTF | Duration | Median $F_0$ (Range) | $F_1 / F_2$ (Hz) | Clarity (dB) | Whisper WER |
|---|---|---|---|---|---|---|---|
| `baseline` | none | `0.0000` | `43.42s` | `96.99 Hz (10.67 st)` | `316.4 / 1608.5` | `-13.0` | `0.0543` |
| `time_0.92_ffmpeg` | `ffmpeg` | `0.0014` | `47.19s` | `97.52 Hz (10.69 st)` | `316.0 / 1602.8` | `-13.1` | `0.0543` |
| `time_0.92_rubberband` | `rubberband-r3` | `0.0111` | `47.20s` | `96.86 Hz (10.64 st)` | `316.0 / 1597.1` | `-13.2` | `0.0543` |
| `time_0.92_praat` | `parselmouth` | `0.0031` | `47.20s` | `98.01 Hz (10.28 st)` | `314.7 / 1595.9` | `-13.2` | `0.0543` |
| `time_1.08_ffmpeg` | `ffmpeg` | `0.0014` | `40.21s` | `97.23 Hz (10.64 st)` | `320.5 / 1599.7` | `-13.0` | `0.0652` |
| `time_1.08_rubberband` | `rubberband-r3` | `0.0101` | `40.21s` | `97.04 Hz (10.66 st)` | `314.6 / 1608.6` | `-13.3` | `0.0543` |
| `pitch_-1.5st_ffmpeg` | `ffmpeg` | `0.0017` | `43.42s` | `88.90 Hz (10.66 st)` | `353.9 / 1714.8` | `-13.2` | `0.0543` |
| `pitch_-1.5st_rubberband` | `rubberband-r3` | `0.0130` | `43.42s` | `88.87 Hz (10.68 st)` | `322.1 / 1631.6` | `-13.5` | `0.0543` |
| `pitch_-1.5st_praat` | `parselmouth` | `0.0036` | `43.42s` | `89.49 Hz (10.63 st)` | `314.4 / 1614.0` | `-12.7` | `0.0543` |
| `formant_warm_eq_scipy` | `scipy` | `0.0008` | `43.42s` | `97.52 Hz (10.71 st)` | `296.6 / 1528.1` | `-15.1` | `0.0543` |
| `pitch_range_0.82_praat` | `parselmouth` | `0.0031` | `43.42s` | `97.52 Hz (8.77 st)` | `312.2 / 1588.9` | `-13.2` | `0.0543` |
| `pitch_range_1.18_praat` | `parselmouth` | `0.0031` | `43.42s` | `97.71 Hz (12.48 st)` | `314.5 / 1591.2` | `-13.5` | `0.0543` |
| `pause_0.65_scipy` | `numpy/scipy` | `0.0001` | `41.37s` | `97.17 Hz (10.68 st)` | `316.4 / 1606.2` | `-13.0` | `0.0543` |
| `pause_1.35_scipy` | `numpy/scipy` | `0.0001` | `45.57s` | `97.08 Hz (10.68 st)` | `318.8 / 1615.4` | `-13.0` | `0.0543` |
| `eq_crisp_scipy` | `scipy` | `0.0008` | `43.42s` | `97.74 Hz (10.71 st)` | `337.4 / 1691.4` | `-11.2` | — |
| `norm_-18_pyloudnorm` | `pyloudnorm` | `0.0006` | `43.42s` | `96.96 Hz (10.71 st)` | `314.8 / 1619.7` | `-13.4` | — |

---

## 4. Experimental Narrator Presets (7 Styles)

Defined in `presets.py` and evaluated in `presets_summary.json`:

1. **`01_studio_neutral` (Permissive Reference):** No pitch/tempo shift; 75 Hz HPF, subtle clarity EQ, `1.5:1` compression, relative de-esser, `-18.0 LUFS`.
2. **`02_warm_intimate` (Praat + Permissive):** `-0.8 st` pitch, `0.96` formant, `0.92` pitch range, `0.97x` tempo, `1.12x` pauses, warm low-mid EQ.
3. **`03_crisp_documentary` (Rubber Band R3 + Permissive):** `+0.3 st` pitch, `1.03x` tempo, `0.90x` pauses, `-1.8 dB @ 320 Hz`, `+2.0 dB @ 3.4 kHz`, `+1.2 dB` air.
4. **`04_brisk_paced` (Rubber Band R3 + Permissive):** `0.0 st` pitch, `1.08x` tempo, `0.72x` pauses, crisp midrange EQ.
5. **`05_deep_gravitas` (Praat + Permissive):** `-1.6 st` pitch, `0.95` formant, `0.90` pitch range, `0.94x` tempo, `1.20x` pauses, `+2.0 dB @ 130 Hz`.
6. **`06_bright_poetic` (Praat + Permissive):** `+1.1 st` pitch, `1.04` formant, `1.16` pitch range, `1.00x` tempo, `1.15x` pauses, `+1.6 dB` air.
7. **`07_relaxed_evening` (Rubber Band R3 + Permissive):** `-0.5 st` pitch, `0.91x` tempo, `1.32x` pauses, gentle `-1.6 dB @ 4.5 kHz`, `-19.0 LUFS`.

### Measured Preset Metrics (Italian `seg_it` / English `seg_en`)

| Preset | RTF (IT/EN) | WPM (IT/EN) | $F_0$ Median (IT/EN) | Pitch Range (IT/EN) | LUFS / TP (IT) | Clipped | Whisper WER (IT/EN) |
|---|---|---|---|---|---|---|---|
| `00_original` | `0.000 / 0.000` | `127.1 / 158.6` | `97.0 / 96.2 Hz` | `10.67 / 7.72 st` | `-25.3 / -4.1 dBTP` | `0` | `0.054 / 0.030` |
| `01_studio_neutral` | `0.011 / 0.011` | `127.1 / 158.6` | `97.2 / 96.2 Hz` | `10.69 / 7.82 st` | `-18.6 / -2.2 dBTP` | `0` | `0.054 / 0.030` |
| `02_warm_intimate` | `0.017 / 0.017` | `121.2 / 153.3` | `91.8 / 91.2 Hz` | `9.87 / 6.85 st` | `-18.6 / -2.3 dBTP` | `0` | `0.054 / 0.030` |
| `03_crisp_documentary` | `0.035 / 0.035` | `132.6 / 163.9` | `98.6 / 97.9 Hz` | `10.70 / 7.71 st` | `-18.5 / -1.9 dBTP` | `0` | `0.054 / 0.030` |
| `04_brisk_paced` | `0.021 / 0.021` | `142.7 / 172.8` | `97.2 / 96.2 Hz` | `10.70 / 7.75 st` | `-18.6 / -1.9 dBTP` | `0` | `0.065 / 0.030` |
| `05_deep_gravitas` | `0.018 / 0.017` | `116.1 / 148.2` | `87.8 / 87.4 Hz` | `9.70 / 6.84 st` | `-18.6 / -2.3 dBTP` | `0` | `0.054 / 0.030` |
| `06_bright_poetic` | `0.018 / 0.017` | `124.4 / 157.9` | `102.3 / 101.8 Hz` | `12.36 / 8.41 st` | `-18.6 / -2.2 dBTP` | `0` | `0.054 / 0.030` |
| `07_relaxed_evening` | `0.038 / 0.038` | `110.5 / 142.5` | `94.0 / 93.1 Hz` | `10.65 / 7.79 st` | `-19.4 / -3.0 dBTP` | `0` | `0.054 / 0.030` |

---

## 5. Multi-Chapter M4B & Blind Listening Verification

- **Source:** 3-chapter slices (4 chunks/chapter = 12 chunks/language) from `internal listening packs / m8_longform_e2e/{it,en}/`, keeping original lossless WAVs untouched.
- **Timestamp recalculation:** All 16 M4Bs (8 IT, 8 EN) recalculated sample-accurate chapter boundaries in `TIMEBASE=1/24000` after duration-changing transforms and passed `ffprobe` + `ffmpeg -xerror` verification with **`0.00000s` duration error** and **`0.000000s` max chapter error** (`m4b_summary.json`).
- **Blind listening pack:** `internal listening packs / voice_design_listening/` contains randomized `blind_wav_{it,en}_{A..H}.wav` and `blind_m4b_{it,en}_{A..H}.m4b`, plus `BLIND_LISTENING_GUIDE.md` and `answer_key.json`.

---

## 6. Recommendations (Pending Listening Approval)

1. **Immediate permissive win:** Even if GPL prosody presets are not bundled, promoting the permissive mastering stage (`01_studio_neutral`: HPF + gentle EQ + soft-knee compression + de-essing + `-19 LUFS` `pyloudnorm` with lookahead limiting) eliminates the `7.3 dB` loudness disparity between Italian and English Voxtral voices.
2. **Next step:** Listen to `internal listening packs / voice_design_listening_v2/` using `BLIND_LISTENING_GUIDE.md` and select which Italian v2 presets and English native voices to promote.

---

## 7. Phase 2: Harshness Root-Cause Analysis, Italian v2 Refinement & English Native Voices

### 7.1 Answer Key Reveal & Root-Cause Isolation (`A, G, H` vs `B, C, D, E, F`)
From `internal listening packs / voice_design_listening/answer_key.json` (`wav.it`):
- **Harsh / Raspy / Distorted (`A, G, H`):**
  - `A`: `07_relaxed_evening` (`rubberband-r3` `-0.5 st`, `0.91x` + double `tanh` limiter)
  - `G`: `04_brisk_paced` (`rubberband-r3` `1.08x` + double `tanh` limiter)
  - `H`: `01_studio_neutral` (no prosody DSP — only EQ + comp + double `tanh` limiter)
- **Promising (`B, C, D, E, F`):**
  - `B`: `02_warm_intimate` (`praat`), `C`: `03_crisp_documentary` (`rubberband-r3`), `D`: `06_bright_poetic` (`praat`), `E`: `00_original`, `F`: `05_deep_gravitas` (`praat`).

Stage-by-stage isolation (`diagnose_harshness.py`, `harshness_diagnostic.json`) proved two exact causes:
1. **Full-waveform `tanh` saturation bug:** In v1 `loudness_norm_pyloudnorm()`, `np.tanh(norm / ceiling) * ceiling` ran on the *entire* waveform whenever any peak exceeded `-1.5 dBTP`, injecting `-26.31 dB` (~5% THD) of broadband odd-harmonic distortion and crushing crest factor from `20.70 dB` to `16.30 dB`.
2. **Rubber Band R3 HF grain on solo speech:** Rubber Band R3 raised 3–9.5 kHz spectral flatness (`HF_Flat`) from `0.5558` to `0.6088` (`0.91x`) and `0.5783` (`1.08x`), whereas Praat PSOLA kept `HF_Flat` smooth at `0.5441–0.5471`.

### 7.2 Italian v2 Refined Presets (Zero `tanh`, Praat PSOLA, Lookahead Peak Limiter)
Replaced `np.tanh` with a 100%-linear-below-threshold lookahead peak limiter (`lookahead_peak_limit()`), switched `03_crisp_documentary` to Praat PSOLA, and targeted `-19.0 LUFS` / `-1.5 dBTP` (`presets_v2_it_summary.json`, `m4b_v2_it_summary.json`):

| Preset | Dur (`seg_it`) | $F_0$ Median (Range) | LUFS / TP | Crest | Clipped | Whisper WER | M4B Chap Err |
|---|---|---|---|---|---|---|---|
| `00_original` | `43.42s` | `96.99 Hz (10.67 st)` | `-25.3 / -4.1 dBTP` | `20.7 dB` | `0` | `0.054` | `0.000000s` |
| `01_studio_neutral` | `43.42s` | `97.15 Hz (10.67 st)` | `-19.2 / -1.4 dBTP` | `17.2 dB` | `0` | `0.054` | `0.000000s` |
| `02_warm_intimate` | `45.55s` | `91.77 Hz (9.84 st)` | `-19.1 / -1.4 dBTP` | `17.0 dB` | `0` | `0.043` | `0.000000s` |
| `03_crisp_documentary` | `41.61s` | `99.46 Hz (10.99 st)` | `-19.2 / -1.4 dBTP` | `17.1 dB` | `0` | `0.054` | `0.000000s` |
| `05_deep_gravitas` | `46.91s` | `89.01 Hz (9.80 st)` | `-19.1 / -1.4 dBTP` | `17.0 dB` | `0` | `0.054` | `0.000000s` |
| `06_bright_poetic` | `44.36s` | `101.60 Hz (12.18 st)` | `-19.2 / -1.4 dBTP` | `17.3 dB` | `0` | `0.054` | `0.000000s` |

### 7.3 English Native Voxtral Voice Exploration (Transparent Permissive Mastering Only)
Inspected `mlx-community/Voxtral-4B-TTS-2603-mlx-6bit` (`voice_embedding/`) and confirmed **5 native English voices** (`ENGLISH_VOICES` in `scripts/studio98/voxtral.py`; the other 15 embeddings are non-English language voices). Synthesized identical passages and 3-chapter slices via `StudioVoxtral` with transparent permissive mastering (`75 Hz HPF`, `1.5:1` comp, `-19.0 LUFS`, `-1.5 dBTP` lookahead limiter) (`en_native_wav_summary.json`, `en_native_m4b_summary.json`):

| Native Voice | Dur (`seg_en`) | WPM | $F_0$ Median (Range) | $F_1 / F_2$ (Hz) | LUFS / TP | Whisper WER | M4B Dur (3 ch) |
|---|---|---|---|---|---|---|---|
| `neutral_male` | `22.08s` | `182.1` | `94.75 Hz (6.29 st)` | `424.7 / 1338.4` | `-19.4 / -1.3 dBTP` | `0.045` | `149.55s` |
| `neutral_female` | `29.12s` | `138.0` | `171.75 Hz (9.21 st)` | `487.7 / 1570.2` | `-19.4 / -1.4 dBTP` | `0.030` | `197.55s` |
| `casual_male` | `25.52s` | `157.5` | `104.98 Hz (6.28 st)` | `416.0 / 1448.4` | `-19.3 / -1.4 dBTP` | `0.045` | `142.19s` |
| `casual_female` | `25.12s` | `160.0` | `151.32 Hz (7.66 st)` | `537.1 / 1507.9` | `-19.3 / -1.3 dBTP` | `0.030` | `161.47s` |
| `cheerful_female` | `28.64s` | `140.4` | `205.70 Hz (6.45 st)` | `500.4 / 1612.5` | `-19.1 / -1.5 dBTP` | `0.030` | `189.71s` |

All v2 blind WAV & Apple Books M4B listening packs are in `internal listening packs / voice_design_listening_v2/`.

---

## 8. Phase 3: Italian v3 — Frozen References (`B`, `E`) & Contrasting Dynamic Narrator

### 8.1 v2 Answer Key Reveal & Frozen Configurations
From `internal listening packs / voice_design_listening_v2/it/answer_key.json`:
- **WAV `B` (Approved — deep, calm, pleasant):** **`01_studio_neutral`** — Original Voxtral voice with transparent permissive mastering (`75 Hz HPF`, `320 Hz -0.6 dB`, `3200 Hz +0.8 dB`, `8500 Hz +0.4 dB`, `1.6:1` comp, de-esser, `-19.0 LUFS`, `-1.5 dBTP` lookahead limiter; zero pitch/formant/tempo shift). Because `B` already is the transparently mastered original Voxtral voice, it serves as both the approved baseline and the retained original voice.
- **WAV `E` (Promising — balanced intermediate):** **`03_crisp_documentary`** — Praat PSOLA (`+0.3 st`, `1.0` formant, `1.04` pitch range, `1.03x` tempo) + `0.90x` pauses + `80 Hz HPF`, `320 Hz -1.4 dB`, `3300 Hz +1.4 dB`, `8500 Hz +0.8 dB`, `1.8:1` comp, `-19.0 LUFS`.
- *(Note: In the v2 M4B shuffle, `B` was `05_deep_gravitas` and `E` was `02_warm_intimate`; all redundant intermediate presets `02_warm_intimate`, `05_deep_gravitas`, `06_bright_poetic` are discontinued for v3.)*

### 8.2 Three Contrasting Dynamic / Articulate / Bright / Expressive Variants
Evaluated in `run_presets_v3_it.py` (`presets_v3_it_summary.json`, `m4b_v3_it_summary.json`):

| Variant | Engine / License | Dur (`seg_it`) | WPM | $F_0$ Median (Range) | $F_1 / F_2$ (Hz) | Clarity | LUFS / TP | WER |
|---|---|---|---|---|---|---|---|---|
| `01_studio_neutral` (Frozen `B`) | Permissive (`SciPy`/`pyloudnorm`) | `43.42s` | `127.1` | `97.15 Hz (10.67 st)` | `330.1 / 1649.8` | `-12.4 dB` | `-19.2 / -1.4 dBTP` | `0.054` |
| `03_crisp_documentary` (Frozen `E`) | `Praat` (GPLv3) + Permissive | `41.61s` | `132.7` | `99.53 Hz (11.00 st)` | `334.5 / 1659.2` | `-12.3 dB` | `-19.2 / -1.4 dBTP` | `0.043` |
| `08_dynamic_articulate_v1` | `Praat` (GPLv3) + Permissive | `39.87s` | `138.5` | `105.35 Hz (12.88 st)` | `339.1 / 1657.5` | `-12.0 dB` | `-19.2 / -1.3 dBTP` | `0.054` |
| `09_dynamic_articulate_v2` | `Praat` (GPLv3) + Permissive | `40.37s` | `136.7` | `109.42 Hz (13.79 st)` | `346.6 / 1637.9` | `-11.9 dB` | `-19.2 / -1.3 dBTP` | `0.054` |
| `10_dynamic_articulate_v3` | Permissive (`FFmpeg atempo`/`SciPy`) | `39.39s` | `140.1` | `97.43 Hz (10.66 st)` | `355.8 / 1680.6` | `-10.9 dB` | `-19.3 / -1.3 dBTP` | `0.054` |

### 8.3 License Compatibility & Blind Listening Pack v3
- **`01_studio_neutral` (Frozen `B`)** and **`10_dynamic_articulate_v3`** require **zero new GPL dependencies** (only `SciPy`/`NumPy`/`pyloudnorm` + already-bundled `FFmpeg`).
- **`03_crisp_documentary` (Frozen `E`)**, **`08_dynamic_articulate_v1`**, and **`09_dynamic_articulate_v2`** use `praat-parselmouth` (**GPLv3**), which cannot be bundled into the proprietary app without GPLv3 compliance or keeping it as an optional external/user-installed component.
- **v3 Blind Listening Pack:** `internal listening packs / voice_design_listening_v3/it/` (`blind_wav_it_A..E.wav`, `blind_m4b_it_A..E.m4b`, `BLIND_LISTENING_GUIDE.md`, `answer_key.json`), all verified with `0` clipped samples and `0.000000s` M4B chapter error.

---

## 9. Phase 4: Unified Italian v4 Comparison Pack (Shared WAV & M4B Mapping)

To eliminate any ambiguity between v2 WAV and M4B shuffles (`M4B B = 05_deep_gravitas`, `M4B E = 02_warm_intimate` vs `WAV B = 01_studio_neutral`, `WAV E = 03_crisp_documentary`), `run_presets_v4_it.py` preserves **all four** reference/approved presets plus the three new dynamic variants under **one shared `A–G` randomization mapping** across both WAV and M4B (`blind_wav_it_X.wav` and `blind_m4b_it_X.m4b` are always the same preset):

| Preset | Role in v4 | Dur (`seg_it`) | WPM | $F_0$ Median (Range) | LUFS / TP | WER | M4B Dur (3 ch) |
|---|---|---|---|---|---|---|---|
| `01_studio_neutral` | WAV `B` / Permissive Mastered Original | `43.42s` | `127.1` | `97.15 Hz (10.67 st)` | `-19.2 / -1.4 dBTP` | `0.054` | `178.43s` |
| `05_deep_gravitas` | M4B `B` (Deep, calm, pleasant) | `46.91s` | `117.7` | `88.94 Hz (9.77 st)` | `-19.2 / -1.4 dBTP` | `0.043` | `192.02s` |
| `03_crisp_documentary` | WAV `E` (Balanced intermediate) | `41.61s` | `132.7` | `99.46 Hz (11.02 st)` | `-19.2 / -1.4 dBTP` | `0.054` | `171.24s` |
| `02_warm_intimate` | M4B `E` (Balanced intermediate) | `45.55s` | `121.2` | `91.59 Hz (9.82 st)` | `-19.1 / -1.4 dBTP` | `0.043` | `186.73s` |
| `08_dynamic_articulate_v1` | Contrasting Dynamic (Praat, +1.6 st) | `39.87s` | `138.4` | `105.54 Hz (12.78 st)` | `-19.2 / -1.3 dBTP` | `0.054` | `164.33s` |
| `09_dynamic_articulate_v2` | Contrasting Dynamic (Praat, +2.2 st) | `40.37s` | `136.7` | `109.49 Hz (13.78 st)` | `-19.2 / -1.3 dBTP` | `0.054` | `166.31s` |
| `10_dynamic_articulate_v3` | Contrasting Dynamic (Permissive Brisk) | `39.39s` | `140.1` | `97.43 Hz (10.66 st)` | `-19.3 / -1.3 dBTP` | `0.054` | `162.45s` |

All 7 WAVs and 7 M4Bs are in `internal listening packs / voice_design_listening_v4/it/` with `0` clipped samples and `0.000000s` M4B chapter timestamp error.



