"""Audio decoding, energy envelope, beat grid and peak/valley detection.

Only librosa/numpy/scipy/soundfile are used.  The module sets NUMBA_CACHE_DIR
before importing librosa: on this Mac's Python 3.9 user-site installation numba
cannot create its default cache locator, which otherwise breaks the first lazy
librosa import (``librosa.load``).  The cache is per-user and disposable.
"""
from __future__ import annotations

import math
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Must be set before librosa (and therefore numba) is imported.
_CACHE_DIR = Path(
    os.environ.get("NUMBA_CACHE_DIR")
    or (Path(tempfile.gettempdir()) / "beatsync-openfilm-numba")
)
try:  # pragma: no cover - environment dependent, harmless if it fails
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("NUMBA_CACHE_DIR", str(_CACHE_DIR))
except OSError:
    pass

import librosa  # noqa: E402
import numpy as np  # noqa: E402
from scipy.ndimage import median_filter, uniform_filter1d  # noqa: E402
from scipy.signal import find_peaks  # noqa: E402

from .errors import AudioAnalysisError  # noqa: E402

DEFAULT_SR = 22050
DEFAULT_HOP = 512
DEFAULT_FRAME = 2048

# Musical tempo prior used for octave (half/double) correction.  Values outside
# this range are folded back into it when onset evidence supports the fold.
TARGET_BPM_MIN = 60.0
TARGET_BPM_MAX = 125.0
# The band is a prior for octave selection, not a hard clamp.  A track at
# 59.95 BPM should stay at 60-ish rather than be folded to 119.9, so the
# identity candidate is allowed this far outside the band.  Halves, doubles and
# quarters must still land strictly inside it.
TARGET_BPM_MARGIN = 1.5
_FOLD_FACTORS = (0.25, 0.5, 1.0, 2.0, 4.0)
_ALIGN_TOL_SEC = 0.07


def _autocorrelation_peak_ratio(ac: np.ndarray, lag: float) -> float:
    """Interpolated normalized autocorrelation value at a (fractional) lag."""
    if ac.size < 2 or lag <= 0.0 or lag >= float(ac.size - 1):
        return 0.0
    base = float(ac[0])
    if base <= 1e-12:
        return 0.0
    lo = int(math.floor(lag))
    hi = min(lo + 1, int(ac.size) - 1)
    frac = float(lag) - float(lo)
    value = float(ac[lo]) * (1.0 - frac) + float(ac[hi]) * frac
    return max(0.0, min(1.0, value / base))


def _onset_alignment(
    grid: np.ndarray,
    onset_times: np.ndarray,
    tolerance: float = _ALIGN_TOL_SEC,
) -> Tuple[float, float, float]:
    """Precision/recall/F1 between a beat grid and independently detected onsets."""
    if grid.size == 0 or onset_times.size == 0:
        return 0.0, 0.0, 0.0
    # Small grids (one song) make the pairwise distance matrices cheap.
    on_to_grid = np.min(np.abs(onset_times[:, None] - grid[None, :]), axis=1)
    grid_to_on = np.min(np.abs(grid[:, None] - onset_times[None, :]), axis=1)
    recall = float(np.mean(on_to_grid <= tolerance))
    precision = float(np.mean(grid_to_on <= tolerance))
    if precision + recall <= 0.0:
        return 0.0, precision, recall
    f1 = 2.0 * precision * recall / (precision + recall)
    return f1, precision, recall


def _best_grid_alignment(
    onset_times: np.ndarray,
    bpm: float,
    duration: float,
) -> Tuple[float, float, float]:
    """Best phase-aligned grid F1 for a candidate tempo (used when folding)."""
    if bpm <= 0.0 or onset_times.size == 0:
        return 0.0, 0.0, 0.0
    period = 60.0 / float(bpm)
    phases = np.unique(np.concatenate(([0.0], np.mod(onset_times, period))))
    if phases.size > 32:
        phases = np.quantile(phases, np.linspace(0.0, 1.0, 32))
    best = (0.0, 0.0, 0.0)
    for phase in phases:
        grid = np.arange(float(phase), duration + 1e-9, period)
        f1, precision, recall = _onset_alignment(grid, onset_times)
        if f1 > best[0]:
            best = (f1, precision, recall)
    return best


