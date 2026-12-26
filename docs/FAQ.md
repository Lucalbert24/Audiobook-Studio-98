# Frequently Asked Questions (FAQ)

**Does Audiobook Studio 98 use any cloud TTS or paid API?**  
No. All text normalization, chapter analysis, Voxtral TTS synthesis, Whisper + Qwen3-ASR dual verification, and M4B assembly run 100% locally on your Mac (or on another Mac you control over OpenSSH).

**Can I listen to all narrators before downloading ~5.7 GiB of AI models?**  
Yes. Open the **Voice Library (8)** tab immediately after launching the app to play, pause, and seek through complete ~2-minute demonstrations of all 3 Italian and 5 English production narrators.

**Can I use an Italian interface to create an English audiobook (or vice versa)?**  
Yes. Interface language (`IT | EN` in the bottom-right taskbar) and audiobook narration language (**3. Audiobook Narration Language & Voice**) are completely separate settings. You can switch `IT | EN` live during an active conversion without interrupting synthesis.

**Do I need 16 GB of RAM, or does an 8 GB Apple Silicon Mac work?**  
16 GB+ unified memory is recommended for comfortable generation with the default 6-bit model. However, 8 GB Apple Silicon Macs remain supported (no hard 16 GB minimum) through sequential hardware qualification, the experimental opt-in 4-bit Low-Memory profile, adaptive memory guards, automatic worker recycling, and checkpoint recovery — or by connecting to a 16 GB+ Remote Mac over OpenSSH.

**How do I resume an interrupted audiobook or approve flagged passages?**  
Open the **Completed Library** tab, find the job under **Needs Review & Stopped Jobs**, and click **Open Job...** → **Resume Existing Job**. Every verified WAV chunk and ASR receipt on disk is reused. If dual-ASR flags passages for human review (`needs_review`), listen to the flagged chunks in the dialog, check the confirmation box, and click **Approve Reviewed Audio**.

**Why did macOS Gatekeeper prompt on first launch?**  
Public beta builds use ad-hoc code signing (`notarized: false`). Verify `SHA256SUMS` first, then allow the app via **System Settings → Privacy & Security → Open Anyway** or `xattr -dr com.apple.quarantine "/Applications/Audiobook Studio 98.app"`. See [Troubleshooting](TROUBLESHOOTING.md).
