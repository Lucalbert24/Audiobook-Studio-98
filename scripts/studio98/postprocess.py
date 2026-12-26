"""Production audio post-processing for approved narrator presets.

Keeps DSP post-processing decoupled from raw Voxtral synthesis checkpoints.
"""
from __future__ import annotations

import math

import numpy as np

from studio98.store import StudioError


# Frozen approved configurations (v4-A = Gravitas, v4-D = Classic, EN = permissive_master)
POSTPROCESS_CONFIGS = {
    "none": None,
    "permissive_master": {
        "prosody": None,
        "pause_scale": 1.0,
        "highpass_hz": 75.0,
        "eq_bands": (),
        "air_db": 0.0,
        "deess": False,
        "comp_threshold_db": -22.0,
        "comp_ratio": 1.5,
        "target_lufs": -19.0,
        "true_peak_dbfs": -1.5,
    },
    "gravitas": {
        "prosody": {
            "pitch_semitones": -0.8,
            "formant_ratio": 0.96,
            "pitch_range_factor": 0.92,
            "tempo_rate": 0.97,
        },
        "pause_scale": 1.12,
        "pause_min_s": 0.10,
        "pause_max_s": 1.10,
        "highpass_hz": 65.0,
        "eq_bands": ((165.0, 1.6, 0.9), (380.0, -0.8, 1.2), (2800.0, -0.8, 1.0)),
        "air_db": -1.0,
        "deess": True,
        "deess_rel_db": -10.0,
        "deess_max_db": 4.5,
        "comp_threshold_db": -22.0,
        "comp_ratio": 1.7,
        "target_lufs": -19.0,
        "true_peak_dbfs": -1.5,
    },
    "classic": {
        "prosody": {
            "pitch_semitones": 1.6,
            "formant_ratio": 1.04,
            "pitch_range_factor": 1.22,
            "tempo_rate": 1.06,
        },
        "pause_scale": 0.80,
        "pause_min_s": 0.09,
        "pause_max_s": 1.10,
        "highpass_hz": 90.0,
        "eq_bands": ((280.0, -1.5, 1.1), (3200.0, 1.8, 1.1)),
        "air_db": 1.0,
        "deess": True,
        "deess_rel_db": -11.0,
        "deess_max_db": 5.0,
        "comp_threshold_db": -22.0,
        "comp_ratio": 1.7,
        "target_lufs": -19.0,
        "true_peak_dbfs": -1.5,
    },
}


def _lookahead_peak_limit(
    x: np.ndarray, sr: int, ceiling_dbfs: float = -1.5, lookahead_ms: float = 5.0, release_ms: float = 60.0
) -> np.ndarray:
    xf = x.astype(np.float64)
    ceiling = 10.0 ** (ceiling_dbfs / 20.0)
    peak = float(np.max(np.abs(xf))) if len(xf) else 0.0
    if peak <= ceiling:
        return x.copy()
    abs_x = np.abs(xf)
    win = max(1, int(lookahead_ms * 0.001 * sr))
    padded = np.pad(abs_x, (0, win), mode="constant")
    local_peak = np.lib.stride_tricks.sliding_window_view(padded, win + 1).max(axis=1)
    req_gain = np.where(local_peak > ceiling, ceiling / np.maximum(local_peak, 1e-12), 1.0)
    att = math.exp(-1.0 / max(1.0, 0.001 * sr))
    rel = math.exp(-1.0 / max(1.0, release_ms * 0.001 * sr))
    gain = np.empty_like(req_gain)
    cur = 1.0
    for i, g in enumerate(req_gain):
        c = att if g < cur else rel
        cur = c * cur + (1.0 - c) * g
        gain[i] = min(cur, g)
    return (xf * gain).astype(np.float32)


def _loudness_norm(
    x: np.ndarray, sr: int, target_lufs: float, true_peak_dbfs: float = -1.5, apply_limiter: bool = True
) -> np.ndarray:
    import pyloudnorm as pyln

    xf = x.astype(np.float64)
    try:
        cur = float(pyln.Meter(sr).integrated_loudness(xf))
    except Exception:
        return x.copy()
    if cur < -60.0:
        return x.copy()
    norm = (xf * (10.0 ** ((target_lufs - cur) / 20.0))).astype(np.float32)
    return _lookahead_peak_limit(norm, sr, ceiling_dbfs=true_peak_dbfs) if apply_limiter else norm