def _onset_interval_match(period_sec: float, onset_times: np.ndarray) -> float:
    """How well a candidate beat period matches the median adjacent onset gap.

    A beat period is expected to be an integer multiple of the dominant onset
    spacing (1x for a plain pulse, 2x when onsets also land on off-beats).
    """
    if period_sec <= 0.0 or onset_times.size < 2:
        return 0.0
    gaps = np.diff(onset_times)
    gaps = gaps[gaps > 1e-4]
    if gaps.size == 0:
        return 0.0
    median_gap = float(np.median(gaps))
    if median_gap <= 0.0:
        return 0.0
    ratio = float(period_sec) / median_gap
    multiple = max(1.0, float(round(ratio)))
    error = abs(ratio - multiple) / multiple
    return max(0.0, min(1.0, 1.0 - 2.0 * error))


def _refine_tempo_from_frames(
    beat_frames: np.ndarray,
    sr: int,
    hop_length: int,
) -> Optional[Dict[str, Any]]:
    """Least-squares tempo from the detected beat *frames*, not the FFT bin.

    ``librosa.beat.beat_track`` reports tempo at the resolution of the onset
    envelope, i.e. one lag per ``hop_length`` block.  At hop=512/22050 Hz one
    frame is ~23 ms, so a 120 BPM click track (ideal lag 21.53 frames) can only
    land on 21 or 22 frames -> 125.5 or 119.8 BPM.  With a 20 s track that is a
    ~2.5 BPM error and ~120 ms of accumulated drift by the last beat.

    Fitting a straight line to (beat index -> frame) recovers the period to a
    fraction of a frame, because the regression uses *all* beats at once:
    38 beats average the quantisation error down by sqrt(38).  The fit is
    iterated with outlier rejection so a single mis-detected beat cannot drag
    the slope.

    Returns None when there are too few beats to fit anything trustworthy;
    callers then keep the raw tempo.
    """
    frames = np.asarray(beat_frames, dtype=np.float64)
    if frames.size < 6 or hop_length <= 0 or sr <= 0:
        return None

    total = int(frames.size)
    # Original beat positions, NOT renumbered after each rejection: dropping an
    # interior beat must leave a gap in the index axis, otherwise every later
    # beat is off by one and the line can never be straight again.
    positions = np.arange(frames.size, dtype=np.float64)
    slope = intercept = 0.0
    residual = np.zeros(0, dtype=np.float64)
    for _ in range(3):
        if frames.size < 6:
            return None
        slope, intercept = np.polyfit(positions, frames, 1)
        if not np.isfinite(slope) or slope <= 0.0:
            return None
        residual = np.abs(frames - (slope * positions + intercept))
        # One frame of slack, or a quarter beat, whichever is looser: real
        # music has expressive timing, so a strict 1-frame cut would reject
        # legitimate beats.
        keep = residual <= max(1.0, 0.25 * slope)
        if keep.all():
            break
        frames = frames[keep]
        positions = positions[keep]
        # Rejecting most of the beats means the line is being fitted to a
        # coincidence rather than to a period.  Require a solid majority to
        # survive; anything less is not a tempo.
        if frames.size < max(6, int(0.6 * total)):
            return None
    else:
        # Three rounds of rejection without converging: the "beats" are not
        # actually periodic.  The caller is better off with the raw tempo.
        return None

    refined = 60.0 * float(sr) / (float(slope) * float(hop_length))
    if not np.isfinite(refined) or refined <= 0.0:
        return None
    return {
        "bpm": float(refined),
        "frames_per_beat": float(slope),
        "phase_frames": float(intercept),
        "beats_used": int(frames.size),
        "beats_total": total,
        "max_residual_ms": round(
            float(residual.max()) * float(hop_length) / float(sr) * 1000.0, 2
        ),
    }


