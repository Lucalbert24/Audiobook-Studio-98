# RC5 validation (Historical Snapshot)

> **Historical document:** This validation report records **`1.0.0-rc5`** results and is **not** current release acceptance for `1.0.0-beta.1` or Beta 2. See [PROJECT_STATE.md](PROJECT_STATE.md) for current validation status.

Tested on macOS 26.6.2 with Apple Silicon and 16 GB unified memory. The work starts from RC4 commit `c0e209c`. Model revisions, Python model locks, narration profiles, resource gates, sample code, ASR and synthesis harness sources match RC4.

| Check | Result |
|---|---|
| Welcome and visual QA | Three full Welcome designs evaluated. Eight native WKWebView captures cover the five shipping stages and storage, SSH and download errors. [Design studies](design/ART-DIRECTION.md) · [Wizard screenshots](screenshots/setup-rc5) |
| Fresh Local Mode | An empty application profile installed Python, FFmpeg and the three pinned Python profiles, then downloaded and SHA-256 verified all three model snapshots. A separate Studio conversion was active. The existing GPU gate stopped new smoke synthesis at verification, and the wizard preserved the downloaded files for Retry. |
| Cached Local Mode | The native wizard verified and reused the prior validated runtime and snapshots, reached Ready to Dream, showed Play Samples, persisted the configuration, and offered Open Studio as the sole primary action. |
| Fresh remote deployment | A private OpenSSH loopback server started with no Studio checkout. The native wizard compared the known host fingerprint, authenticated, installed the client runtime and deployed the bundled backend on the server. Server dependencies and model files were provisioned. The same GPU gate prevented the fresh server from generating its completion samples. |
| Remote Mode with existing components | A separate loopback test deployed into an existing verified server profile. The native wizard passed client runtime, SSH authentication, backend health and model integrity, saved the configuration and reached Ready to Dream. The client contained neither TTS runtime nor models. |
| SSH offline and reconnect | Strict host-key and public-key authentication passed. Stopping only the test SSH listener produced HTTP 503. The running broker reconnected after the listener restarted, and a restarted broker connected using the same persisted settings. |
| Storage, interruption and preservation | Storage checks reject insufficient space. Backend tests cover a real partial stream break in the downloader, range retry, digest validation, and copying compatible cache bytes without editing the original. A held test worker lock blocked provisioning and preserved its checkpoint bytes. |
| Regression | 53 Python tests, 13 frontend tests, the native AddressSanitizer lifecycle suite and wizard snapshot checks passed. |

The loopback equipment was isolated from the existing Studio jobs. A separate 8 GB Mac, a second physical server and a full macOS reboot were outside this test environment. The fresh download and install paths remain subject to a successful smoke synthesis when the GPU is available. Voice approval, Developer ID signing and Apple notarization remain pending.
