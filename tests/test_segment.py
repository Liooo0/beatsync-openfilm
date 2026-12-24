"""Tests for energy sectioning and boundary snapping."""
from __future__ import annotations

import numpy as np

from beatsync_openfilm.audio import detect_energy_events
from beatsync_openfilm.segment import (
    build_sections,
    energy_quantiles,
    level_for_value,
    section_at,
    sections_as_dicts,
)


def test_sections_cover_whole_track_contiguously(built, analysis):
    sections = built["sections"]
    assert sections
    assert sections[0]["start_sec"] == 0.0
    assert abs(sections[-1]["end_sec"] - analysis.duration) < 1e-3
    for a, b in zip(sections, sections[1:]):
        assert abs(a["end_sec"] - b["start_sec"]) < 1e-6
    assert all(s["end_sec"] > s["start_sec"] for s in sections)
    assert all(s["level"] in ("low", "mid", "high") for s in sections)


def test_sections_follow_energy_arc(analysis):
    sections = build_sections(analysis, fps=30, min_section_sec=2.0)
    by_level = {}
    for section in sections:
        by_level.setdefault(section.level, []).append(section.mean_energy)
    assert "low" in by_level and "high" in by_level
    assert np.mean(by_level["high"]) > np.mean(by_level["low"]) + 0.1


def test_section_boundaries_snap_near_beats(analysis):
    sections = build_sections(analysis, fps=30, min_section_sec=2.0)
    beats = analysis.beats.beat_times
    intervals = np.diff(beats)
    tolerance = max(0.08, 0.55 * float(np.median(intervals)))
    for section in sections[1:]:
        distance = float(np.min(np.abs(beats - section.start)))
        assert distance <= tolerance, (section.start, distance, tolerance)


def test_section_lookup_and_serialization(analysis):
    sections = build_sections(analysis, fps=30, min_section_sec=2.0)
    for section in sections:
        assert section_at(sections, section.start).index == section.index
    assert section_at(sections, analysis.duration + 5).index == sections[-1].index
    payload = sections_as_dicts(sections)
    assert payload[0]["start_f"] == 0
    assert all("mean_energy" in item and "level" in item for item in payload)


def test_quantiles_and_level_thresholds():
    q33, q66 = energy_quantiles(np.array([0.0, 0.2, 0.5, 0.8, 1.0]))
    assert q33 < q66
    assert level_for_value(0.0, q33, q66) == "low"
    assert level_for_value(1.0, q33, q66) == "high"
    # Degenerate/flat input gets a usable fallback range.
    flat_q33, flat_q66 = energy_quantiles(np.ones(10))
    assert flat_q33 == 0.0 and flat_q66 == 1.0


def test_flat_input_returns_one_section():
    from beatsync_openfilm.audio import AudioAnalysis, BeatAnalysis, EnergyEnvelope

    times = np.linspace(0.0, 2.0, 101)
    flat = np.full(times.shape, 0.5)
    envelope = EnergyEnvelope(
        times=times,
        rms=flat,
        db=np.zeros_like(flat),
        norm=flat,
        sr=22050,
        hop_length=512,
        duration=2.0,
    )
    beats = BeatAnalysis(
        bpm=120.0,
        beat_times=np.arange(0.0, 2.0, 0.5),
        beat_strengths=np.ones(4),
        strong_beat_times=np.arange(0.0, 2.0, 0.5),
        onset_times=np.array([], dtype=float),
        duration=2.0,
    )
    analysis = AudioAnalysis(
        path="/fake/flat.wav",
        sr=22050,
        duration=2.0,
        energy=envelope,
        beats=beats,
        peaks=[],
        valleys=[],
    )
    sections = build_sections(analysis, fps=30, min_section_sec=2.0)
    assert len(sections) == 1
    assert sections[0].start == 0.0
    assert abs(sections[0].end - analysis.duration) < 1e-6
