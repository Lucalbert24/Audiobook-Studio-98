"""Approved narrator definitions, license metadata, and preview asset lookup."""
from __future__ import annotations

from pathlib import Path

from studio98.voxtral import ENGLISH_VOICES

PREVIEW_DIR = Path(__file__).resolve().parent / "assets" / "previews"
VOICE_LIBRARY_DIR = Path(__file__).resolve().parents[2] / "ui" / "src" / "assets" / "voice-library"

ITALIAN_NARRATORS = (
    {
        "id": "original",
        "name": "Original",
        "language": "it",
        "voice": "it_male",
        "postprocess": "none",
        "description": "Unprocessed Voxtral Italiano voice.",
        "requiresGplDsp": False,
        "license": "permissive",
    },
    {
        "id": "gravitas",
        "name": "Gravitas",
        "language": "it",
        "voice": "it_male",
        "postprocess": "gravitas",
        "description": "Deep, calm, warm literary narrator (approved v4-A).",
        "requiresGplDsp": True,
        "license": "GPL-3.0 (optional praat-parselmouth)",
    },
    {
        "id": "classic",
        "name": "Classic",
        "language": "it",
        "voice": "it_male",
        "postprocess": "classic",
        "description": "Natural, brisk, articulate narrator (approved v4-D).",
        "requiresGplDsp": True,
        "license": "GPL-3.0 (optional praat-parselmouth)",
    },
)

_EN_META = {
    "neutral_male": ("Neutral Male", "Balanced, clear male Voxtral voice (default)."),
    "neutral_female": ("Neutral Female", "Balanced, clear female Voxtral voice."),
    "casual_male": ("Casual Male", "Warm, conversational male Voxtral voice."),
    "casual_female": ("Casual Female", "Warm, conversational female Voxtral voice."),
    "cheerful_female": ("Cheerful Female", "Bright, expressive female Voxtral voice."),
}

ENGLISH_NARRATORS = tuple(
    {
        "id": voice,
        "name": _EN_META[voice][0],
        "language": "en",
        "voice": voice,
        "postprocess": "permissive_master" if voice != "neutral_male" else "none",
        "description": _EN_META[voice][1],
        "requiresGplDsp": False,
        "license": "permissive",
    }
    for voice in ENGLISH_VOICES
)