def _praat_prosody(x: np.ndarray, sr: int, cfg: dict) -> np.ndarray:
    try:
        import parselmouth
    except ImportError as exc:
        raise StudioError(
            "missing_voice_dsp",
            "Selected Italian narrator preset requires optional praat-parselmouth (GPL-3.0). Install via Setup or choose Original.",
        ) from exc
    snd = parselmouth.Sound(x.astype(np.float64), sampling_frequency=float(sr))
    pitch = snd.to_pitch(time_step=0.01, pitch_floor=60.0, pitch_ceiling=400.0)
    f0_vals = pitch.selected_array["frequency"]
    voiced = f0_vals[f0_vals > 0]
    new_pitch_med = 0.0
    if len(voiced) >= 3 and abs(cfg["pitch_semitones"]) >= 1e-4:
        new_pitch_med = float(np.median(voiced)) * (2.0 ** (cfg["pitch_semitones"] / 12.0))
    duration_factor = 1.0 / cfg["tempo_rate"] if abs(cfg["tempo_rate"] - 1.0) >= 1e-4 else 1.0
    out_snd = parselmouth.praat.call(
        snd, "Change gender", 60.0, 400.0,
        cfg["formant_ratio"], new_pitch_med, cfg["pitch_range_factor"], duration_factor,
    )
    return out_snd.values[0].astype(np.float32)


def _pause_control(x: np.ndarray, sr: int, scale: float, keep_min_s: float, keep_max_s: float) -> np.ndarray:
    if abs(scale - 1.0) < 1e-3:
        return x
    frame_len = int(0.020 * sr)
    hop_len = int(0.010 * sr)
    if len(x) < frame_len * 2:
        return x
    frames = np.lib.stride_tricks.sliding_window_view(x, frame_len)[::hop_len]
    rms_db = 20.0 * np.log10(np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12) + 1e-9)
    thresh_db = max(float(np.percentile(rms_db, 85)) - 34.0, -58.0)
    is_quiet = rms_db < thresh_db
    non_quiet = np.where(~is_quiet)[0]
    if len(non_quiet) == 0:
        return x
    spans = []
    run_start = None
    for idx in range(int(non_quiet[0]), int(non_quiet[-1]) + 1):
        if is_quiet[idx] and run_start is None:
            run_start = idx
        elif not is_quiet[idx] and run_start is not None:
            if (idx - run_start) * 0.010 >= 0.14:
                s_idx = run_start * hop_len + int(0.030 * sr)
                e_idx = idx * hop_len - int(0.030 * sr)
                if e_idx > s_idx + int(0.060 * sr):
                    spans.append((s_idx, e_idx))
            run_start = None
    if not spans:
        return x
    fade = int(0.015 * sr)
    pieces = []
    cursor = 0
    for s_idx, e_idx in spans:
        pieces.append(x[cursor:s_idx])
        seg = x[s_idx:e_idx]
        target_len = int(round(min(keep_max_s, max(keep_min_s, (len(seg) / sr) * scale)) * sr))
        if target_len < len(seg):
            half = target_len // 2
            left = seg[:half].copy()
            right = seg[len(seg) - (target_len - half):].copy()
            f = min(fade, half, len(right))
            if f > 0:
                w = 0.5 * (1.0 - np.cos(np.pi * np.arange(f) / f))
                left[-f:] *= (1.0 - w)
                right[:f] *= w
            pieces.append(np.concatenate([left, right]))
        elif target_len > len(seg):
            half = len(seg) // 2
            pieces.append(np.concatenate([seg[:half], np.zeros(target_len - len(seg), dtype=np.float32), seg[half:]]))
        else:
            pieces.append(seg)
        cursor = e_idx
    pieces.append(x[cursor:])
    return np.concatenate(pieces).astype(np.float32)


def _peaking_sos(sr: int, f0: float, gain_db: float, q: float) -> np.ndarray:
    A = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * f0 / sr
    alpha = math.sin(w0) / (2.0 * q)
    cw = math.cos(w0)
    a0 = 1.0 + alpha / A
    return np.array([[(1.0 + alpha * A) / a0, (-2.0 * cw) / a0, (1.0 - alpha * A) / a0, 1.0, (-2.0 * cw) / a0, (1.0 - alpha / A) / a0]])


