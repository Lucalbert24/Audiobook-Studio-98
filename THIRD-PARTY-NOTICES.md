# Third-Party Software Notices

Audiobook Studio 98's original source code and artwork are licensed under the [MIT License](LICENSE).

## 1. Bundled Lightweight Controller Runtime

The macOS `.app` bundle includes only a stripped, stdlib-only relocatable CPython 3.12 runtime (`Contents/Resources/controller-python`) so the local loopback UI controller starts immediately with zero pre-installed tools:

| Component | License & Source |
|---|---|
| Python 3.12 (stdlib-only controller runtime) | [PSF License Version 2](https://docs.python.org/3/license.html) |
| macOS AppKit, AVFoundation, CryptoKit, Network, WebKit | Apple macOS System Frameworks |

## 2. User-Provisioned Inference Runtime Components

When you run host setup (`Install on This Mac` or `Set Up Remote Mac`), the installer downloads the following pinned packages directly from their public registries into `~/Library/Application Support/Studio98 Public/runtime/` (never bundled inside the `.app` DMG or ZIP). Exact URLs, licenses, and SHA-256 hashes are recorded in [`installer/native-manifest.json`](installer/native-manifest.json) and [`installer/python-manifest.json`](installer/python-manifest.json).

| Component | License & Source |
|---|---|
| Astral `uv` (`0.13.16` ARM64 auto-bootstrap) | [Apache-2.0 or MIT](https://github.com/astral-sh/uv) |
| Micromamba bootstrap (`2.5.0` ARM64) | [BSD-3-Clause](https://github.com/mamba-org/mamba/blob/main/LICENSE) |
| MLX, MLX Audio, MLX Whisper | [MLX MIT](https://github.com/ml-explore/mlx/blob/main/LICENSE) · [MLX Audio MIT](https://github.com/Blaizzy/mlx-audio/blob/main/LICENSE) · [MLX Whisper MIT](https://github.com/ml-explore/mlx-examples/blob/main/whisper/LICENSE) |
| `mistral-common` (including audio extra) | [Apache-2.0](https://github.com/mistralai/mistral-common/blob/main/LICENSE) |
| NumPy, SoundFile, RapidFuzz, Pillow | [NumPy BSD-3-Clause](https://github.com/numpy/numpy/blob/main/LICENSE.txt) · [SoundFile BSD-3-Clause](https://github.com/bastibe/python-soundfile/blob/master/LICENSE) · [RapidFuzz MIT](https://github.com/rapidfuzz/RapidFuzz/blob/main/LICENSE) · [Pillow MIT-CMU](https://github.com/python-pillow/Pillow/blob/main/LICENSE) |
| FFmpeg & ffprobe (pinned Conda package) | [FFmpeg LGPL/GPL terms](https://ffmpeg.org/legal.html) (user-provisioned at setup) |
| Poppler PDF utilities (`pdftotext`, `pdfinfo`) | [GPL-2.0-or-later](https://poppler.freedesktop.org/) (user-provisioned external CLI at setup) |
| Tesseract OCR & language data | [Apache-2.0](https://github.com/tesseract-ocr/tesseract/blob/main/LICENSE) |

## 3. Optional User-Provisioned Voice DSP Profile (`installer/voice.in`)

Italian `Gravitas` and `Classic` synthesis post-processing uses an optional user-provisioned Voice DSP package set installed only when explicitly requested and accepted by the user (`Install Voice Enhancements...`):

| Component | License & Source |
|---|---|
| `scipy==1.18.1` | [BSD-3-Clause](https://github.com/scipy/scipy/blob/main/LICENSE.txt) |
| `pyloudnorm==0.2.0` | [MIT](https://github.com/csteinmetz1/pyloudnorm/blob/master/LICENSE) |
| `praat-parselmouth==0.4.7` (Praat prosody engine) | [GPL-3.0-or-later](https://github.com/YannickJadoul/Parselmouth/blob/master/LICENSE) — optional user-provisioned component, **never** bundled in `.app`, DMG, or ZIP |
