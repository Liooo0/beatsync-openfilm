"""Energy-aware sectioning: level runs + short-run merge + beat/valley snapping."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .audio import AudioAnalysis, EnergyPoint
from .errors import TimelineError

LEVELS = ("low", "mid", "high")


@dataclass
class Section:
    index: int
    start: float
    end: float
    level: str
    mean_energy: float
    peak_energy: float
    start_f: int
    end_f: int

    @property
    def duration(self) -> float:
        return float(self.end - self.start)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "index": int(self.index),
            "start_sec": round(float(self.start), 4),
            "end_sec": round(float(self.end), 4),
            "start_f": int(self.start_f),
            "end_f": int(self.end_f),
            "level": self.level,
            "duration_sec": round(self.duration, 4),
            "mean_energy": round(float(self.mean_energy), 6),
            "peak_energy": round(float(self.peak_energy), 6),
        }


def energy_quantiles(envelope_norm: np.ndarray) -> Tuple[float, float]:
    if envelope_norm.size == 0:
        return 0.0, 1.0
    q33, q66 = np.quantile(envelope_norm, [0.33, 0.66])
    if not np.isfinite(q33) or not np.isfinite(q66) or q66 - q33 < 1e-9:
        return 0.0, 1.0
    return float(q33), float(q66)


def level_for_value(value: float, q33: float, q66: float) -> str:
    if value <= q33:
        return "low"
    if value <= q66:
        return "mid"
    return "high"


def _smoothed_levels(norm: np.ndarray, q33: float, q66: float, frame_rate: float) -> np.ndarray:
    values = np.ones(norm.shape, dtype=np.int8)
    values[norm <= q33] = 0
    values[(norm > q33) & (norm <= q66)] = 1
    values[norm > q66] = 2
    # A categorical median on integer labels removes one-off transient labels.
    size = max(1, int(round(0.45 * frame_rate)))
    if size % 2 == 0:
        size += 1
    if size > 1 and values.size:
        from scipy.ndimage import median_filter

        values = median_filter(values, size=size, mode="nearest").astype(np.int8)
    return values


def _runs_to_sections(
    values: np.ndarray,
    times: np.ndarray,
    duration: float,
    norm: np.ndarray,
    fps: int,
    q33: float,
    q66: float,
) -> List[Dict[str, Any]]:
    if values.size == 0:
        return []
    raw: List[Tuple[float, float]] = []
    start = 0
    for i in range(1, values.size):
        if values[i] != values[start]:
            raw.append((0.0 if not raw else raw[-1][1], float(times[i])))
            start = i
    raw.append((0.0 if not raw else raw[-1][1], float(duration)))

    sections: List[Dict[str, Any]] = []
    for start_sec, end_sec in raw:
        if end_sec <= start_sec:
            continue
        a = int(np.searchsorted(times, start_sec, side="left"))
        b = int(np.searchsorted(times, end_sec, side="left"))
        b = max(a + 1, min(b, norm.size)) if norm.size else a
        segment = norm[a:b] if norm.size else np.array([0.0])
        mean_e = float(np.mean(segment)) if segment.size else 0.0
        peak_e = float(np.max(segment)) if segment.size else 0.0
        sections.append(
            {
                "start": float(start_sec),
                "end": float(end_sec),
                "level": level_for_value(mean_e, q33, q66),
                "mean": mean_e,
                "peak": peak_e,
            }
        )
    return sections


def _merge_short(
    sections: List[Dict[str, Any]],
    min_sec: float,
    q33: float,
    q66: float,
) -> List[Dict[str, Any]]:
    if not sections:
        return []
    while len(sections) > 1:
        short_index: Optional[int] = None
        for i, sec in enumerate(sections):
            if sec["end"] - sec["start"] < float(min_sec) - 1e-9:
                short_index = i
                break
        if short_index is None:
            break
        i = short_index
        if i == 0:
            n = 1
        elif i == len(sections) - 1:
            n = i - 1
        else:
            left = sections[i - 1]
            right = sections[i + 1]
            # Merge into the neighbour with the closer mean energy.
            n = i - 1 if abs(left["mean"] - sections[i]["mean"]) <= abs(
                right["mean"] - sections[i]["mean"]
            ) else i + 1
        a, b = sorted((i, n))
        merged = dict(sections[a])
        merged["end"] = sections[b]["end"]
        total = max(1e-9, merged["end"] - merged["start"])
        merged["mean"] = (
            sections[a]["mean"] * max(0.0, sections[a]["end"] - sections[a]["start"])
            + sections[b]["mean"] * max(0.0, sections[b]["end"] - sections[b]["start"])
        ) / total
        merged["peak"] = max(sections[a]["peak"], sections[b]["peak"])
        merged["level"] = level_for_value(float(merged["mean"]), q33, q66)
        sections = sections[:a] + [merged] + sections[b + 1 :]
    return sections


def _snap_boundaries(
    sections: List[Dict[str, Any]],
    beat_times: np.ndarray,
    valleys: Sequence[EnergyPoint],
    min_sec: float,
    fps: int,
) -> None:
    """Move internal boundaries to the nearest beat (valleys break ties)."""
    if len(sections) < 2:
        return
    beats = np.asarray(beat_times, dtype=np.float64)
    if beats.size:
        intervals = np.diff(beats)
        median_interval = float(np.median(intervals)) if intervals.size else 0.5
    else:
        median_interval = 0.5
    tolerance = max(0.06, 0.45 * median_interval)
    valley_times = np.asarray([v.time for v in valleys], dtype=np.float64)

    for i in range(len(sections) - 1):
        boundary = float(sections[i]["end"])
        candidates: List[Tuple[float, float]] = []
        if beats.size:
            j = int(np.argmin(np.abs(beats - boundary)))
            candidates.append((abs(float(beats[j]) - boundary), float(beats[j])))
        if valley_times.size:
            j = int(np.argmin(np.abs(valley_times - boundary)))
            candidates.append(
                (abs(float(valley_times[j]) - boundary) + 0.035, float(valley_times[j]))
            )
        if not candidates:
            continue
        distance, candidate = min(candidates, key=lambda item: (item[0], item[1]))
        if distance > tolerance:
            continue
        lo = float(sections[i]["start"]) + float(min_sec) * 0.75
        hi = float(sections[i + 1]["end"]) - float(min_sec) * 0.75
        if not (lo <= candidate <= hi):
            continue
        sections[i]["end"] = candidate
        sections[i + 1]["start"] = candidate


def build_sections(
    analysis: AudioAnalysis,
    fps: int = 30,
    min_section_sec: float = 2.0,
) -> List[Section]:
    """Segment the whole BGM by energy level and snap boundaries to beats.

    The returned sections always start at 0 and end at the BGM duration, are
    contiguous, and have positive duration.  A single section is returned for
    very short or flat audio.
    """
    if fps <= 0:
        raise TimelineError("fps 必须为正数")
    duration = float(analysis.duration)
    if duration <= 0:
        raise TimelineError("BGM 时长必须为正数")
    q33, q66 = energy_quantiles(analysis.energy.norm)
    values = _smoothed_levels(
        analysis.energy.norm, q33, q66, analysis.energy.frame_rate
    )
    raw = _runs_to_sections(
        values,
        analysis.energy.times,
        duration,
        analysis.energy.norm,
        fps,
        q33,
        q66,
    )
    min_sec = min(float(min_section_sec), max(0.2, duration / 3.0))
    merged = _merge_short(raw, min_sec, q33, q66)
    _snap_boundaries(merged, analysis.beats.beat_times, analysis.valleys, min_sec, fps)

    # Normalize coverage after snapping and rebuild labels from the final means.
    if not merged:
        merged = [
            {
                "start": 0.0,
                "end": duration,
                "level": level_for_value(
                    float(analysis.energy.norm.mean()) if analysis.energy.norm.size else 0.0,
                    q33,
                    q66,
                ),
                "mean": float(analysis.energy.norm.mean()) if analysis.energy.norm.size else 0.0,
                "peak": float(analysis.energy.norm.max()) if analysis.energy.norm.size else 0.0,
            }
        ]
    merged[0]["start"] = 0.0
    merged[-1]["end"] = duration
    for i in range(1, len(merged)):
        merged[i]["start"] = merged[i - 1]["end"]
    for sec in merged:
        sec["level"] = level_for_value(float(sec["mean"]), q33, q66)

    sections: List[Section] = []
    for i, sec in enumerate(merged):
        start = max(0.0, min(float(sec["start"]), duration))
        end = max(start, min(float(sec["end"]), duration))
        if end - start <= 1e-9:
            continue
        sections.append(
            Section(
                index=len(sections) + 1,
                start=start,
                end=end,
                level=str(sec["level"]),
                mean_energy=float(sec["mean"]),
                peak_energy=float(sec["peak"]),
                start_f=int(round(start * fps)),
                end_f=int(round(end * fps)),
            )
        )
    if not sections:
        raise TimelineError("无法生成有效能量分段")
    return sections


def section_at(sections: Sequence[Section], seconds: float) -> Section:
    if not sections:
        raise TimelineError("能量分段为空")
    t = float(seconds)
    for sec in sections:
        if sec.start <= t < sec.end:
            return sec
    return sections[-1] if t >= sections[-1].start else sections[0]


def sections_as_dicts(sections: Sequence[Section]) -> List[Dict[str, Any]]:
    return [s.as_dict() for s in sections]
