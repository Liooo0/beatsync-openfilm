"""Tests for decoding, energy envelope, beat grid and peak/valley events."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from beatsync_openfilm.audio import (
    analyze_audio,
    compute_energy_envelope,
    detect_beats,
    detect_energy_events,
    load_audio,
)
from beatsync_openfilm.errors import AudioAnalysisError


def test_bpm_close_to_120(analysis):
    assert 105.0 <= analysis.beats.bpm <= 135.0, analysis.beats.bpm


def test_beat_grid_is_strictly_increasing_and_bounded(analysis):
    beats = analysis.beats.beat_times
    assert beats.size >= 10
    assert np.all(np.diff(beats) > 0)
    assert 0.0 <= beats[0] < 2.0
    assert beats[-1] <= analysis.duration + 1e-9
    assert analysis.beats.strong_beat_times.size >= 2
    assert set(np.round(analysis.beats.strong_beat_times, 6)).issubset(
        set(np.round(beats, 6))
    )


def test_energy_envelope_structure(analysis):
    energy = analysis.energy
    assert energy.times.size == energy.rms.size == energy.db.size == energy.norm.size
    assert np.all(np.diff(energy.times) >= 0)
    assert np.all(energy.norm >= 0.0) and np.all(energy.norm <= 1.0)
    assert abs(float(energy.db.max())) < 1e-6
    assert energy.times[-1] <= analysis.duration + 1e-9
    assert 0.0 <= energy.value_at(0.0) <= 1.0


def test_energy_events_found(analysis):
    peaks, valleys = analysis.peaks, analysis.valleys
    assert peaks and valleys
    assert all(0.0 <= p.time <= analysis.duration for p in peaks)
    assert all(0.0 <= v.time <= analysis.duration for v in valleys)
    assert max(p.value for p in peaks) >= max(v.value for v in valleys)


def test_silence_has_zero_energy_but_no_beat():
    sr = 22050
    y = np.zeros(sr * 2, dtype=np.float32)
    energy = compute_energy_envelope(y, sr)
    assert np.allclose(energy.norm, 0.0)
    peaks, valleys = detect_energy_events(energy)
    assert peaks == [] and valleys == []
    with pytest.raises(AudioAnalysisError):
        detect_beats(y, sr)


def test_missing_and_short_audio_errors(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        load_audio(tmp_path / "missing.wav")
    with pytest.raises(AudioAnalysisError):
        load_audio(tmp_path / "missing.wav", sr=0)


def test_analysis_is_json_serializable(analysis):
    import json

    json.dumps(analysis.summary())
