"""Private per-user runtime paths and sequential Metal resource gate."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import platform
import re
import resource
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]
HOME = Path(os.environ.get("STUDIO98_HOME", Path.home() / "Library/Application Support/Studio98 Public"))
RUNTIME = HOME / "runtime"
STATE = HOME / "jobs"
MODELS = ROOT / "installer/models.json"
MODELS_LOWMEM = ROOT / "installer/models-lowmem.json"


def studio_home() -> Path:
    env = os.environ.get("STUDIO98_HOME", "").strip()
    return Path(env) if env else HOME


def python(profile):
    return RUNTIME / profile / "bin/python"


def _manifest_entries():
    entries = []
    for manifest_path in (MODELS, MODELS_LOWMEM):
        if manifest_path.is_file():
            try:
                loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    entries.extend(loaded)
            except (OSError, ValueError):
                pass
    return entries


def snapshot(repo):
    home = studio_home()
    for model in _manifest_entries():
        if model["repo"] == repo:
            path = home / "models" / repo.replace("/", "--") / model["revision"]
            if not all((path / item["path"]).is_file() and
                       (path / item["path"]).stat().st_size == item["bytes"] for item in model["files"]):
                raise ValueError(f"Run First-Run Setup to install the pinned {model['name']} snapshot.")
            return path
    raise ValueError("Unknown model repository")


class GateStop(RuntimeError):
    def __init__(self, message="", *, telemetry=None):
        super().__init__(message)
        self.telemetry = dict(telemetry) if isinstance(telemetry, dict) else None


def output(*command):
    try:
        return subprocess.check_output(command, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as error:
        raise GateStop(f"Cannot read host resource status ({Path(command[0]).name}).") from error


def thermal_status():
    return output("/usr/bin/pmset", "-g", "therm").strip()


def vm_pressure_level():
    """Return macOS kernel VM pressure level (1=NORMAL, 2=WARN, 4=CRITICAL)."""
    try:
        raw = output("/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level").strip()
        return int(raw)
    except (GateStop, ValueError):
        return 1


def sample_host():
    swap = re.search(r"used\s*=\s*([0-9.]+)([KMG])", output("/usr/sbin/sysctl", "-n", "vm.swapusage"))
    memory = re.search(r"System-wide memory free percentage: (\d+)%", output("/usr/bin/memory_pressure", "-Q"))
    output("/bin/ps", "-A", "-o", "pid=")
    if not swap or not memory:
        raise GateStop("Available memory or swap telemetry is missing.")
    return {
        "free_pct": int(memory[1]),
        "vm_pressure_level": vm_pressure_level(),
        "swap_mib": float(swap[1]) * {"K": 1 / 1024, "M": 1, "G": 1024}[swap[2]],
        "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "time": time.time(),
    }


def gpu_utilization():
    values = re.findall(r'"Device Utilization %"=(\d+)', output("/usr/sbin/ioreg", "-r", "-d", "1", "-c", "AGXAccelerator"))
    if not values:
        raise GateStop("Apple GPU utilization is unavailable.")
    return max(map(int, values))


def hardware_capabilities(home: Path | None = None):
    """Inspect Apple Silicon hardware, RAM, disk space, memory pressure, and local runtime readiness."""
    use_explicit_home = home is not None
    base_home = Path(home) if use_explicit_home else HOME
    rt_dir = (base_home / "runtime") if use_explicit_home else RUNTIME

    arch = platform.machine()
    apple_silicon = arch == "arm64"
    ram_bytes = 0
    try:
        ram_bytes = int(output("/usr/sbin/sysctl", "-n", "hw.memsize").strip())
    except (GateStop, ValueError):
        pass
    ram_gb = round(ram_bytes / (1024 ** 3), 1) if ram_bytes else 0.0
    disk_target = base_home if base_home.exists() else Path.home()
    disk_free_gb = round(shutil.disk_usage(disk_target).free / (1024 ** 3), 1)
    pressure = {}
    try:
        pressure = sample_host()
    except GateStop:
        pressure = {"free_pct": None, "swap_mib": None}

    native_ok = (rt_dir / "native/bin/ffmpeg").is_file() and (rt_dir / "native/bin/ffprobe").is_file()
    if use_explicit_home:
        pythons_ok = all((rt_dir / name / "bin/python").is_file() for name in ("tts", "whisper", "peer"))
    else:
        pythons_ok = all(python(name).is_file() for name in ("tts", "whisper", "peer"))
    dependencies_ready = native_ok and pythons_ok
    models_ok = True
    missing_models = []
    if MODELS.is_file():
        for model in json.loads(MODELS.read_text(encoding="utf-8")):
            path = base_home / "models" / model["repo"].replace("/", "--") / model["revision"]
            if not all((path / item["path"]).is_file() and (path / item["path"]).stat().st_size == item["bytes"]
                       for item in model["files"]):
                models_ok = False
                missing_models.append(model["name"])

    lowmem_4bit_ok = False
    if MODELS_LOWMEM.is_file():
        try:
            lowmem_items = json.loads(MODELS_LOWMEM.read_text(encoding="utf-8"))
            lowmem_4bit_ok = bool(lowmem_items) and all(
                all(
                    (base_home / "models" / m["repo"].replace("/", "--") / m["revision"] / item["path"]).is_file()
                    and (base_home / "models" / m["repo"].replace("/", "--") / m["revision"] / item["path"]).stat().st_size == item["bytes"]
                    for item in m["files"]
                )
                for m in lowmem_items
            )
        except (OSError, ValueError, KeyError):
            lowmem_4bit_ok = False

    local_runtime_ready = native_ok and pythons_ok and models_ok and (rt_dir / "local.ready").is_file()
    from studio98.qualify import load_qualification
    qual = load_qualification(base_home / "qualification.json") if use_explicit_home else load_qualification()
    qualification_required = False
    qualified = None
    low_memory_profile = False
    quantization_tier = "6bit"

    if not apple_silicon:
        viable, reason = False, f"Local Voxtral TTS requires Apple Silicon (detected {arch}). Use a configured Remote Mac."
    elif not local_runtime_ready:
        viable = False
        reason = "Local Voxtral runtime or pinned models are not installed. Use Guided Setup to install locally."
    elif disk_free_gb < 8.0:
        viable = False
        reason = f"Low free disk space ({disk_free_gb:.1f} GB available; at least 8 GB recommended)."
    elif ram_gb and ram_gb < 12.0:
        if qual and qual.get("ramGb") == ram_gb:
            qualified = bool(qual.get("passed"))
            low_memory_profile = bool(qual.get("lowMemoryProfile"))
            quantization_tier = str(qual.get("quantizationTier") or "6bit")
            viable = qualified
            reason = qual.get("reason") or ("Qualified for low-memory local synthesis." if viable else "Hardware qualification failed.")
        else:
            viable = False
            qualification_required = True
            reason = (f"This Mac has {ram_gb:.0f} GB unified memory. Run Hardware Qualification to verify safe sequential "
                      "Voxtral + ASR execution, or select a configured Remote Mac.")
    else:
        viable, reason = True, "Ready for local Voxtral synthesis and verification."

    memory_tier = (
        "unsupported"
        if (not apple_silicon or (ram_gb and ram_gb < 7.5))
        else ("experimental_low_memory" if (ram_gb and ram_gb < 15.0) else "recommended")
    )

    return {
        "appleSilicon": apple_silicon,
        "arch": arch,
        "ramGb": ram_gb,
        "recommendedRamGb": 16,
        "minimumRamGb": 8,
        "memoryTier": memory_tier,
        "diskFreeGb": disk_free_gb,
        "memoryFreePct": pressure.get("free_pct"),
        "swapMib": pressure.get("swap_mib"),
        "dependenciesReady": dependencies_ready,
        "localRuntimeReady": local_runtime_ready,
        "modelsReady": models_ok,
        "lowMemory4BitReady": lowmem_4bit_ok,
        "missingModels": missing_models,
        "qualificationRequired": qualification_required,
        "qualified": qualified,
        "lowMemoryProfile": low_memory_profile,
        "quantizationTier": quantization_tier,
        "viable": viable,
        "reason": reason,
    }


@contextmanager
def mlx_lease(deadline=None, *, adaptive=False):
    lock_path = Path(os.environ.get("STUDIO98_GPU_LOCK", HOME / "metal.lock"))
    lock_path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise GateStop(
                "Studio is already using Metal.",
                telemetry={"triggerCondition": "metal_lock_busy", "timestamp": time.time()},
            ) from error
        min_pre_free = 25 if adaptive else 35
        last_initial = None
        last_readings = []
        for _ in range(10):
            readings = []
            for _ in range(3):
                readings.append(gpu_utilization())
                time.sleep(.8)
            initial = sample_host()
            last_initial = initial
            last_readings = readings
            vm_lvl = int(initial.get("vm_pressure_level", 1))
            if (
                initial["free_pct"] >= min_pre_free
                and vm_lvl < 4
                and readings[-1] <= 20
                and sum(value <= 20 for value in readings) >= 2
            ):
                break
            time.sleep(2)
        else:
            raise GateStop(
                "Wait for memory or the Apple GPU to become available, then resume.",
                telemetry={
                    "triggerCondition": "pre_lease_resource_unavailable",
                    "freePct": last_initial["free_pct"] if last_initial else None,
                    "vmPressureLevel": last_initial.get("vm_pressure_level") if last_initial else None,
                    "minFreePctRequired": min_pre_free,
                    "swapMib": round(last_initial["swap_mib"], 2) if last_initial else None,
                    "gpuUtilizationPct": last_readings,
                    "maxGpuPctAllowed": 20,
                    "adaptive": bool(adaptive),
                    "timestamp": time.time(),
                },
            )
        samples = [initial]
        lease_started = time.monotonic()
        last = lease_started
        state = {
            "phase": "inference" if not adaptive else "loading",
            "post_load_swap_mib": None,
            "post_load_free_pct": None,
            "load_swap_growth_mib": 0.0,
            "consecutive_critical": 0,
            "consecutive_low_free": 0,
            "max_vm_pressure_level": int(initial.get("vm_pressure_level", 1)),
        }

        def _base_telemetry(sample, trigger):
            total_swap_growth = sample["swap_mib"] - initial["swap_mib"]
            post_swap = state["post_load_swap_mib"]
            inf_swap_growth = (sample["swap_mib"] - post_swap) if post_swap is not None else 0.0
            return {
                "triggerCondition": trigger,
                "adaptive": bool(adaptive),
                "phase": state["phase"],
                "baselineFreePct": initial["free_pct"],
                "currentFreePct": sample["free_pct"],
                "vmPressureLevel": int(sample.get("vm_pressure_level", 1)),
                "maxVmPressureLevel": state["max_vm_pressure_level"],
                "minFreePctLimit": 18 if adaptive else 30,
                "baselineSwapMib": round(initial["swap_mib"], 2),
                "postLoadSwapMib": round(post_swap, 2) if post_swap is not None else None,
                "currentSwapMib": round(sample["swap_mib"], 2),
                "swapGrowthMib": round(total_swap_growth, 2),
                "loadSwapGrowthMib": round(state["load_swap_growth_mib"], 2),
                "inferenceSwapGrowthMib": round(inf_swap_growth, 2),
                "maxSwapGrowthMib": 384 if adaptive else 512,
                "emergencySwapCeilingMib": 2560 if adaptive else 512,
                "elapsedLeaseS": round(time.monotonic() - lease_started, 3),
                "timestamp": time.time(),
            }

        def guard(force=False):
            nonlocal last
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                raise GateStop(
                    "Validation deadline reached.",
                    telemetry={
                        "triggerCondition": "deadline_exceeded",
                        "adaptive": bool(adaptive),
                        "phase": state["phase"],
                        "elapsedLeaseS": round(now - lease_started, 3),
                        "baselineFreePct": initial["free_pct"],
                        "baselineSwapMib": round(initial["swap_mib"], 2),
                        "timestamp": time.time(),
                    },
                )
            if not (force or now - last >= 5):
                return
            last = now
            sample = sample_host()
            sample["phase"] = state["phase"]
            samples.append(sample)
            vm_lvl = int(sample.get("vm_pressure_level", 1))
            if vm_lvl > state["max_vm_pressure_level"]:
                state["max_vm_pressure_level"] = vm_lvl

            if not adaptive:
                swap_growth = sample["swap_mib"] - initial["swap_mib"]
                free_hit = sample["free_pct"] < 30
                swap_hit = swap_growth > 512
                if free_hit or swap_hit:
                    if free_hit and swap_hit:
                        trigger = "free_memory_and_swap_limit_exceeded"
                    elif free_hit:
                        trigger = "free_memory_below_30pct"
                    else:
                        trigger = "swap_growth_exceeded_512mib"
                    raise GateStop(
                        "Memory pressure or swap growth reached the Studio limit.",
                        telemetry=_base_telemetry(sample, trigger),
                    )
                return

            # Adaptive phase-aware guard for 8 GB low-memory 4-bit execution.
            total_swap_growth = sample["swap_mib"] - initial["swap_mib"]
            if vm_lvl >= 4 or sample["free_pct"] < 10:
                state["consecutive_critical"] += 1
            else:
                state["consecutive_critical"] = 0

            # Emergency stops active in EVERY phase (never disabled).
            if state["consecutive_critical"] >= 2 or sample["free_pct"] < 10:
                raise GateStop(
                    "Critical macOS memory pressure reached the Studio emergency limit.",
                    telemetry=_base_telemetry(sample, "critical_vm_pressure"),
                )
            if total_swap_growth > 2560:
                raise GateStop(
                    "Total swap growth exceeded the Studio emergency ceiling (2560 MiB).",
                    telemetry=_base_telemetry(sample, "emergency_swap_ceiling_exceeded"),
                )

            phase = state["phase"]
            if phase == "loading":
                state["load_swap_growth_mib"] = max(0.0, total_swap_growth)
                if sample["free_pct"] < 12:
                    raise GateStop(
                        "Memory pressure during model loading exceeded safe bounds.",
                        telemetry=_base_telemetry(sample, "loading_memory_exhausted"),
                    )
            elif phase == "stabilizing":
                state["post_load_swap_mib"] = sample["swap_mib"]
                state["post_load_free_pct"] = sample["free_pct"]
                state["load_swap_growth_mib"] = max(0.0, total_swap_growth)
                if sample["free_pct"] < 15:
                    raise GateStop(
                        "Memory did not stabilize after model loading.",
                        telemetry=_base_telemetry(sample, "post_load_instability"),
                    )
            else:
                if state["post_load_swap_mib"] is None:
                    state["post_load_swap_mib"] = sample["swap_mib"]
                    state["post_load_free_pct"] = sample["free_pct"]
                    state["load_swap_growth_mib"] = max(0.0, total_swap_growth)
                inf_swap_growth = sample["swap_mib"] - state["post_load_swap_mib"]
                if inf_swap_growth > 384:
                    raise GateStop(
                        "Sustained swap growth during inference exceeded the Studio limit (384 MiB post-load).",
                        telemetry=_base_telemetry(sample, "sustained_inference_swap_growth"),
                    )
                if sample["free_pct"] < 18:
                    state["consecutive_low_free"] += 1
                else:
                    state["consecutive_low_free"] = 0
                if state["consecutive_low_free"] >= 3:
                    raise GateStop(
                        "Persistent memory pressure during inference reached the Studio limit.",
                        telemetry=_base_telemetry(sample, "persistent_memory_pressure"),
                    )

        def enter_phase(phase_name: str):
            state["phase"] = phase_name
            if adaptive and phase_name == "stabilizing":
                guard(force=True)

        def summary():
            last_s = samples[-1]
            post_swap = state["post_load_swap_mib"]
            inf_growth = (last_s["swap_mib"] - post_swap) if post_swap is not None else 0.0
            return {
                "adaptive": bool(adaptive),
                "phase": state["phase"],
                "baselineFreePct": initial["free_pct"],
                "postLoadFreePct": state["post_load_free_pct"],
                "finalFreePct": last_s["free_pct"],
                "minFreePct": min(s["free_pct"] for s in samples),
                "maxVmPressureLevel": state["max_vm_pressure_level"],
                "baselineSwapMib": round(initial["swap_mib"], 2),
                "postLoadSwapMib": round(post_swap, 2) if post_swap is not None else None,
                "finalSwapMib": round(last_s["swap_mib"], 2),
                "loadSwapGrowthMib": round(state["load_swap_growth_mib"], 2),
                "inferenceSwapGrowthMib": round(max(0.0, inf_growth), 2),
                "totalSwapGrowthMib": round(max(s["swap_mib"] - initial["swap_mib"] for s in samples), 2),
                "sampleCount": len(samples),
            }

        guard.enter_phase = enter_phase
        guard.summary = summary
        yield guard, samples
