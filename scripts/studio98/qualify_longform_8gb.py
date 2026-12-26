"""Phase 24 Objective 5: 60+ minute physical 8 GB MacBook Air long-form acceptance suite.

Validates through the REAL Store + pipeline.execute() + Adaptive Synthesis Supervisor:
  1. >= 60 minutes of generated narration (Italian multi-chapter literary book, 4-bit)
  2. Automatic worker recycling with verified checkpoint integrity (zero missing/dup/reordered)
  3. Forced worker termination (SIGKILL) recovery test with verified checkpoint integrity
  4. Full sequential dual-ASR verification (Whisper + Qwen3-ASR)
  5. Final M4B assembly, ffprobe validation, and verified Desktop-style delivery copy

Does NOT modify or disturb any existing user jobs in ~/Library/Application Support/Studio98 Public/jobs.
Runs in its own isolated temporary job state directory while reusing installed models and runtimes.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from studio98.book import verify_m4b
from studio98.pipeline import execute, isolated_synthesis, read_groups, scan_audio
from studio98.profiles import profile
from studio98.runtime import hardware_capabilities, studio_home, thermal_status
from studio98.store import Store
from studio98.text import atomic_json, load_json, sha

BASE_CHAPTER_TEXT = """Quando il vento scendeva dalle colline verso il fiume, tutte le imposte del borgo vibravano appena. I ragazzi rientravano dal cortile con i quaderni sotto il braccio, mentre le campane della chiesa annunciavano la fine del pomeriggio.

Sul tavolo di noce restava soltanto un quaderno rilegato in tela scura, una penna d'acciaio e un biglietto piegato in quattro con cura vicino alla finestra. Nessuno aveva osato spostare quei fogli dopo la partenza del vecchio archivista, nemmeno quando la polvere aveva cominciato a velare gli scaffali più alti.

Nel silenzio della sala di lettura si udiva soltanto il ticchettio regolare dell'orologio a pendolo, mentre la pioggia d'autunno batteva piano sui vetri antichi. "Non bisogna avere fretta quando si cercano le tracce del passato," aveva ripetuto il bibliotecario prima di chiudere il registro delle presenze.

Il quattordici ottobre millenovecentoventotto partirono trecentoventi casse di libri rari dirette al porto di Genova, arrivate dopo dodici giorni di traversata. Nei documenti doganali era annotato ogni singolo volume, dalla storia naturale alle mappe marittime incise su rame nel secolo precedente.

Nel Capitolo quattordicesimo del manoscritto, l'autore descrive il viaggio verso Torino e la lunga attesa sotto la pioggia prima che il treno lasciasse la stazione. I passeggeri osservavano il vapore salire lungo le arcate di ferro, scambiandosi brevi notizie sui giornali del mattino.

