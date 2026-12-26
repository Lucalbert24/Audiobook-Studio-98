# Troubleshooting & Diagnostics Guide (`v1.0.0-beta.1`)

## 1. macOS Gatekeeper / Unverified Developer Prompt on First Launch

**Symptom:** macOS displays *"Audiobook Studio 98 cannot be opened because the developer cannot be verified"* after downloading the DMG or ZIP from GitHub.

**Cause & Fix:** Public beta binaries use strict ad-hoc signing (`codesign --verify --deep --strict`) without Apple Developer ID notarization.
1. Verify your download checksum against `SHA256SUMS`:
   ```sh
   shasum -a 256 -c SHA256SUMS
   ```
2. Either open **System Settings → Privacy & Security** and click **Open Anyway**, or remove the quarantine extended attribute:
   ```sh
   xattr -dr com.apple.quarantine "/Applications/Audiobook Studio 98.app"
   ```

---

## 2. Memory Pressure, Worker Recycling, or 8 GB Qualification Stops

**Symptom:** During setup on an 8 GB Mac, 6-bit hardware qualification reports a `GateStop` memory-guard trigger, or during long-form conversion you see *"Optimizing memory before continuing…"* / *"Restarting synthesis worker from saved checkpoint…"*.

**Explanation & Fix:**
- **Automatic Worker Recycling is Normal on 8 GB Macs:** During long audiobooks under the 4-bit Low-Memory profile, Studio's Adaptive Synthesis Supervisor proactively recycles MLX worker subprocesses at clean checkpoint boundaries to reclaim wired Metal memory and keep macOS swap bounded. Zero audio is lost.
- **If 6-bit Qualification Fails on an 8 GB Mac:**
  1. Close memory-heavy applications (browsers with many tabs, Xcode, Docker, local LLMs).
  2. Click **Enable Low-Memory 4-bit…** in **1. Processing Host** (or **Manage Hosts…**) to opt in to `Voxtral-4B-TTS-2603-mlx-4bit` (`-914 MiB` peak MLX memory), or run:
     ```sh
     "/Applications/Audiobook Studio 98.app/Contents/Resources/installer/studio" provision-4bit
     ```
  3. Alternatively, connect a 16 GB+ Apple Silicon Mac over OpenSSH (**Add Remote Mac…**).

---

## 3. Interrupted Model Downloads or Missing `uv` / `pip`

**Symptom:** Network drops while downloading ~5.7 GiB of pinned models, or your Mac has no Homebrew, Xcode Command Line Tools, global `uv`, or `pip`.

**Fix:**
- Click **Install on This Mac** (or **Retry**) again. Downloads stream into `.part` files using HTTP `Range` resumption and verify exact byte counts + SHA-256 digests before activation.
- Studio includes an automatic, SHA-256-pinned ARM64 `uv` bootstrap (`scripts/studio98/uv_bootstrap.py`) into `~/Library/Application Support/Studio98 Public/runtime/native/bin/uv`, so neither global `uv` nor `pip` is required in `PATH`.

---

## 4. Italian `Gravitas` or `Classic` Shows Optional Voice DSP Missing

**Symptom:** `Original` and all 5 English voices are immediately available for synthesis after host setup, while `Gravitas` and `Classic` indicate optional Voice DSP is not installed on the selected host.

**Fix:**
- `Gravitas` and `Classic` use `praat-parselmouth==0.4.7` (`GPL-3.0`), which is intentionally kept as an optional user-provisioned component rather than bundled inside the MIT-licensed `.app`.
- Click **Install Voice Enhancements...** next to the Narrator selector, review and accept the package notice, and click **Install on Selected Host**. (Note: all 8 ~2-minute demonstrations in the **Voice Library** tab work immediately without installing Voice DSP.)

---

## 5. OpenSSH Remote Host Connection or RC18 Upgrade (`Update Required`)

**Symptom:** A remote Mac shows `Offline` or `Update required` (`Backend version 1.0.0-rc18 does not match application version 1.0.0-beta.1`).

**Fix:**
- **If `Update required`:** Open **Manage Hosts…** and click **Update to 1.0.0-beta.1**. Studio atomically deploys `~/Library/Application Support/Studio98 Public/backends/1.0.0-beta.1` over SSH while reusing existing remote `runtime/`, `models/`, and `jobs/` untouched.
- **If `Offline`:** Verify the remote Mac is awake, **System Settings → General → Sharing → Remote Login** is enabled, and Studio's SSH public key (`Copy Studio SSH Public Key`) is present in `~/.ssh/authorized_keys` (`chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys`) on the remote Mac.

---

## 6. Resuming Interrupted Jobs & Reporting Issues

- Historical stopped, failed, or `needs_review` jobs never auto-open at launch. Open the **Completed Library** tab, locate the job under **Needs Review & Stopped Jobs**, click **Open Job...** (or **Open Review...**), and click **Resume Existing Job**.
- If reporting a bug on GitHub, include the diagnostic error code (shown in brackets, e.g., `[recognizer_failed]` or `[version_mismatch]`) and relevant lines from **Technical Logs...**, redacting personal usernames, hostnames, and private book titles.