def _fold_tempo(
    raw_bpm: float,
    onset_env: np.ndarray,
    onset_times: np.ndarray,
    raw_beat_times: np.ndarray,
    sr: int,
    hop_length: int,
    duration: float,
) -> Tuple[float, float, Dict[str, Any]]:
    """Pick the best octave of ``raw_bpm`` inside the 60-125 BPM target band.

    Candidate tempi are the raw value plus its half/double/quarter octaves.
    Each candidate is scored from (a) normalized onset autocorrelation,
    (b) alignment against independently detected onsets, and (c) how well its
    period matches the median adjacent onset gap.  The raw tempo is kept when
    it is already in band and no octave has clearly stronger evidence.
    """
    if not np.isfinite(raw_bpm) or raw_bpm <= 0.0:
        return raw_bpm, 1.0, {}

    max_lag = max(8, int(round(60.0 * float(sr) / (TARGET_BPM_MIN * float(hop_length)))) + 4)
    ac = librosa.autocorrelate(np.asarray(onset_env, dtype=np.float64), max_size=max_lag)

    candidates: List[Dict[str, Any]] = []
    for factor in _FOLD_FACTORS:
        candidate = float(raw_bpm) * float(factor)
        is_identity = abs(float(factor) - 1.0) < 1e-9
        margin = TARGET_BPM_MARGIN if is_identity else 0.0
        if (
            candidate < TARGET_BPM_MIN - margin - 1e-6
            or candidate > TARGET_BPM_MAX + margin + 1e-6
        ):
            continue
        if not is_identity:
            # Folding always lands inside the band; the reported value is the
            # in-band octave, not the raw one.
            candidate = min(TARGET_BPM_MAX, max(TARGET_BPM_MIN, candidate))
        lag = 60.0 * float(sr) / (candidate * float(hop_length))
        ac_ratio = _autocorrelation_peak_ratio(ac, lag)
        if abs(factor - 1.0) < 1e-9:
            # The raw grid may track expressive timing, so score the actual
            # beat frames instead of an idealized constant-tempo grid.
            f1, precision, recall = _onset_alignment(raw_beat_times, onset_times)
        else:
            f1, precision, recall = _best_grid_alignment(onset_times, candidate, duration)
        interval_match = _onset_interval_match(60.0 / candidate, onset_times)
        score = 0.50 * f1 + 0.35 * ac_ratio + 0.15 * interval_match
        candidates.append(
            {
                "bpm": candidate,
                "factor": float(factor),
                "score": float(score),
                "onset_alignment": float(f1),
                "precision": float(precision),
                "recall": float(recall),
                "autocorrelation": float(ac_ratio),
                "interval_match": float(interval_match),
            }
        )

    if not candidates:
        return raw_bpm, 1.0, {
            "raw_bpm": round(float(raw_bpm), 3),
            "fold_factor": 1.0,
            "folded": False,
            "target_range": [TARGET_BPM_MIN, TARGET_BPM_MAX],
        }

    chosen = max(
        candidates,
        key=lambda c: (round(c["score"], 9), -abs(math.log2(c["factor"]))),
    )
    diagnostics = {
        "raw_bpm": round(float(raw_bpm), 3),
        "bpm": round(float(chosen["bpm"]), 3),
        "fold_factor": round(float(chosen["factor"]), 4),
        "folded": abs(float(chosen["factor"]) - 1.0) > 1e-9,
        "target_range": [TARGET_BPM_MIN, TARGET_BPM_MAX],
        "target_margin": TARGET_BPM_MARGIN,
        "onset_alignment": round(float(chosen["onset_alignment"]), 4),
        "onset_precision": round(float(chosen["precision"]), 4),
        "onset_recall": round(float(chosen["recall"]), 4),
        "autocorrelation": round(float(chosen["autocorrelation"]), 4),
        "interval_match": round(float(chosen["interval_match"]), 4),
        "score": round(float(chosen["score"]), 4),
    }
    return float(chosen["bpm"]), float(chosen["factor"]), diagnostics


