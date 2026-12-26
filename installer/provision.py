"""Install pinned Python profiles and verified, resumable local model files."""
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote
from urllib.request import Request, urlopen

from studio98.runtime import MODELS, MODELS_LOWMEM, ROOT
from studio98.text import atomic_json, sha

BLOCK = 4 * 1024**2


def _home() -> Path:
    env = os.environ.get("STUDIO98_HOME", "").strip()
    return Path(env) if env else (Path.home() / "Library/Application Support/Studio98 Public")


def _runtime() -> Path:
    return _home() / "runtime"


def _python(name: str) -> Path:
    return _runtime() / name / "bin/python"


def event(message, progress=None, *, phase="installing", **details):
    print(json.dumps({"phase": phase, "message": message, "progress": progress, **details}), flush=True)


def gib(size):
    return f"{size / 1024**3:.2f} GiB"


def _ca_file() -> str | None:
    for candidate in (
        _runtime() / "native/ssl/cacert.pem",
        Path("/etc/ssl/cert.pem"),
    ):
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def valid(file, item):
    try:
        return file.is_file() and file.stat().st_size == item["bytes"] and sha(file) == item["sha256"]
    except OSError:
        return False


def fetch(url, file, item, progress):
    if valid(file, item):
        progress(item["bytes"])
        return
    if file.exists() or file.is_symlink():
        # Corrupt or truncated target file on disk: remove it so .part download rebuilds cleanly.
        file.unlink(missing_ok=True)
    file.parent.mkdir(parents=True, exist_ok=True)
    partial = file.with_suffix(file.suffix + ".part")
    size = item["bytes"]
    tls = ssl.create_default_context(cafile=_ca_file())
    for attempt in range(5):
        received = partial.stat().st_size if partial.exists() else 0
        if received > size:
            partial.unlink()
            received = 0
        try:
            if received != size:
                headers = {"Accept-Encoding": "identity"}
                if received:
                    headers["Range"] = f"bytes={received}-"
                with urlopen(Request(url, headers=headers), timeout=45, context=tls) as response:
                    if response.status == 206:
                        content_range = response.headers.get("Content-Range", "")
                        if not re.fullmatch(fr"bytes {received}-\d+/{size}", content_range):
                            partial.unlink(missing_ok=True)
                            raise OSError("Unexpected HTTP Content-Range.")
                    elif response.status == 200:
                        received = 0
                    else:
                        raise OSError(f"Unexpected download response {response.status}.")
                    with partial.open("ab" if received else "wb") as stream:
                        while block := response.read(BLOCK):
                            if received + len(block) > size:
                                raise OSError("Model file exceeds the pinned size.")
                            stream.write(block)
                            received += len(block)
                            progress(received)
            if valid(partial, item):
                partial.replace(file)
                progress(size)
                return
            if partial.is_file() and partial.stat().st_size >= size:
                partial.unlink()
            raise OSError("File was incomplete or its SHA-256 differed from the pinned snapshot.")
        except (OSError, EOFError, HTTPException) as error:
            if attempt == 4:
                raise RuntimeError(f"Download failed for {item['path']}. Resume setup to continue.") from error
            event(f"Retrying {item['path']} ({attempt + 2}/5)…", phase="downloading_models")
            time.sleep(2**attempt)


def model_manifest(*, lowmem_only=False):
    if lowmem_only:
        return json.loads(MODELS_LOWMEM.read_text(encoding="utf-8"))
    override = os.environ.get("STUDIO98_MODELS_MANIFEST", "").strip()
    manifest_path = Path(override) if override else MODELS
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def model_path(model):
    return _home() / "models" / model["repo"].replace("/", "--") / model["revision"]


def _write_verified_receipt(target_dir: Path, model: dict) -> None:
    files_meta = {}
    for item in model["files"]:
        f = target_dir / item["path"]
        st = f.stat()
        files_meta[item["path"]] = {
            "bytes": item["bytes"],
            "mtime_ns": st.st_mtime_ns,
            "sha256": item["sha256"],
        }
    atomic_json(target_dir / ".studio-verified.json", {
        "repo": model["repo"],
        "revision": model["revision"],
        "verifiedAt": time.time(),
        "files": files_meta,
    })


