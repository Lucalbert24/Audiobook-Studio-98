"""Shared waveform output and MLX resource statistics."""
from dataclasses import dataclass
import resource
import time


def gpu_report():
    import mlx.core as mx

    assert mx.default_device() == mx.gpu, mx.default_device()
    return {
        "device": str(mx.default_device()),
        "device_info": mx.device_info(),
        "mlx_peak_bytes": mx.get_peak_memory(),
        "process_peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }


class InvalidOutput(ValueError):
    pass


@dataclass
class Render:
    id: int
    audio: object
    frames: int | None


class MlxBackend:
    def clear(self):
        tick = time.monotonic()
        self.mx.clear_cache()
        self.clear_s += time.monotonic() - tick
        self.clear_calls += 1

    def stats(self):
        return {**gpu_report(), "load_s": self.load_s, "load_peak_mlx_bytes": self.load_peak_mlx_bytes,
                "decode_s": self.decode_s,
                "explicit_clear_calls": self.clear_calls, "explicit_clear_s": self.clear_s,
                "active_bytes": self.mx.get_active_memory(), "cache_bytes": self.mx.get_cache_memory(),
                "cache_limit_bytes": self.cache_limit_bytes, "host_samples": self.pressure}