def _beat_drift(beat_times: np.ndarray, bpm: float) -> Dict[str, Any]:
    """Summarize interval stability and long-term tempo drift of a grid."""
    mean_times = np.asarray(beat_times, dtype=np.float64)
    if mean_times.size < 2 or bpm <= 0.0:
        return {
            "expected_interval_sec": round(60.0 / bpm, 6) if bpm > 0 else None,
            "beats": int(mean_times.size),
            "interval_std_ms": 0.0,
            "max_abs_deviation_ms": 0.0,
            "drift_ms_per_min": 0.0,
            "drift_ppm": 0.0,
        }
    expected = 60.0 / float(bpm)
    intervals = np.diff(mean_times)
    # Drift is a change over time, so measure it against the track's own mean
    # interval.  The difference between that interval and the reported BPM is
    # reported separately as ``tempo_bias`` (it is estimator error, not drift).
    baseline = float(np.mean(intervals))
    deviations = intervals - baseline
    if mean_times.size >= 3:
        slope = float(np.polyfit(np.arange(mean_times.size, dtype=np.float64), mean_times, 1)[0])
    else:
        slope = baseline
    drift_ratio = (slope - baseline) / baseline if baseline > 0.0 else 0.0
    bias_ratio = (baseline - expected) / expected if expected > 0.0 else 0.0
    return {
        "expected_interval_sec": round(expected, 6),
        "beats": int(mean_times.size),
        "median_interval_sec": round(float(np.median(intervals)), 6),
        "mean_interval_sec": round(baseline, 6),
        "interval_std_ms": round(float(np.std(deviations)) * 1000.0, 3),
        "max_abs_deviation_ms": round(float(np.max(np.abs(deviations))) * 1000.0, 3),
        "tempo_bias_ms_per_min": round(float(bias_ratio) * 60000.0, 3),
        "drift_ms_per_min": round(float(drift_ratio) * 60000.0, 3),
        "drift_ppm": round(float(drift_ratio) * 1000000.0, 1),
    }


@dataclass
class EnergyEnvelope:
    """RMS energy at a fixed hop, with dB and 0..1 normalized curves."""

    times: np.ndarray
    rms: np.ndarray
    db: np.ndarray
    norm: np.ndarray
    sr: int
    hop_length: int
    duration: float

    @property
    def frame_rate(self) -> float:
        return self.sr / self.hop_length

    def value_at(self, seconds: float) -> float:
        """Nearest-frame normalized energy in [0, 1]."""
        if self.norm.size == 0:
            return 0.0
        idx = int(np.searchsorted(self.times, float(seconds), side="right") - 1)
        idx = max(0, min(idx, int(self.norm.size) - 1))
        return float(self.norm[idx])

    def level_at(self, seconds: float, q33: float, q66: float) -> str:
        value = self.value_at(seconds)
        if value <= q33:
            return "low"
        if value <= q66:
            return "mid"
        return "high"

    def summary(self) -> Dict[str, Any]:
        if self.norm.size == 0:
            return {"frames": 0, "min": 0.0, "max": 0.0, "mean": 0.0}
        return {
            "frames": int(self.norm.size),
            "frame_rate": round(float(self.frame_rate), 4),
            "min": round(float(self.norm.min()), 6),
            "max": round(float(self.norm.max()), 6),
            "mean": round(float(self.norm.mean()), 6),
        }