def cached_file(model, item, target):
    repo = "models--" + model["repo"].replace("/", "--")
    hub = Path(os.environ.get("HF_HUB_CACHE", Path(os.environ.get("HF_HOME", Path.home() / ".cache/huggingface")) / "hub"))
    candidates = [hub / repo / "snapshots" / model["revision"] / item["path"]]
    seed_models = os.environ.get("STUDIO98_MODELS_CACHE_SEED", "").strip()
    if seed_models:
        candidates.insert(0, Path(seed_models) / model["repo"].replace("/", "--") / model["revision"] / item["path"])
    source = next((cand for cand in candidates if valid(cand, item)), None)
    if source is None:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temp:
        staging = Path(temp.name)
        try:
            with source.open("rb") as stream:
                shutil.copyfileobj(stream, temp, BLOCK)
            temp.flush()
            if not valid(staging, item):
                return False
            staging.replace(target)
        finally:
            staging.unlink(missing_ok=True)
    return True


def _model_url(repo: str, revision: str, relative: str) -> str:
    mirror = os.environ.get("STUDIO98_MODEL_MIRROR", "").strip().rstrip("/")
    if mirror:
        return f"{mirror}/{repo.replace('/', '--')}/{revision}/{quote(relative)}"
    return f"https://huggingface.co/{repo}/resolve/{revision}/{quote(relative)}"


def models(*, lowmem_only=False):
    changed = False
    verified_list = []
    for model in model_manifest(lowmem_only=lowmem_only):
        name, revision, repo = (model[key] for key in ("name", "revision", "repo"))
        target = model_path(model)
        total = sum(item["bytes"] for item in model["files"])
        done = 0
        event(f"Checking {name}", phase="validating", component=name, totalBytes=total)
        for item in model["files"]:
            relative = item["path"]
            file = target / relative
            url = _model_url(repo, revision, relative)
            last = 0.0

            def progress(offset, phase="downloading_models"):
                nonlocal last
                now = time.monotonic()
                if now - last >= 0.25 or offset == item["bytes"]:
                    last = now
                    event(f"{name} · {gib(done + offset)} of {gib(total)}", (done + offset) / total if total else 1.0,
                          phase=phase, component=name, completedBytes=done + offset, totalBytes=total,
                          file=relative, fileBytes=item["bytes"], fileReceived=offset)

            if valid(file, item):
                progress(item["bytes"], phase="validating")
            else:
                changed = True
                if cached_file(model, item, file):
                    progress(item["bytes"], phase="validating")
                else:
                    fetch(url, file, item, progress)
            done += item["bytes"]
        _write_verified_receipt(target, model)
        verified_list.append({"repo": repo, "revision": revision})
    return changed, verified_list


def profile_current(name):
    marker = _runtime() / name / ".studio-requirements"
    lock = ROOT / "installer" / (name + ".lock")
    return marker.is_file() and marker.read_text() == sha(lock) and _python(name).is_file()


