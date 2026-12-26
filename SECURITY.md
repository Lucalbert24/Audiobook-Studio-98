# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| `1.0.0-beta.x` | Yes |
| `< 1.0.0-beta.1` (internal RCs) | No |

## Security Architecture Highlights

- **Loopback-Only Authenticated Controller:** The local controller binds exclusively to `127.0.0.1` on an ephemeral port, enforces per-session bearer/cookie authentication (`hmac.compare_digest`), blocks cross-origin requests (`Origin` / `Sec-Fetch-Site`), and rejects unexpected request bodies or `Transfer-Encoding` framing.
- **Strict OpenSSH Pinning:** Remote Mac connections use `/usr/bin/ssh` with `BatchMode=yes`, `StrictHostKeyChecking=yes`, `ClearAllForwardings=yes`, bounded timeouts, and user-confirmed Ed25519 host key fingerprints stored with `0600` permissions under `~/Library/Application Support/Studio98 Public/ssh/`.
- **SHA-256 Pinned Provisioning:** Micromamba, Astral `uv`, Python wheel lockfiles (`--require-hashes`), remote backend archives (`Studio98-Backend.tgz`), model files (`.part` + SHA-256), and delivered `.m4b` audiobooks are cryptographically verified before activation or Desktop delivery.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Instead, use **GitHub Private Vulnerability Reporting** (`Security → Report a vulnerability` on this repository). Include:
1. Affected version (`VERSION` / build ID from `release-manifest.json`).
2. Minimal reproduction steps (redacting all personal paths, hostnames, and private files).
3. Impact assessment (e.g., loopback API boundary, SSH transport, or installer integrity).

We aim to acknowledge reports within 72 hours and publish coordinated fixes in the next beta or stable release.