@dataclass
class BeatAnalysis:
    bpm: float
    beat_times: np.ndarray
    beat_strengths: np.ndarray
    strong_beat_times: np.ndarray
    onset_times: np.ndarray
    duration: float
    start_bpm: Optional[float] = None
    raw_bpm: Optional[float] = None
    fold_factor: float = 1.0
    tempo_confidence: float = 0.0
    onset_alignment: float = 0.0
    tempo_diagnostics: Dict[str, Any] = field(default_factory=dict)
    beat_drift: Dict[str, Any] = field(default_factory=dict)

    def summary(self) -> Dict[str, Any]:
        intervals = np.diff(self.beat_times) if self.beat_times.size > 1 else np.array([])
        return {
            "bpm": round(float(self.bpm), 3),
            "beats": int(self.beat_times.size),
            "strong_beats": int(self.strong_beat_times.size),
            "first_beat_sec": round(float(self.beat_times[0]), 4) if self.beat_times.size else None,
            "last_beat_sec": round(float(self.beat_times[-1]), 4) if self.beat_times.size else None,
            "median_interval_sec": round(float(np.median(intervals)), 4) if intervals.size else None,
            "tempo_confidence": round(float(self.tempo_confidence), 4),
            "onset_alignment": round(float(self.onset_alignment), 4),
            "start_bpm": self.start_bpm,
            "raw_bpm": round(float(self.raw_bpm), 3) if self.raw_bpm is not None else None,
            "fold_factor": round(float(self.fold_factor), 4),
            "tempo_diagnostics": self.tempo_diagnostics,
            "beat_drift": self.beat_drift,
        }


@dataclass
class EnergyPoint:
    time: float
    value: float

    def as_dict(self) -> Dict[str, float]:
        return {"time": round(float(self.time), 4), "value": round(float(self.value), 6)}


@dataclass
class AudioAnalysis:
    path: str
    sr: int
    duration: float
    energy: EnergyEnvelope
    beats: BeatAnalysis
    peaks: List[EnergyPoint]
    valleys: List[EnergyPoint]

    def summary(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "duration_sec": round(float(self.duration), 4),
            "sr": self.sr,
            "energy": self.energy.summary(),
            "beats": self.beats.summary(),
            "peaks": [p.as_dict() for p in self.peaks],
            "valleys": [v.as_dict() for v in self.valleys],
        }


def load_audio(path: Path, sr: int = DEFAULT_SR) -> Tuple[np.ndarray, int]:
    """Decode a file to mono float32 at ``sr``.

    librosa uses soundfile/audioread; explicit checks turn opaque decoder
    tracebacks into actionable errors for the CLI.
    """
    p = Path(path)
    if sr <= 0:
        raise AudioAnalysisError("采样率必须为正数: %s" % sr)
    if not p.is_file():
        raise FileNotFoundError("BGM 文件不存在: %s" % p)
    try:
        y, actual_sr = librosa.load(str(p), sr=sr, mono=True)
    except Exception as exc:  # librosa wraps many decoder exceptions
        raise AudioAnalysisError("无法解码 BGM %s: %s" % (p, exc)) from exc
    y = np.asarray(y, dtype=np.float32)
    if y.size == 0:
        raise AudioAnalysisError("BGM 解码结果为空: %s" % p)
    if not np.isfinite(y).all():
        y = np.nan_to_num(y, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)
    duration = float(y.size) / float(actual_sr)
    if duration < 0.2:
        raise AudioAnalysisError("BGM 太短（%.3fs），至少需要 0.2s" % duration)
    return y, int(actual_sr)