def _has_module_pip(python_exe: str) -> bool:
    try:
        proc = subprocess.run(
            [python_exe, "-sB", "-m", "pip", "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def profile(name, repair=False):
    lock = ROOT / "installer" / (name + ".lock")
    marker = _runtime() / name / ".studio-requirements"
    lock_hash = sha(lock)
    if not repair and profile_current(name):
        return False
    event(f"Installing the {name} Python environment…", phase="installing", component=name)
    env_dir = _runtime() / name
    if repair and env_dir.exists():
        shutil.rmtree(env_dir, ignore_errors=True)
    subprocess.run([sys.executable, "-sB", "-m", "venv", "--without-pip", str(env_dir)], check=True)
    wheelhouse = os.environ.get("STUDIO98_WHEELHOUSE", "").strip()
    index_args = ["--no-index", "--find-links", wheelhouse] if wheelhouse else ["--index-url", "https://pypi.org/simple"]
    prefer_uv = os.environ.get("STUDIO98_PREFER_UV", "").strip() == "1"
    if not prefer_uv and _has_module_pip(sys.executable):
        subprocess.run([sys.executable, "-sB", "-m", "pip", "--isolated", "--python", str(_python(name)),
                        "install", "--no-cache-dir", "--disable-pip-version-check", "--no-input",
                        *index_args, "--require-hashes", "--only-binary=:all:",
                        "-r", str(lock), *(["--force-reinstall"] if repair else [])], check=True)
    else:
        from studio98.uv_bootstrap import ensure_uv
        uv_bin = ensure_uv(
            home=_home(),
            on_progress=lambda msg, p: event(msg, p, phase="installing", component="uv"),
        )
        subprocess.run([
            str(uv_bin), "pip", "install",
            "--python", str(_python(name)),
            "--no-cache",
            *index_args,
            "--require-hashes",
            "--only-binary", ":all:",
            "-r", str(lock),
            *(["--reinstall"] if repair else []),
        ], check=True)
    marker.write_text(lock_hash)
    return True


def samples_available():
    home = _home()
    return all((home / f"sample-{language}.wav").is_file() and
               (home / f"sample-{language}.wav").stat().st_size > 44 for language in ("it", "en"))


def verify(mode):
    if mode == "local":
        if not all(profile_current(name) for name in ("tts", "whisper", "peer")):
            raise RuntimeError("The installed Python environments need repair.")
        for model in model_manifest():
            target = model_path(model)
            event("Validating " + model["name"], phase="validating", component=model["name"])
            if not all(valid(target / item["path"], item) for item in model["files"]):
                raise RuntimeError("A model file failed its integrity check. Resume setup to repair it.")
            _write_verified_receipt(target, model)
    event("All required components verified", phase="completed", progress=1.0,
          samples=mode == "local" and samples_available())


def _write_dependencies_ready() -> None:
    locks = {name: sha(ROOT / "installer" / f"{name}.lock") for name in ("tts", "whisper", "peer")}
    atomic_json(_runtime() / "dependencies.ready", {"locks": locks, "verifiedAt": time.time()})


def _write_models_ready(verified_list: list[dict], *, filename: str = "models.ready") -> None:
    atomic_json(_runtime() / filename, {"models": verified_list, "verifiedAt": time.time()})


def main():
    mode, *flags = sys.argv[1:]
    if "--verify" in flags:
        verify(mode)
        return
    if mode == "local" and "--low-memory-4bit" in flags:
        _, verified_lowmem = models(lowmem_only=True)
        _write_models_ready(verified_lowmem, filename="models-lowmem.ready")
        event(
            "Optional Low-Memory 4-bit model verified",
            phase="completed",
            progress=1.0,
            lowMemory4BitReady=True,
        )
        return
    if mode == "local":
        for name in ("tts", "whisper", "peer"):
            profile(name, repair="--repair" in flags)
        _write_dependencies_ready()
        _, verified_models = models()
        _write_models_ready(verified_models)
        # Do NOT synthesize samples or touch local.ready before guarded hardware qualification runs.
        skip_sample = os.environ.get("STUDIO98_SKIP_SAMPLE_SYNTHESIS") == "1"
        if skip_sample:
            # Explicit test harness hook only (when qualification is intentionally bypassed in fake-model tests).
            ready = _runtime() / "local.ready"
            ready.parent.mkdir(parents=True, exist_ok=True)
            ready.touch()
        event(
            "Dependencies and models verified",
            phase="validating" if not skip_sample else "completed",
            progress=0.82 if not skip_sample else 1.0,
            dependenciesReady=True,
            modelsReady=True,
            samples=samples_available(),
        )
        return
    ready = _runtime() / (mode + ".ready")
    ready.parent.mkdir(parents=True, exist_ok=True)
    ready.touch()
    event("All required components verified", phase="completed", progress=1.0, samples=False)


if __name__ == "__main__":
    main()
