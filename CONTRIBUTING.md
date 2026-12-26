# Contributing to Audiobook Studio 98

Thank you for testing and contributing to **Audiobook Studio 98**!

## Development Setup (macOS Apple Silicon)

Requirements:
- Apple Silicon Mac (`arm64`), macOS 26 or newer
- Python 3.12+, Node.js 22+, Swift / Xcode Command Line Tools, and `uv`

```sh
make setup
make test
make lint
```

To run the local development controller on an isolated data directory (`/tmp/studio98-dev-data` on port `18765`):

```sh
make dev
```

To build `dist/Audiobook Studio 98.app` and run native AddressSanitizer / WKWebView lifecycle checks:

```sh
bash macos/scripts/build-app.sh
bash macos/scripts/test-native-lifecycle.sh
```

## Contribution Guidelines

1. **Preserve Validated Synthesis & Verification Guardrails:**
   - Do not alter validated Voxtral synthesis parameters, linguistic compilation rules, dual-ASR verification gates (Whisper + Qwen3-ASR), adaptive memory guards, or narrator DSP presets without reproducible dual-ASR and memory-pressure validation.
   - Never reintroduce simulated conversion loops, mock book records, or fake "Preview Mode" backends.
2. **Bilingual Interface Parity (`IT` / `EN`):**
   - Every user-facing UI string must be added to both `LOCALES.en` and `LOCALES.it` in [`ui/src/i18n/locales.js`](ui/src/i18n/locales.js) with matching `{placeholder}` variables.
   - `ui/tests/i18n_and_voice_library.test.mjs` enforces 100% key and placeholder parity.
3. **Privacy & Repository Hygiene:**
   - Never commit copyrighted books, private EPUB/PDF fixtures, model weights (`.safetensors`), job directories, SSH host configs/keys, or hardcoded personal paths (`/Users/<username>/...`).
   - Use synthetic in-memory fixtures in unit and integration tests.
4. **Licensing:**
   - By submitting a pull request, you agree that your original code and documentation contributions are licensed under the repository's [MIT License](LICENSE).