def compute_energy_envelope(
    y: np.ndarray,
    sr: int,
    hop_length: int = DEFAULT_HOP,
    frame_length: int = DEFAULT_FRAME,
    smooth_sec: float = 0.18,
) -> EnergyEnvelope:
    """Compute RMS -> dB -> normalized/smoothed energy at a fixed hop."""
    if hop_length <= 0 or frame_length <= 0:
        raise AudioAnalysisError("hop_length/frame_length 必须为正数")
    y = np.asarray(y, dtype=np.float32)
    if y.ndim != 1:
        y = np.mean(y, axis=0)
    if y.size == 0:
        raise AudioAnalysisError("音频为空，无法计算能量")

    rms = librosa.feature.rms(
        y=y, frame_length=int(frame_length), hop_length=int(hop_length), center=True
    )[0].astype(np.float64)
    peak = float(rms.max()) if rms.size else 0.0
    if peak <= 1e-10:
        db = np.full(rms.shape, -80.0, dtype=np.float64)
        norm = np.zeros(rms.shape, dtype=np.float64)
    else:
        db = librosa.amplitude_to_db(rms, ref=peak, top_db=80.0).astype(np.float64)
        span = float(db.max() - db.min())
        norm = (db - db.min()) / span if span > 1e-9 else np.zeros_like(db)

    frame_rate = float(sr) / float(hop_length)
    smooth_frames = max(1, int(round(float(smooth_sec) * frame_rate)))
    if smooth_frames % 2 == 0:
        smooth_frames += 1
    if smooth_frames > 1 and norm.size:
        norm = median_filter(norm, size=smooth_frames, mode="nearest")
        norm = uniform_filter1d(norm, size=max(1, smooth_frames // 2), mode="nearest")
    norm = np.clip(norm, 0.0, 1.0)

    times = librosa.frames_to_time(
        np.arange(rms.size, dtype=int), sr=int(sr), hop_length=int(hop_length)
    )
    duration = float(y.size) / float(sr)
    times = np.clip(times, 0.0, duration)
    return EnergyEnvelope(
        times=times.astype(np.float64),
        rms=rms,
        db=db,
        norm=norm.astype(np.float64),
        sr=int(sr),
        hop_length=int(hop_length),
        duration=duration,
    )


def detect_beats(
    y: np.ndarray,
    sr: int,
    hop_length: int = DEFAULT_HOP,
    start_bpm: Optional[float] = None,
) -> BeatAnalysis:
    """Detect a beat grid and mark strong beats from onset strength.

    ``start_bpm`` is handed to ``librosa.beat.beat_track`` as its tempo prior.
    When omitted, librosa's own default is preserved.  Independently of that
    prior, half/double-octave detections outside the 60-125 BPM band are folded
    back using onset autocorrelation and adjacent-onset interval evidence.
    """
    if start_bpm is not None:
        if not np.isfinite(start_bpm) or float(start_bpm) <= 0.0:
            raise AudioAnalysisError("start_bpm 必须为正数: %s" % start_bpm)
        start_bpm = float(start_bpm)
    y = np.asarray(y, dtype=np.float32)
    if y.size == 0:
        raise AudioAnalysisError("音频为空，无法检测节拍")
    duration = float(y.size) / float(sr)
    onset_env = librosa.onset.onset_strength(y=y, sr=int(sr), hop_length=int(hop_length))
    beat_kwargs: Dict[str, Any] = {
        "onset_envelope": onset_env,
        "sr": int(sr),
        "hop_length": int(hop_length),
        "units": "frames",
        "trim": True,
    }
    if start_bpm is not None:
        beat_kwargs["start_bpm"] = start_bpm
    try:
        tempo, frames = librosa.beat.beat_track(**beat_kwargs)
    except Exception as exc:
        raise AudioAnalysisError("节拍检测失败: %s" % exc) from exc

    raw_bpm = float(np.atleast_1d(tempo)[0])
    frames = np.asarray(frames, dtype=int)
    raw_times = librosa.frames_to_time(frames, sr=int(sr), hop_length=int(hop_length))
    raw_times = np.unique(np.clip(np.asarray(raw_times, dtype=np.float64), 0.0, duration))

    # librosa reports tempo at the onset-envelope's frame resolution, which at
    # hop=512/22050 Hz quantises 120 BPM to 117.5 and accumulates ~120 ms of
    # drift over 20 s.  Fit the beat frames instead; keep the librosa value for
    # diagnostics and comparison.
    tempo_fit = _refine_tempo_from_frames(frames, int(sr), int(hop_length))
    if tempo_fit is not None:
        # Only trust the fit when it agrees with librosa within one octave
        # boundary and a sane musical range; a wild fit means the beat frames
        # are not periodic and should not override the analyser.
        candidate = float(tempo_fit["bpm"])
        if 30.0 <= candidate <= 300.0 and abs(candidate - raw_bpm) <= 0.12 * raw_bpm:
            analyzed_bpm = candidate
        else:
            analyzed_bpm = raw_bpm
            tempo_fit = None
    else:
        analyzed_bpm = raw_bpm

    if raw_times.size < 2:
        if not np.isfinite(analyzed_bpm) or analyzed_bpm < 30.0 or analyzed_bpm > 300.0:
            raise AudioAnalysisError(
                "未能检测到稳定节拍（bpm=%s, beats=%d）" % (analyzed_bpm, raw_times.size)
            )
        interval = 60.0 / analyzed_bpm
        raw_times = np.arange(0.0, max(interval, duration), interval, dtype=np.float64)
        raw_times = raw_times[raw_times <= duration]
    if raw_times.size < 2:
        raise AudioAnalysisError("节拍点不足两条，无法规划切点")

    try:
        onset_frames = librosa.onset.onset_detect(
            onset_envelope=onset_env,
            sr=int(sr),
            hop_length=int(hop_length),
            units="frames",
        )
        onset_times = librosa.frames_to_time(
            onset_frames, sr=int(sr), hop_length=int(hop_length)
        )
        onset_times = np.unique(np.clip(onset_times, 0.0, duration))
    except Exception:
        onset_times = np.array([], dtype=np.float64)

    bpm, fold_factor, tempo_diagnostics = _fold_tempo(
        analyzed_bpm,
        onset_env,
        onset_times,
        raw_times,
        int(sr),
        int(hop_length),
        duration,
    )

    if abs(fold_factor - 1.0) > 1e-9:
        # Rebuild a regular grid at the folded tempo; the raw beat frames sit at
        # the other octave and cannot be decimated/duplicated safely.
        period = 60.0 / bpm
        phase = float(raw_times[0]) % period if raw_times.size else 0.0
        times = np.arange(phase, duration + 1e-9, period, dtype=np.float64)
        times = times[times <= duration]
        if times.size < 2:
            times = np.arange(0.0, duration + 1e-9, period, dtype=np.float64)
    else:
        times = raw_times
    times = np.unique(np.clip(np.asarray(times, dtype=np.float64), 0.0, duration))
    if times.size < 2:
        raise AudioAnalysisError("节拍点不足两条，无法规划切点")

    # Sample onset strength on the final grid (also covers rebuilt octave grids).
    idx = librosa.time_to_frames(times, sr=int(sr), hop_length=int(hop_length))
    idx = np.clip(idx, 0, max(0, onset_env.size - 1))
    raw_strength = np.asarray(onset_env[idx], dtype=np.float64)
    max_strength = float(raw_strength.max()) if raw_strength.size else 0.0
    strengths = raw_strength / max_strength if max_strength > 1e-9 else np.zeros_like(raw_strength)
    if strengths.size:
        threshold = float(np.quantile(strengths, 0.65))
        strong = times[strengths >= threshold]
    else:
        strong = times.copy()

    alignment_f1, _, _ = _onset_alignment(times, onset_times)
    ac = librosa.autocorrelate(
        np.asarray(onset_env, dtype=np.float64),
        max_size=max(
            8,
            int(round(60.0 * float(sr) / (TARGET_BPM_MIN * float(hop_length)))) + 4,
        ),
    )
    ac_ratio = _autocorrelation_peak_ratio(
        ac, 60.0 * float(sr) / (float(bpm) * float(hop_length))
    )
    tempo_confidence = max(0.0, min(1.0, 0.65 * alignment_f1 + 0.35 * ac_ratio))

    tempo_diagnostics = dict(tempo_diagnostics)
    tempo_diagnostics.setdefault("raw_bpm", round(float(analyzed_bpm), 3))
    tempo_diagnostics["librosa_bpm"] = round(float(raw_bpm), 3)
    if tempo_fit is not None:
        tempo_diagnostics["tempo_fit"] = {
            "bpm": round(float(tempo_fit["bpm"]), 3),
            "frames_per_beat": round(float(tempo_fit["frames_per_beat"]), 4),
            "beats_used": int(tempo_fit["beats_used"]),
            "beats_total": int(tempo_fit["beats_total"]),
            "max_residual_ms": float(tempo_fit["max_residual_ms"]),
        }
    tempo_diagnostics["bpm"] = round(float(bpm), 3)
    tempo_diagnostics["fold_factor"] = round(float(fold_factor), 4)
    tempo_diagnostics["folded"] = abs(float(fold_factor) - 1.0) > 1e-9
    tempo_diagnostics["start_bpm"] = start_bpm
    tempo_diagnostics["onset_alignment"] = round(float(alignment_f1), 4)
    tempo_diagnostics["autocorrelation"] = round(float(ac_ratio), 4)
    tempo_diagnostics["confidence"] = round(float(tempo_confidence), 4)

    return BeatAnalysis(
        bpm=bpm,
        beat_times=times,
        beat_strengths=strengths,
        strong_beat_times=np.asarray(strong, dtype=np.float64),
        onset_times=np.asarray(onset_times, dtype=np.float64),
        duration=duration,
        start_bpm=start_bpm,
        raw_bpm=raw_bpm,
        fold_factor=float(fold_factor),
        tempo_confidence=float(tempo_confidence),
        onset_alignment=float(alignment_f1),
        tempo_diagnostics=tempo_diagnostics,
        beat_drift=_beat_drift(times, bpm),
    )


def detect_energy_events(
    envelope: EnergyEnvelope,
    min_prominence: float = 0.08,
    min_distance_sec: float = 0.8,
) -> Tuple[List[EnergyPoint], List[EnergyPoint]]:
    """Return (peaks, valleys) of the smoothed normalized energy curve."""
    norm = np.asarray(envelope.norm, dtype=np.float64)
    if norm.size < 3:
        return [], []
    distance = max(1, int(round(float(min_distance_sec) * envelope.frame_rate)))
    peak_idx, _ = find_peaks(norm, prominence=float(min_prominence), distance=distance)
    valley_idx, _ = find_peaks(-norm, prominence=float(min_prominence), distance=distance)
    peaks = [EnergyPoint(float(envelope.times[i]), float(norm[i])) for i in peak_idx]
    valleys = [EnergyPoint(float(envelope.times[i]), float(norm[i])) for i in valley_idx]
    return peaks, valleys


def analyze_audio(
    path: Path,
    sr: int = DEFAULT_SR,
    hop_length: int = DEFAULT_HOP,
    frame_length: int = DEFAULT_FRAME,
    smooth_sec: float = 0.18,
    min_event_distance_sec: float = 0.8,
    start_bpm: Optional[float] = None,
) -> AudioAnalysis:
    """Decode + analyze one BGM file in a single call."""
    y, actual_sr = load_audio(path, sr=sr)
    energy = compute_energy_envelope(
        y,
        actual_sr,
        hop_length=hop_length,
        frame_length=frame_length,
        smooth_sec=smooth_sec,
    )
    beats = detect_beats(y, actual_sr, hop_length=hop_length, start_bpm=start_bpm)
    peaks, valleys = detect_energy_events(
        energy, min_distance_sec=min_event_distance_sec
    )
    return AudioAnalysis(
        path=str(Path(path)),
        sr=actual_sr,
        duration=float(y.size) / float(actual_sr),
        energy=energy,
        beats=beats,
        peaks=peaks,
        valleys=valleys,
    )
