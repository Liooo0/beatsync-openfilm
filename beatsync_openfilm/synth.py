"""Deterministic test-media synthesis (no external samples, no network)."""
from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Optional

import numpy as np
import soundfile as sf

from .errors import BeatsyncError, SynthesisError


def synthesize_click_track(
    path: Path,
    bpm: float = 120.0,
    duration_sec: float = 24.0,
    sr: int = 22050,
    seed: int = 7,
) -> Path:
    """Write a 3-block (low/mid/high) click+bass track at ``bpm``.

    The first third is quiet, the middle is medium, the last third is loud and
    adds an eighth-note chord.  This gives both a stable beat grid and a clear
    energy arc for segmentation/planner tests.
    """
    if bpm <= 0 or not math.isfinite(bpm):
        raise SynthesisError("bpm 必须为正数")
    if duration_sec <= 0 or sr <= 0:
        raise SynthesisError("duration_sec/sr 必须为正数")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    n = int(round(float(sr) * float(duration_sec)))
    t = np.arange(n, dtype=np.float64) / float(sr)
    y = np.zeros(n, dtype=np.float64)
    rng = np.random.default_rng(int(seed))
    beat_int = 60.0 / float(bpm)
    third = float(duration_sec) / 3.0

    def block_gain(at: float) -> float:
        if at < third:
            return 0.22
        if at < 2.0 * third:
            return 0.50
        return 0.90

    # Smooth block gain (avoid a click at each energy step).
    control_t = [0.0, max(0.0, third - 0.08), min(float(duration_sec), third + 0.08),
                 max(0.0, 2 * third - 0.08), min(float(duration_sec), 2 * third + 0.08),
                 float(duration_sec)]
    control_g = [0.22, 0.22, 0.50, 0.50, 0.90, 0.90]
    gain = np.interp(t, control_t, control_g)

    beat_times = np.arange(0.0, float(duration_sec), beat_int, dtype=np.float64)
    for bt in beat_times:
        i = int(round(float(bt) * sr))
        if i >= n:
            continue
        # Kick: 55 Hz decaying body.
        length = int(0.20 * sr)
        end = min(n, i + length)
        tt = np.arange(end - i, dtype=np.float64) / sr
        kick = 0.85 * np.sin(2 * math.pi * 55.0 * tt) * np.exp(-tt * 22.0)
        y[i:end] += kick
        # Click transient (helps onset/beat tracking).
        click_len = min(n - i, int(0.018 * sr))
        if click_len > 0:
            y[i:i + click_len] += 0.55 * rng.normal(0.0, 1.0, click_len) * np.exp(
                -np.linspace(0.0, 8.0, click_len)
            )
        # Bass root, held most of the beat.
        bass_len = min(n - i, int(min(beat_int * 1.05, 0.55) * sr))
        if bass_len > 0:
            tt = np.arange(bass_len, dtype=np.float64) / sr
            root = 55.0 if bt < third else (82.5 if bt < 2 * third else 110.0)
            env = np.exp(-tt * 3.0)
            y[i:i + bass_len] += 0.22 * np.sin(2 * math.pi * root * tt) * env
        # Offbeat hat.
        hi = int(round((float(bt) + beat_int / 2.0) * sr))
        if hi < n:
            hat_len = min(n - hi, int(0.025 * sr))
            if hat_len > 0:
                y[hi:hi + hat_len] += 0.08 * rng.normal(0.0, 1.0, hat_len) * np.exp(
                    -np.linspace(0.0, 7.0, hat_len)
                )
        # High block: eighth-note chord shimmer.
        if bt >= 2 * third:
            for offset, freq in ((0.0, 220.0), (beat_int / 2.0, 277.18), (beat_int, 329.63)):
                ci = int(round((float(bt) + offset) * sr))
                if ci >= n:
                    continue
                chord_len = min(n - ci, int(0.14 * sr))
                tt = np.arange(chord_len, dtype=np.float64) / sr
                y[ci:ci + chord_len] += 0.09 * np.sin(2 * math.pi * freq * tt) * np.exp(
                    -tt * 9.0
                )

    # A quiet bed makes the energy curve less synthetic but still deterministic.
    y += rng.normal(0.0, 0.0035, n)
    y *= gain
    # Short fades avoid decoder/edge clicks.
    fade = max(1, int(0.03 * sr))
    y[:fade] *= np.linspace(0.0, 1.0, fade)
    y[-fade:] *= np.linspace(1.0, 0.0, fade)
    peak = float(np.max(np.abs(y))) if n else 0.0
    if peak > 0:
        y = y / peak * 0.90
    sf.write(str(p), y.astype(np.float32), int(sr), subtype="PCM_16")
    return p


def synthesize_test_video(
    path: Path,
    seconds: float = 6.0,
    width: int = 320,
    height: int = 180,
    fps: int = 30,
    index: int = 0,
    crf: int = 30,
) -> Path:
    """Generate a tiny H.264 test clip with ffmpeg's testsrc2 source."""
    if seconds <= 0 or width <= 0 or height <= 0 or fps <= 0:
        raise SynthesisError("视频参数必须为正数")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    hue = (int(index) * 47) % 360
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi",
        "-i", "testsrc2=size=%dx%d:rate=%d:duration=%s" % (width, height, fps, seconds),
        "-vf", "hue=h=%d:s=1" % hue,
        "-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(p),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except FileNotFoundError as exc:
        raise SynthesisError("找不到 ffmpeg，无法合成测试视频") from exc
    except subprocess.TimeoutExpired as exc:
        raise SynthesisError("ffmpeg 合成测试视频超时") from exc
    if proc.returncode != 0 or not p.is_file():
        raise SynthesisError(
            "ffmpeg 合成测试视频失败（exit %d）：%s"
            % (proc.returncode, (proc.stderr or "").strip()[:300])
        )
    return p