def _probe_python_dsp(python_exe: Path | None = None) -> dict:
    """Return exact availability of DSP packages in the active or host TTS Python."""
    import json
    import os
    import subprocess
    import sys

    if python_exe is None:
        try:
            from studio98.runtime import python as runtime_python
            candidate = runtime_python("tts")
            if candidate.is_file():
                python_exe = candidate
        except Exception:
            python_exe = None

    # Compare lexical abspaths (NOT .resolve()), because Python venv symlinks
    # point to the same underlying CPython binary while isolating site-packages via sys.prefix.
    if python_exe is not None and os.path.abspath(str(python_exe)) != os.path.abspath(sys.executable):
        try:
            proc = subprocess.run(
                [
                    str(python_exe),
                    "-sB",
                    "-c",
                    (
                        "import json\n"
                        "out = {}\n"
                        "for mod in ('numpy', 'scipy', 'pyloudnorm', 'parselmouth'):\n"
                        "    try:\n"
                        "        __import__(mod)\n"
                        "        out[mod] = True\n"
                        "    except ImportError:\n"
                        "        out[mod] = False\n"
                        "print(json.dumps(out))\n"
                    ),
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0:
                lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
                if lines:
                    data = json.loads(lines[-1])
                    if isinstance(data, dict):
                        return {k: bool(data.get(k)) for k in ("numpy", "scipy", "pyloudnorm", "parselmouth")}
        except (OSError, subprocess.SubprocessError, ValueError):
            pass

    status = {}
    for mod in ("numpy", "scipy", "pyloudnorm", "parselmouth"):
        try:
            __import__(mod)
            status[mod] = True
        except ImportError:
            status[mod] = False
    return status


def praat_available(python_exe: Path | None = None) -> bool:
    return bool(_probe_python_dsp(python_exe).get("parselmouth"))


def dsp_available(python_exe: Path | None = None) -> bool:
    st = _probe_python_dsp(python_exe)
    return bool(st.get("numpy") and st.get("scipy") and st.get("pyloudnorm"))


def install_voice_dsp(python_exe: Path | None = None, *, accept_licenses: bool = False) -> dict:
    """Install optional pinned Voice DSP dependencies (installer/voice.in) into the host TTS runtime."""
    import subprocess

    if not accept_licenses:
        raise ValueError("Explicit user consent and license acceptance are required before installing optional Voice DSP.")

    root = Path(__file__).resolve().parents[2]
    voice_in = root / "installer" / "voice.in"
    if not voice_in.is_file():
        raise FileNotFoundError(f"Missing optional Voice DSP requirements file: {voice_in}")

    if python_exe is None:
        from studio98.runtime import python as runtime_python
        python_exe = runtime_python("tts")
    target_py = Path(python_exe)
    if not target_py.is_file():
        raise FileNotFoundError("Host TTS Python runtime is not installed. Complete host setup first.")

    def _snapshot_versions(py_exe: Path) -> dict:
        check = subprocess.run(
            [
                str(py_exe), "-sB", "-c",
                (
                    "import json\n"
                    "from importlib.metadata import version, PackageNotFoundError\n"
                    "pkgs = ('mlx', 'mlx-audio', 'mistral-common', 'numpy', 'scipy')\n"
                    "out = {}\n"
                    "for p in pkgs:\n"
                    "    try: out[p] = version(p)\n"
                    "    except PackageNotFoundError: out[p] = None\n"
                    "print(json.dumps(out))\n"
                ),
            ],
            capture_output=True, text=True, timeout=15, check=False,
        )
        if check.returncode == 0 and (check.stdout or "").strip():
            import json as _json
            return _json.loads((check.stdout or "").strip().splitlines()[-1])
        return {}

    before_versions = _snapshot_versions(target_py)

    from studio98.uv_bootstrap import ensure_uv
    uv_bin = ensure_uv()

    proc = subprocess.run(
        [
            str(uv_bin), "pip", "install",
            "--python", str(target_py),
            "--no-deps",
            "-r", str(voice_in),
        ],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    if proc.returncode != 0:
        from studio98.text import redact_diagnostic
        raw_tail = (proc.stderr or proc.stdout or "").strip()[-400:]
        safe_tail = redact_diagnostic(raw_tail, max_len=200)
        suffix = f": {safe_tail}" if safe_tail else ""
        raise RuntimeError(f"Optional Voice DSP installation failed (exit {proc.returncode}){suffix}")

    after_versions = _snapshot_versions(target_py)
    changed = {
        k: (before_versions.get(k), after_versions.get(k))
        for k in ("mlx", "mlx-audio", "mistral-common", "numpy")
        if before_versions.get(k) is not None and before_versions.get(k) != after_versions.get(k)
    }
    if changed:
        raise RuntimeError(f"Pinned runtime package versions changed unexpectedly: {changed}")

    status = _probe_python_dsp(target_py)
    if not all(status.values()):
        missing = [k for k, ok in status.items() if not ok]
        raise RuntimeError(f"Optional Voice DSP verification failed; still missing: {', '.join(missing)}")

    return {
        "installed": True,
        "installer": "uv",
        "uvPath": str(uv_bin),
        "packages": status,
        "pinnedVersionsUnchanged": True,
        "narrators": list_narrators(python_exe=target_py),
    }


def default_narrator(language: str) -> str:
    if language == "it":
        return "original"
    if language == "en":
        return "neutral_male"
    raise ValueError(f"Unsupported language: {language}")


def resolve_narrator(language: str, narrator_id: str | None = None) -> dict:
    chosen = narrator_id or default_narrator(language)
    pool = ITALIAN_NARRATORS if language == "it" else ENGLISH_NARRATORS if language == "en" else ()
    for item in pool:
        if item["id"] == chosen:
            return item
    raise ValueError(f"Unsupported narrator '{chosen}' for language '{language}'")


_PKG_MAP = {
    "numpy": "numpy",
    "scipy": "scipy==1.18.1",
    "pyloudnorm": "pyloudnorm==0.2.0",
    "parselmouth": "praat-parselmouth==0.4.7",
}


def list_narrators(language: str | None = None, *, python_exe: Path | None = None) -> list[dict]:
    status = _probe_python_dsp(python_exe)
    has_praat = bool(status.get("parselmouth"))
    has_dsp = bool(status.get("numpy") and status.get("scipy") and status.get("pyloudnorm"))
    items = []
    for item in (*ITALIAN_NARRATORS, *ENGLISH_NARRATORS):
        if language and item["language"] != language:
            continue
        missing = []
        if item["postprocess"] != "none":
            for mod in ("numpy", "scipy", "pyloudnorm"):
                if not status.get(mod):
                    missing.append(_PKG_MAP[mod])
            if item["requiresGplDsp"] and not has_praat:
                missing.append(_PKG_MAP["parselmouth"])
        available = not missing
        preview = preview_path(item["language"], item["id"])
        items.append({
            **item,
            "available": available,
            "missingPackages": missing,
            "voiceDspStatus": status,
            "previewAvailable": preview.is_file(),
            "previewUrl": f"/api/v1/preview?language={item['language']}&narrator={item['id']}",
        })
    return items


def preview_path(language: str, narrator_id: str | None = None) -> Path:
    item = resolve_narrator(language, narrator_id)
    return PREVIEW_DIR / f"{item['language']}_{item['id']}.wav"


def voice_library_audio_path(language: str, narrator_id: str | None = None) -> Path:
    item = resolve_narrator(language, narrator_id)
    return VOICE_LIBRARY_DIR / f"{item['language']}_{item['id']}.m4a"


def voice_library_manifest() -> dict:
    import json

    manifest_file = VOICE_LIBRARY_DIR / "voice-library.json"
    if manifest_file.is_file():
        try:
            loaded = json.loads(manifest_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return loaded
        except (OSError, ValueError):
            pass
    return {
        "schemaVersion": 1,
        "narrators": [
            {
                "key": f"{item['language']}_{item['id']}",
                "id": item["id"],
                "language": item["language"],
                "name": item["name"],
                "voice": item["voice"],
                "dspProfile": item["postprocess"],
                "requiresOptionalGplDspForSynthesis": bool(item["requiresGplDsp"]),
                "assetFile": f"{item['language']}_{item['id']}.m4a",
                "assetPath": f"./src/assets/voice-library/{item['language']}_{item['id']}.m4a",
                "apiAudioUrl": f"/api/v1/voice-library/audio?language={item['language']}&narrator={item['id']}",
                "available": voice_library_audio_path(item["language"], item["id"]).is_file(),
            }
            for item in (*ITALIAN_NARRATORS, *ENGLISH_NARRATORS)
        ],
    }