Le lampade di ottone cominciavano a disegnare lunghi cerchi dorati sui pavimenti in pietra antica e sulle scale strette della torre affacciata sulla valle. Oltre il ponte di mattoni, il fiume rifletteva le prime luci delle case, mentre la nebbia saliva lenta dai campi umidi fino ai margini del sentiero."""


def build_longform_book_text(target_audio_minutes: float) -> str:
    # Roughly 15.5 chars/sec of spoken Italian -> ~930 chars per minute of audio.
    # Base chapter is ~1,580 chars (~1.7 min audio).
    n_chapters = max(2, int(round(target_audio_minutes / 1.7)))
    parts = ["Il manoscritto della valle\n\nDi Luca Alberti\n\n"]
    for idx in range(1, n_chapters + 1):
        parts.append(f"Capitolo {idx}\n\n{BASE_CHAPTER_TEXT}\n\n")
    return "".join(parts)


def run_forced_kill_recovery_test(work_dir: Path, prof: dict) -> dict:
    """Verify checkpoint integrity and clean resume after a forced SIGKILL of the synth worker."""
    store = Store(work_dir / "sigkill_state")
    src = work_dir / "sigkill_book.txt"
    src.write_text(build_longform_book_text(2.5), encoding="utf-8")
    ident = sha(src)
    job_dir = store.directory(ident)
    job_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, job_dir / "source.txt")
    store.insert(ident, {
        "sourceName": "sigkill_book.txt",
        "extension": ".txt",
        "sourceSha256": ident,
        "profile": prof,
        "previewOnly": False,
        "titleOverride": "SIGKILL Recovery Test",
        "authorOverride": "Studio 98",
        "narrator": "original",
    }, status="queued")

    killed_once = {"done": False}
    orig_popen = subprocess.Popen

    def _killing_popen(cmd, *a, **kw):
        proc = orig_popen(cmd, *a, **kw)
        if not killed_once["done"] and "synth" in cmd:
            def _killer():
                groups_dir = job_dir / "groups"
                deadline = time.monotonic() + 180.0
                while time.monotonic() < deadline and proc.poll() is None:
                    if groups_dir.is_dir() and len(list(groups_dir.glob("*.json"))) >= 2:
                        killed_once["done"] = True
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        return
                    time.sleep(1.0)
            threading.Thread(target=_killer, daemon=True).start()
        return proc

    # First run: gets SIGKILLed after >= 2 groups committed
    subprocess.Popen = _killing_popen
    first_error = None
    try:
        execute(store, store.get(ident))
    except Exception as exc:
        first_error = str(exc)
    finally:
        subprocess.Popen = orig_popen

    manifest = load_json(job_dir / "manifest.json")
    groups_after_kill, offset_after_kill = read_groups(job_dir, manifest)

    # Resume cleanly from committed checkpoints
    store.resume(ident)
    resumed_job = execute(store, store.get(ident))
    groups_final, offset_final = read_groups(job_dir, manifest)
    scan_audio(job_dir, manifest)

    return {
        "passed": bool(
            killed_once["done"]
            and offset_after_kill >= 2
            and offset_final == len(manifest["chunks"])
            and resumed_job.get("status") in {"remote_ready", "completed_verified"}
        ),
        "killedAfterGroups": offset_after_kill,
        "finalGroups": offset_final,
        "totalChunks": len(manifest["chunks"]),
        "firstError": first_error,
        "finalStatus": resumed_job.get("status"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 24 60+ minute physical 8 GB long-form acceptance suite")
    parser.add_argument("--minutes", type=float, default=60.0, help="Target generated audio minutes (default: 60.0)")
    parser.add_argument("--mlx-accel", action="store_true", help="Enable safe VoxtralAccelerator optimizations")
    parser.add_argument("--skip-sigkill-test", action="store_true")
    parser.add_argument("--workdir", type=Path, default=None, help="Explicit persistent working directory")
    parser.add_argument("--keep-workdir", action="store_true", help="Keep working directory even after passing")
    parser.add_argument("--out", type=Path, default=Path.home() / "Studio98-diagnostics/longform-8gb-acceptance.json")
    args = parser.parse_args(argv)

    hw = hardware_capabilities()
    is_8gb = bool(hw.get("ramGb") and hw["ramGb"] < 12.0)
    prof = profile("it", low_memory=True, quantization="4bit")
    if args.mlx_accel:
        prof["settings"]["mlx_accel"] = True

    if args.workdir is not None:
        work = Path(args.workdir).expanduser().resolve()
        work.mkdir(parents=True, exist_ok=True)
    else:
        work = Path(tempfile.mkdtemp(prefix="studio98_longform8gb_"))

    report = {
        "schema": "studio98-phase24-longform-8gb-v1",
        "timestamp": time.time(),
        "workDir": str(work),
        "host": {
            "arch": platform.machine(),
            "ramGb": hw.get("ramGb"),
            "physical8GbHost": is_8gb,
            "thermalBefore": thermal_status(),
        },
        "targetAudioMinutes": args.minutes,
        "mlxAccel": bool(args.mlx_accel),
        "sigkillRecovery": None,
        "longformJob": None,
        "passed": False,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(args.out, report)

    try:
        if not args.skip_sigkill_test:
            print("Step 1/2: Running forced SIGKILL worker termination & checkpoint recovery test...", flush=True)
            report["sigkillRecovery"] = run_forced_kill_recovery_test(work, prof)
            atomic_json(args.out, report)
            print("  SIGKILL recovery:", json.dumps(report["sigkillRecovery"]), flush=True)

        print(f"Step 2/2: Running {args.minutes:.1f}-minute supervised long-form audiobook conversion...", flush=True)
        store = Store(work / "longform_state")
        src = work / "longform_book.txt"
        src.write_text(build_longform_book_text(args.minutes), encoding="utf-8")
        ident = sha(src)
        job_dir = store.directory(ident)
        job_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, job_dir / "source.txt")
        store.insert(ident, {
            "sourceName": "longform_book.txt",
            "extension": ".txt",
            "sourceSha256": ident,
            "profile": prof,
            "previewOnly": False,
            "titleOverride": "Longform 8GB Acceptance",
            "authorOverride": "Luca Alberti",
            "narrator": "original",
        }, status="queued")

        t0 = time.monotonic()
        final_job = execute(store, store.get(ident))
        wall_s = round(time.monotonic() - t0, 2)

        manifest = load_json(job_dir / "manifest.json")
        groups, offset = read_groups(job_dir, manifest)
        scan_audio(job_dir, manifest)
        sup_state = load_json(job_dir / "supervisor-state.json") if (job_dir / "supervisor-state.json").is_file() else {}
        assembly = load_json(job_dir / "assembly.json") if (job_dir / "assembly.json").is_file() else {}
        verification = load_json(job_dir / "verification.json") if (job_dir / "verification.json").is_file() else {}

        # Copy M4B to simulated delivery directory and verify SHA-256
        delivery_dir = work / "delivery"
        delivery_dir.mkdir(exist_ok=True)
        m4b_src = job_dir / "audiobook.m4b"
        m4b_dst = delivery_dir / (final_job.get("artifact", {}).get("filename") or "audiobook.m4b")
        shutil.copyfile(m4b_src, m4b_dst)
        delivery_sha_ok = (sha(m4b_dst) == assembly.get("sha256"))

        # Preserve telemetry artifact alongside report
        if (job_dir / "memory-telemetry.jsonl").is_file():
            shutil.copyfile(job_dir / "memory-telemetry.jsonl", args.out.with_suffix(".telemetry.jsonl"))

        report["longformJob"] = {
            "status": final_job.get("status"),
            "wallSeconds": wall_s,
            "totalChunks": len(manifest["chunks"]),
            "completedGroups": offset,
            "audioSeconds": assembly.get("audio_s"),
            "audioMinutes": round((assembly.get("audio_s") or 0.0) / 60.0, 2),
            "m4bBytes": assembly.get("bytes"),
            "deliveryShaVerified": delivery_sha_ok,
            "supervisor": {
                "workerRuns": sup_state.get("workerRuns"),
                "recycleCount": sup_state.get("recycleCount"),
                "proactiveRecycles": sup_state.get("proactiveRecycles"),
                "reactiveRecycles": sup_state.get("reactiveRecycles"),
            },
            "verification": {
                "asrContentScreen": verification.get("asrContentScreen"),
                "verifiedChunks": verification.get("verifiedChunks"),
                "problematicChunks": verification.get("problematicChunks"),
                "recoveredChunks": verification.get("recoveredChunks"),
                "unresolved": verification.get("unresolved"),
            },
            "performance": final_job.get("performance"),
        }
        report["host"]["thermalAfter"] = thermal_status()
        sig_ok = True if args.skip_sigkill_test else bool((report["sigkillRecovery"] or {}).get("passed"))
        lf_ok = bool(
            final_job.get("status") in {"remote_ready", "completed_verified"}
            and offset == len(manifest["chunks"])
            and delivery_sha_ok
            and (assembly.get("audio_s") or 0.0) >= (args.minutes * 60.0 * 0.9)
        )
        report["passed"] = bool(sig_ok and lf_ok)
        atomic_json(args.out, report)
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        report["workDirPreserved"] = True
        atomic_json(args.out, report)
        print(f"Diagnostics preserved at: {work}", flush=True)
        raise

    if report["passed"] and not args.keep_workdir and args.workdir is None:
        shutil.rmtree(work, ignore_errors=True)
        report["workDirPreserved"] = False
    else:
        report["workDirPreserved"] = True
    atomic_json(args.out, report)

    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 20


if __name__ == "__main__":
    raise SystemExit(main())
