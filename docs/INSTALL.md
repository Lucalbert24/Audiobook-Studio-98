# Installation, Host Setup & Upgrade Guide (`v1.0.0-beta.1`)

> Per la guida completa in italiano, consulta **[docs/INIZIA-QUI.md](INIZIA-QUI.md)**.

## 1. System Requirements & Hardware Recommendations

- **Architecture & OS:** Apple Silicon Mac (`arm64`: M1, M2, M3, M4 series) running **macOS 26 or newer**.
- **Recommended Memory:** **16 GB or more of unified memory** for comfortable sustained audiobook generation using the default `Voxtral-4B-TTS-2603-mlx-6bit` (`384 MiB` MLX cache) profile.
- **8 GB Unified Memory Support (Experimental Low-Memory Profile):**
  - Audiobook Studio 98 **does not** enforce a hard 16 GB minimum (`8 GB` is the minimum local synthesis tier).
  - Macs with 8 GB unified memory run an empirical sequential hardware qualification and can opt in to the validated **4-bit Low-Memory profile** (`mlx-community/Voxtral-4B-TTS-2603-mlx-4bit`, `-914 MiB` peak MLX memory), protected by phase-aware adaptive memory guards, automatic checkpoint-boundary worker recycling, and lossless checkpoint resumption.
  - Alternatively, an 8 GB Mac can act as a zero-download remote client driving a 16 GB+ Mac over OpenSSH.
  - *Note:* Throughput and worker recycling frequency vary with chip generation, available free RAM, background apps, thermal/power conditions, and workload.
- **Disk Space:** ~20 GiB free disk space on the processing host for a fresh local runtime + model installation (remote-only client Macs need < 200 MB).

---

## 2. Install & Launch the Application

1. Download `Audiobook-Studio-98-1.0.0-beta.1-macos-arm64.dmg` (or `.zip`) and `SHA256SUMS` from GitHub Releases, then verify the SHA-256 digest:
   ```sh
   shasum -a 256 -c SHA256SUMS
   ```
2. Open the DMG and drag **Audiobook Studio 98.app** into `/Applications` (or extract the `.zip` and run `Install Audiobook Studio 98.command`, which installs into `~/Applications` and archives any prior `.app` version as a rollback `.zip`).
3. **Ad-Hoc Signing & macOS Gatekeeper Notice:**
   - Public beta builds are ad-hoc signed (`codesign --verify --deep --strict`) and are **not Apple-notarized** (`notarized: false` in `release-manifest.json`).
   - If macOS displays an unverified-developer prompt on first launch, verify `SHA256SUMS` first, then either:
     - Open **System Settings → Privacy & Security** and click **Open Anyway**, or
     - Remove the browser quarantine attribute in Terminal:
       ```sh
       xattr -dr com.apple.quarantine "/Applications/Audiobook Studio 98.app"
       ```
4. **Select Interface Language (`Italiano` / `English`):**
   - On first launch, Studio displays a language picker pre-selecting your macOS system language (falling back to English for unsupported locales).
   - Your choice is saved in `~/Library/Application Support/Studio98 Public/ui-preferences.json`.
   - You can switch between **`IT`** and **`EN`** live at any time from the bottom-right Win98 desktop taskbar (or **Themes & Settings**) without restarting the app or active conversions, and independently of the audiobook narration language.

---

## 3. Audition Narrators in the Integrated Voice Library (Zero Setup Needed)

Open the **Voice Library (8)** tab (or click **Voice Library (~2m Demos)…** in section 3) immediately after launching the app — no model download or host provisioning is required:
- Play, pause, and seek through complete ~2-minute natural-tempo literary demonstrations for all 3 Italian narrators (`Original`, `Gravitas`, `Classic`) and all 5 English narrators (`Neutral Male`, `Neutral Female`, `Casual Male`, `Casual Female`, `Cheerful Female`).
- Inspect model revision (`11682c79d1bdda7a500fa146276459e3c6e253ad`, `6-bit`), DSP profile, and Whisper + Qwen3-ASR WER verification badges, and click **Use for Audiobook** to select your preferred narrator.

---

## 4. Local Processing Host Setup (`This Mac`)

1. In **1. Processing Host**, select **This Mac** and click **Install on This Mac**.
2. Studio automatically provisions:
   - Native audio/PDF/OCR tools (`ffmpeg`, `ffprobe`, `pdftotext`, `tesseract`, Python) via Micromamba (`native.lock`).
   - Isolated hash-verified Python virtual environments (`tts`, `whisper`, `peer`) — automatically bootstrapping a SHA-256-verified ARM64 `uv` binary into `runtime/native/bin/uv` when global `uv` or `pip` is absent.
   - Pinned Hugging Face model snapshots (`Voxtral-4B-TTS-2603-mlx-6bit`, `whisper-large-v3-turbo`, `Qwen3-ASR-0.6B-8bit`), reusing valid files in `~/.cache/huggingface/hub` without re-downloading.
3. Studio then runs guarded sequential hardware qualification (`studio98.qualify --auto-provision`).
   - On 8 GB Macs, if 6-bit qualification trips the memory guard, dependencies and models remain intact and you can click **Enable Low-Memory 4-bit…** (or run `"/Applications/Audiobook Studio 98.app/Contents/Resources/installer/studio" provision-4bit`) to download and qualify the opt-in 4-bit Low-Memory model (`~2.37 GiB`).
4. **Optional Italian Voice DSP (`Gravitas` & `Classic`):**
   - To synthesize new audiobooks with `Gravitas` or `Classic` on a Ready host, click **Install Voice Enhancements...** in section 3, review the package licenses (`scipy`, `pyloudnorm`, and `praat-parselmouth` under GPL-3.0), and confirm. Studio installs them into the host's TTS environment using its managed `uv` binary without altering pinned MLX packages.

---

## 5. Remote Mac Setup over OpenSSH (`Add Remote Mac…`)

1. On the remote Apple Silicon Mac, open **System Settings → General → Sharing** and enable **Remote Login (SSH)**.
2. On your client Mac, click **Add Remote Mac…**, choose a detected `~/.ssh/config` alias or enter `hostname`/`IP`, user, and port, and click **1. Check SSH**.
3. Confirm the remote Mac's **Ed25519 Host Key Fingerprint (`SHA256:...`)**. If key authentication is not yet configured, click **Copy Studio SSH Public Key** and append it to `~/.ssh/authorized_keys` on the remote Mac.
4. Click **2. Trust Key & Inspect Remote Mac**, then click **Set Up Remote Mac** (or **Update to 1.0.0-beta.1** when upgrading an RC18 remote host). Studio deploys a SHA-256-verified backend archive to `~/Library/Application Support/Studio98 Public/backends/1.0.0-beta.1` while preserving shared `runtime/`, `models/`, and `jobs/`.

---

## 6. Upgrading from `v1.0.0-rc18` & Troubleshooting

- Existing `Studio98 Public` directories, `hosts.json` (`localQuantization`), cached models, completed library items, and interrupted job WAV/ASR checkpoints from RC17/RC18 are **100% compatible** and preserved automatically.
- Build-aware `WKWebView` cache invalidation automatically refreshes CSS/JS assets on upgrade while preserving `localStorage`, `ui-preferences.json`, jobs, and models.
- See **[docs/TROUBLESHOOTING.md](TROUBLESHOOTING.md)** for step-by-step diagnostics and recovery solutions.
