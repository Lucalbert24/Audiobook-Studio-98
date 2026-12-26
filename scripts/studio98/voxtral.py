"""Pinned Voxtral runtime for Studio narration."""
import gc
from importlib.metadata import version
import time

from studio98.text import sha
from studio98.book import RATE
from studio98.engine import InvalidOutput, MlxBackend, Render
from studio98.runtime import snapshot as pinned_snapshot


def snapshot(repo=None):
    return pinned_snapshot(repo or REPO)


REPO = "mlx-community/Voxtral-4B-TTS-2603-mlx-6bit"
REVISION = "11682c79d1bdda7a500fa146276459e3c6e253ad"
REPO_4BIT = "mlx-community/Voxtral-4B-TTS-2603-mlx-4bit"
REVISION_4BIT = "f98fc91b9cb5adc7dab56102c690458276c14c6a"
ENGLISH_VOICES = ("neutral_male", "neutral_female", "casual_male", "casual_female", "cheerful_female")
RUNTIME = {"mlx": "0.32.5", "mlx-audio": "0.6.10", "mistral-common": "1.13.1"}


def identity(config=None):
    cfg = config if isinstance(config, dict) else {}
    repo = cfg.get("repository", REPO)
    revision = cfg.get("revision", REVISION_4BIT if repo == REPO_4BIT else REVISION)
    path = snapshot(repo)
    return {"repo": repo, "revision": revision, "versions": RUNTIME,
            "files": {p.relative_to(path).as_posix(): sha(p) for p in sorted(path.rglob("*"))
                      if p.is_file()}}


class StudioVoxtral(MlxBackend):
    def __init__(self, config, guard):
        import mlx.core as mx
        from mlx_audio.tts.utils import load

        if {package: version(package) for package in RUNTIME} != RUNTIME:
            raise ValueError("Voxtral runtime differs from the tested baseline.")
        self.repo = config.get("repository", REPO)
        self.model_path = snapshot(self.repo)
        voice = config["voice"]
        voices = ("it_male",) if config["language"] == "it" else ENGLISH_VOICES
        if voice not in voices or not (self.model_path / "voice_embedding" / f"{voice}.safetensors").is_file():
            raise ValueError("Voice is unavailable in the pinned Voxtral model.")
        self.config, self.guard, self.mx = dict(config), guard, mx
        self.decode_s = self.clear_s = 0.0
        self.clear_calls = 0
        self.pressure = []
        self.cache_limit_bytes = config["cache_bytes"]
        mx.set_default_device(mx.gpu)
        mx.set_cache_limit(self.cache_limit_bytes)
        mx.reset_peak_memory()
        if hasattr(guard, "enter_phase"):
            guard.enter_phase("loading")
        started = time.monotonic()
        self.model = load(str(self.model_path))
        mx.synchronize()
        self.load_s = time.monotonic() - started
        self.load_peak_mlx_bytes = mx.get_peak_memory()
        self._accel = None
        if self.config.get("mlx_accel") or self.config.get("adaptive_memory"):
            from studio98.voxtral_accel import VoxtralAccelerator
            self._accel = VoxtralAccelerator(self.model)
        if self.config.get("low_memory"):
            self.clear()
            gc.collect()
        if hasattr(guard, "enter_phase"):
            guard.enter_phase("stabilizing")
            guard.enter_phase("inference")

    def set_voice(self, language, voice):
        voices = ("it_male",) if language == "it" else ENGLISH_VOICES
        if voice not in voices or not (self.model_path / "voice_embedding" / f"{voice}.safetensors").is_file():
            raise ValueError("Voice is unavailable in the pinned Voxtral model.")
        self.config["language"] = language
        self.config["voice"] = voice

    def rng_state(self):
        return None  # Each chunk has its own reproducible seed.

    def restore_rng(self, state):
        if state is not None:
            raise ValueError("Unexpected group RNG state for Voxtral.")

    def stats(self):
        base = super().stats()
        accel = getattr(self, "_accel", None)
        if accel is not None and hasattr(accel, "stats"):
            accel_info = {
                k: (round(v, 4) if isinstance(v, float) else list(v) if isinstance(v, list) else v)
                for k, v in accel.stats.items()
            }
        else:
            accel_info = {
                "acceleratorEnabled": False,
                "acceleratorStatus": "disabled",
                "optimizationsApplied": [],
                "eulerCompiled": False,
                "fallbackUsed": False,
            }
        return {**base, "accelerator": accel_info}

    def render(self, rows, batch_size, attempt):
        import numpy as np

        low_mem = bool(self.config.get("low_memory"))
        for row in rows:
            if not low_mem:
                self.guard()
            self.mx.random.seed((self.config["seed"] + row["id"] * 65537 + attempt) % 2**32)
            started = time.monotonic()
            limit = self.config["max_tokens"]
            accel = getattr(self, "_accel", None)
            if accel is not None:
                waveform, token_count = accel.generate_waveform(
                    text=row["text"], voice=self.config["voice"], max_tokens=limit
                )
                if low_mem:
                    self.mx.synchronize()
                if token_count >= limit:
                    raise InvalidOutput(f"Invalid or truncated Voxtral output for chunk {row['id']}.")
                audio = (
                    np.array(waveform, dtype=np.float32, copy=True)
                    if low_mem
                    else np.asarray(waveform, dtype=np.float32)
                )
                del waveform
            else:
                results = list(self.model.generate(text=row["text"], voice=self.config["voice"], max_tokens=limit))
                if low_mem:
                    self.mx.synchronize()
                if len(results) != 1 or results[0].sample_rate != RATE or results[0].token_count >= limit:
                    raise InvalidOutput(f"Invalid or truncated Voxtral output for chunk {row['id']}.")
                result = results[0]
                audio = (
                    np.array(result.audio, dtype=np.float32, copy=True)
                    if low_mem
                    else np.asarray(result.audio, dtype=np.float32)
                )
                token_count = int(result.token_count)
                del results, result
            if audio.ndim != 1 or not audio.size:
                raise InvalidOutput(f"Expected nonempty mono Voxtral output for chunk {row['id']}.")
            self.decode_s += time.monotonic() - started
            if low_mem:
                self.clear()
                gc.collect()
            self.guard(force=low_mem)
            yield Render(row["id"], audio, token_count)
