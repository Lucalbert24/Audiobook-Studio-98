"""ASR-only supervised verification runner for preserved diagnostic or job directories.

Reuses existing WAV checkpoints and valid window receipts; never regenerates TTS audio.
Uses the unified adaptive worker supervisor (`supervise_adaptive_worker`) when
`adaptive_memory` is enabled so Whisper and Qwen3-ASR recycle cleanly at committed
window-receipt boundaries without bypassing job-wide safety accounting.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from studio98.pipeline import windows
from studio98.recognize import count_valid_receipts, resolve_adaptive_memory
from studio98.runtime import python as runtime_python, studio_home
from studio98.store import StudioError
from studio98.supervisor import (
    WORKER_RECYCLE_EXIT_CODE,
    load_supervisor_state,
    supervise_adaptive_worker,
)
from studio98.text import atomic_json, load_json


def _find_job_dir(root_dir: Path) -> tuple[Path, dict]:
    root = Path(root_dir).expanduser().resolve()
    if (root / "manifest.json").is_file():
        return root, load_json(root / "manifest.json")
    for candidate in sorted(root.rglob("manifest.json")):
        if "longform_state" in candidate.parts or (candidate.parent / "verification").is_dir():
            return candidate.parent, load_json(candidate)
    for candidate in sorted(root.rglob("manifest.json")):
        return candidate.parent, load_json(candidate)
    raise FileNotFoundError(f"No manifest.json found under {root}")


def _extract_guard_failure(log_text: str) -> dict | None:
    lines = log_text.splitlines()
    for line in reversed(lines):
        if "GateStop:" in line:
            return {
                "category": "memory_guard",
                "triggerLine": line.strip(),
                "originalMessage": line.split("GateStop:", 1)[1].strip(),
            }
    return None


def _run_scorer_once(py_exe: Path, target_dir: Path, *, peer: bool, home: Path, log_path: Path) -> int:
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "scripts"),
        "STUDIO98_HOME": str(home),
        "PYTHONNOUSERSITE": "1",
    }
    cmd = [str(py_exe), "-sB", "-m", "studio98.cli", "score", str(target_dir)]
    if peer:
        cmd.append("--peer")
    with log_path.open("a", encoding="utf-8") as log_file:
        proc = subprocess.run(cmd, stdout=log_file, stderr=subprocess.STDOUT, text=True, env=env, check=False)
    if proc.returncode == 0:
        return 0

    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    lines = log_text.splitlines()
    err = StudioError("recognizer_failed", f"Recognizer exited {proc.returncode}")
    err.diagnostics = {"log": str(log_path), "exitStatus": proc.returncode}
    if proc.returncode == WORKER_RECYCLE_EXIT_CODE:
        err.diagnostics["category"] = "worker_recycle"
        for line in reversed(lines):
            if line.startswith("STUDIO98_WORKER_RECYCLE: "):
                err.diagnostics["recycleReason"] = line.split(": ", 1)[1]
                break
    else:
        for line in reversed(lines):
            if "GateStop:" in line:
                err.diagnostics.update(
                    category="resource_gate",
                    originalMessage=line.split("GateStop:", 1)[1].strip(),
                )
                break
    raise err


def _run_scorer(
    py_exe: Path,
    job_dir: Path,
    target_dir: Path,
    *,
    peer: bool,
    home: Path,
    log_path: Path,
    use_adaptive: bool,
    expected_total: int,
) -> dict:
    out_name = "matched-peer.json" if peer else "matched-whisper.json"
    out_path = target_dir / out_name
    worker_kind = "peer" if peer else "whisper"
    sup_before = load_supervisor_state(job_dir) if use_adaptive else {}
    t0 = time.monotonic()

    def _on_status(sub_state: str, label: str, info: dict) -> None:
        print(
            f"  [{worker_kind}] {label} "
            f"(receipts={info.get('completedUnits', 0)}/{expected_total}, "
            f"recycle={info.get('recycleCount', 0)}, "
            f"free={info.get('freePct')}%, swap={info.get('swapMib')} MiB)",
            flush=True,
        )

    try:
        if use_adaptive:
            supervise_adaptive_worker(
                worker_kind=worker_kind,
                state_dir=job_dir,
                total_units=expected_total,
                read_completed=lambda: count_valid_receipts(target_dir, peer=peer, expected_total=expected_total),
                run_worker=lambda: _run_scorer_once(py_exe, target_dir, peer=peer, home=home, log_path=log_path),
                check_cancel=lambda: None,
                on_status=_on_status,
            )
        else:
            _run_scorer_once(py_exe, target_dir, peer=peer, home=home, log_path=log_path)
        passed = out_path.is_file()
        error_info = None
    except StudioError as exc:
        passed = False
        error_info = {"errorCode": exc.code, "errorMessage": str(exc), "diagnostics": getattr(exc, "diagnostics", None)}

    elapsed_s = round(time.monotonic() - t0, 2)
    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    sup_after = load_supervisor_state(job_dir) if use_adaptive else {}
    valid_receipts = count_valid_receipts(target_dir, peer=peer, expected_total=expected_total)
    result = {
        "recognizer": "qwen3-asr-0.6b-8bit" if peer else "whisper-large-v3-turbo",
        "passed": bool(passed and valid_receipts == expected_total),
        "validReceipts": valid_receipts,
        "expectedReceipts": expected_total,
        "elapsedS": elapsed_s,
        "logPath": str(log_path),
        "workerRuns": (sup_after.get("workerRuns", 0) - sup_before.get("workerRuns", 0)) if use_adaptive else 1,
        "recycles": (sup_after.get("recycleCount", 0) - sup_before.get("recycleCount", 0)) if use_adaptive else 0,
    }
    if out_path.is_file():
        scored = load_json(out_path)
        result["totals"] = scored.get("totals")
        result["segments"] = len(scored.get("segments") or [])
    if not result["passed"]:
        if error_info:
            result.update(error_info)
        guard_info = _extract_guard_failure(log_text)
        if guard_info:
            result.update(guard_info)
        result["logTail"] = log_text.strip()[-4000:]
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run supervised ASR-only verification on preserved Studio98 WAVs")
    parser.add_argument("--dir", required=True, type=Path, help="Preserved diagnostic or job directory")
    parser.add_argument("--home", type=Path, default=studio_home())
    parser.add_argument("--out", type=Path, default=None, help="Output JSON report path")
    args = parser.parse_args(argv)

    job_dir, manifest = _find_job_dir(args.dir)
    ver_dir = job_dir / "verification"
    if not (ver_dir / "windows.json").is_file():
        windows(job_dir, manifest, ver_dir, originals=True)
    win_manifest = load_json(ver_dir / "windows.json")
    use_adaptive = resolve_adaptive_memory(ver_dir, win_manifest)
    expected_total = len(win_manifest.get("windows") or [])
    out_path = args.out or (job_dir / "asr-only-verification-report.json")

    whisper_py = args.home / "runtime/whisper/bin/python"
    peer_py = args.home / "runtime/peer/bin/python"
    if not whisper_py.is_file():
        whisper_py = runtime_python("whisper")
    if not peer_py.is_file():
        peer_py = runtime_python("peer")

    report = {
        "schema": "studio98-asr-only-verify-v2",
        "timestamp": time.time(),
        "jobDir": str(job_dir),
        "verificationDir": str(ver_dir),
        "adaptiveMemoryResolved": use_adaptive,
        "executionProfile": win_manifest.get("executionProfile") or (
            "low-memory-4bit" if use_adaptive else "standard"
        ),
        "windowsCount": expected_total,
        "whisper": None,
        "peer": None,
        "passed": False,
    }
    atomic_json(out_path, report)

    print(
        f"Supervised ASR-only verification: {ver_dir} "
        f"({expected_total} windows, adaptive={use_adaptive})",
        flush=True,
    )
    report["whisper"] = _run_scorer(
        whisper_py, job_dir, ver_dir, peer=False, home=args.home,
        log_path=ver_dir / "asr-only-whisper.log",
        use_adaptive=use_adaptive, expected_total=expected_total,
    )
    atomic_json(out_path, report)

    if report["whisper"]["passed"]:
        report["peer"] = _run_scorer(
            peer_py, job_dir, ver_dir, peer=True, home=args.home,
            log_path=ver_dir / "asr-only-peer.log",
            use_adaptive=use_adaptive, expected_total=expected_total,
        )
    else:
        report["peer"] = {"passed": False, "skipped": True, "reason": "whisper_failed"}

    report["passed"] = bool(report["whisper"]["passed"] and report["peer"]["passed"])
    if use_adaptive:
        sup = load_supervisor_state(job_dir)
        report["supervisorSummary"] = {
            "workerRuns": sup.get("workerRuns"),
            "recycleCount": sup.get("recycleCount"),
            "proactiveRecycles": sup.get("proactiveRecycles"),
            "reactiveRecycles": sup.get("reactiveRecycles"),
            "jobInitialSwapMib": sup.get("jobInitialSwapMib"),
        }
    atomic_json(out_path, report)
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 20


if __name__ == "__main__":
    raise SystemExit(main())
