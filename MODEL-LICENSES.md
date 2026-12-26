# Model & Voice Demonstration Licenses

Audiobook Studio 98 never bundles AI model weights inside the application archive or Git repository. When you provision a Local or Remote Processing Host, Studio downloads pinned, SHA-256-verified snapshots from Hugging Face after license review ([`installer/models.json`](installer/models.json) and [`installer/models-lowmem.json`](installer/models-lowmem.json)).

## 1. Provisioned AI Models

| Model | Pinned Revision | Profile | License |
|---|---|---|---|
| Mistral AI `Voxtral-4B-TTS-2603` (`mlx-community/Voxtral-4B-TTS-2603-mlx-6bit` + preset voice embeddings) | `11682c79d1bdda7a500fa146276459e3c6e253ad` | Default 6-bit (16 GB+ recommended) | [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/) |
| Mistral AI `Voxtral-4B-TTS-2603` (`mlx-community/Voxtral-4B-TTS-2603-mlx-4bit` + preset voice embeddings) | `f98fc91b9cb5adc7dab56102c690458276c14c6a` | Experimental opt-in 4-bit Low-Memory (8 GB Macs) | [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/) |
| OpenAI `whisper-large-v3-turbo` (`mlx-community/whisper-large-v3-turbo`) | `a4aaeec0636e6fef84abdcbe3544cb2bf7e9f6fb` | Primary ASR verifier | [MIT](https://github.com/openai/whisper/blob/main/LICENSE) |
| Alibaba `Qwen3-ASR-0.6B` (`mlx-community/Qwen3-ASR-0.6B-8bit`) | `89e96d92ba34aca20b3e29fb10cc284097d1219f` | Secondary peer ASR verifier | [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) |

- **Voxtral Non-Commercial Terms:** Voxtral weights and reference-voice embeddings are licensed under **Creative Commons Attribution-NonCommercial 4.0 International (CC BY-NC 4.0)**. Attribute **Mistral AI** as the model creator and **MLX Community** for the Apple Silicon MLX quantization when sharing materials covered by CC BY-NC 4.0.
- **Whisper & Qwen3-ASR:** Used exclusively for local automated transcription, alignment, and quality verification.
- **Book Copyright:** The copyright of any input book or document remains independent of Audiobook Studio 98's MIT code license and the model licenses. Only convert texts you own or are authorized to process.

## 2. Bundled Voice Library Audio Demonstrations (`CC BY-NC 4.0`)

The 8 bundled ~2-minute narrator demonstration files in [`ui/src/assets/voice-library/`](ui/src/assets/voice-library/) (`it_original.m4a`, `it_gravitas.m4a`, `it_classic.m4a`, `en_neutral_male.m4a`, `en_neutral_female.m4a`, `en_casual_male.m4a`, `en_casual_female.m4a`, `en_cheerful_female.m4a`) were synthesized from original literary passages (*La lanterna dell'orologiaio* and *The Clockmaker's Lantern*, © 2026 Luca Alberti) using `mlx-community/Voxtral-4B-TTS-2603-mlx-6bit` (`11682c79d1bdda7a500fa146276459e3c6e253ad`) and Studio's approved post-processing profiles.

- **License for Bundled Audio Assets:** [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/) (Non-Commercial use and redistribution with attribution to Mistral AI, MLX Community, and Luca Alberti).
- **Note on Audio Post-Processing:** Pre-rendered audio waveforms produced using DSP tools (including Praat/Parselmouth for `it_gravitas.m4a` and `it_classic.m4a`) are ordinary audio data outputs and do not impose GPL copyleft obligations on the MIT-licensed application source code.