def _eq(x: np.ndarray, sr: int, highpass_hz: float, bands: tuple, air_db: float) -> np.ndarray:
    from scipy import signal

    y = x.astype(np.float64)
    if highpass_hz > 0:
        y = signal.sosfilt(signal.butter(2, highpass_hz, btype="highpass", fs=sr, output="sos"), y)
    for f0, gain_db, q in bands:
        if abs(gain_db) >= 1e-3:
            y = signal.sosfilt(_peaking_sos(sr, f0, gain_db, q), y)
    if abs(air_db) >= 1e-3:
        A = 10.0 ** (air_db / 40.0)
        w0 = 2.0 * math.pi * 8500.0 / sr
        cw, sw = math.cos(w0), math.sin(w0)
        alpha = sw / 2.0 * math.sqrt((A + 1.0 / A) * (1.0 / 0.7 - 1.0) + 2.0)
        sqA = 2.0 * math.sqrt(A) * alpha
        a0 = (A + 1.0) - (A - 1.0) * cw + sqA
        sos = np.array([[
            A * ((A + 1.0) + (A - 1.0) * cw + sqA) / a0,
            -2.0 * A * ((A - 1.0) + (A + 1.0) * cw) / a0,
            A * ((A + 1.0) + (A - 1.0) * cw - sqA) / a0,
            1.0,
            2.0 * ((A - 1.0) - (A + 1.0) * cw) / a0,
            ((A + 1.0) - (A - 1.0) * cw - sqA) / a0,
        ]])
        y = signal.sosfilt(sos, y)
    return y.astype(np.float32)


def _deess(x: np.ndarray, sr: int, rel_db: float, max_db: float) -> np.ndarray:
    from scipy import signal

    xf = x.astype(np.float64)
    if len(xf) < 64:
        return x
    sib = signal.sosfiltfilt(signal.butter(4, [5500.0, min(9500.0, sr * 0.46)], btype="bandpass", fs=sr, output="sos"), xf)
    rest = xf - sib
    rms_db = 20.0 * math.log10(float(np.sqrt(np.mean(xf ** 2) + 1e-12)) + 1e-9)
    eff_thresh = rms_db + rel_db
    att, rel = math.exp(-1.0 / max(1.0, 0.002 * sr)), math.exp(-1.0 / max(1.0, 0.035 * sr))
    env = np.empty_like(sib)
    cur = 0.0
    for i, v in enumerate(np.abs(sib)):
        cur = (att if v > cur else rel) * cur + (1.0 - (att if v > cur else rel)) * v
        env[i] = cur
    over = np.maximum(0.0, 20.0 * np.log10(env + 1e-9) - eff_thresh)
    red_db = np.minimum(max_db, over * (1.0 - 1.0 / 3.0))
    return (rest + sib * (10.0 ** (-red_db / 20.0))).astype(np.float32)


def _compress(x: np.ndarray, sr: int, threshold_db: float, ratio: float) -> np.ndarray:
    xf = x.astype(np.float64)
    att, rel = math.exp(-1.0 / max(1.0, 0.020 * sr)), math.exp(-1.0 / max(1.0, 0.150 * sr))
    env = np.empty_like(xf)
    cur = 0.0
    for i, val in enumerate(np.abs(xf)):
        c = att if val > cur else rel
        cur = c * cur + (1.0 - c) * val
        env[i] = cur
    over = 20.0 * np.log10(env + 1e-9) - threshold_db
    gain_db = np.zeros_like(over)
    in_knee = (over > -2.0) & (over < 2.0)
    above = over >= 2.0
    gain_db[in_knee] = (1.0 / ratio - 1.0) * ((over[in_knee] + 2.0) ** 2) / 8.0
    gain_db[above] = (1.0 / ratio - 1.0) * over[above]
    return (xf * (10.0 ** (gain_db / 20.0))).astype(np.float32)


def apply_postprocess(x: np.ndarray, sr: int, postprocess_id: str) -> np.ndarray:
    """Apply frozen narrator post-processing without modifying x in place."""
    cfg = POSTPROCESS_CONFIGS.get(postprocess_id)
    if cfg is None:
        return x.copy()
    try:
        import pyloudnorm  # noqa: F401
        import scipy  # noqa: F401
    except ImportError as exc:
        raise StudioError(
            "missing_voice_dsp",
            "Audio mastering requires scipy and pyloudnorm in the active Python environment.",
        ) from exc

    y = _loudness_norm(x, sr, -20.0, apply_limiter=False)
    if cfg["prosody"] is not None:
        y = _praat_prosody(y, sr, cfg["prosody"])
    if abs(cfg["pause_scale"] - 1.0) >= 1e-3:
        y = _pause_control(y, sr, cfg["pause_scale"], cfg["pause_min_s"], cfg["pause_max_s"])
    y = _eq(y, sr, cfg["highpass_hz"], cfg["eq_bands"], cfg["air_db"])
    if cfg["deess"]:
        y = _deess(y, sr, cfg["deess_rel_db"], cfg["deess_max_db"])
    y = _compress(y, sr, cfg["comp_threshold_db"], cfg["comp_ratio"])
    return _loudness_norm(y, sr, cfg["target_lufs"], cfg["true_peak_dbfs"], apply_limiter=True)
