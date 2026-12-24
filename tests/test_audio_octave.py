"""Independent tempo/octave fixtures and onset-alignment checks.

The legacy suite only fed a 120 BPM synthesized click track to every audio
assertion.  These fixtures use plain impulse trains at 60/83/120/161.5 BPM and
a deliberately weak rhythm so the tempo prior, octave folding and onset
alignment are exercised on unrelated material.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Tuple

import numpy as np
import pytest
import soundfile as sf

from beatsync_openfilm.audio import analyze_audio, detect_beats, load_audio
from beatsync_openfilm.errors import AudioAnalysisError


def _write_impulse_track(
    path: Path,
    bpm: float,
    duration_sec: float = 16.0,
    sr: int = 22050,
    weak: bool = False,
    seed: int = 3,
) -> Path:
    """Write a deterministic impulse train (no off-beat hats, no chord bed)."""
    rng = np.random.default_rng(int(seed))
    n = int(round(sr * duration_sec))
    y = np.zeros(n, dtype=np.float64)
    amplitude = 0.25 if weak else 0.9
    for beat in np.arange(0.0, float(duration_sec), 60.0 / float(bpm)):
        i = int(round(float(beat) * sr))
        length = min(n - i, int(0.006 * sr))
        if length <= 0:
            continue
        y[i:i + length] += (
            amplitude * rng.normal(0.0, 1.0, length) * np.hanning(length)
        )
    y += rng.normal(0.0, 0.005 if weak else 0.001, n)
    peak = float(np.max(np.abs(y))) if n else 0.0
    if peak > 0.0:
        y = y / peak * 0.90
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), y.astype(np.float32), int(sr), subtype="PCM_16")
    return path


@pytest.fixture(scope="module", params=[60.0, 83.0, 120.0])
def pulse_track(request, tmp_path_factory: pytest.TempPathFactory) -> Tuple[float, Path]:
    bpm = float(request.param)
    root = tmp_path_factory.mktemp("audio-fixtures")
    path = _write_impulse_track(root / ("pulse_%g.wav" % bpm), bpm)
    return bpm, path


@pytest.fixture(scope="module")
def weak_rhythm_track(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("audio-weak")
    return _write_impulse_track(root / "weak_83.wav", 83.0, weak=True)


@pytest.fixture(scope="module")
def fast_track(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("audio-fast")
    return _write_impulse_track(root / "pulse_161_5.wav", 161.5)


def _independent_onset_times(path: Path) -> Tuple[np.ndarray, np.ndarray]:
    """Detect onsets from raw audio without using any beat-grid output."""
    import librosa

    y, sr = librosa.load(str(path), sr=22050, mono=True)
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=512)
    frames = librosa.onset.onset_detect(
        onset_envelope=env, sr=sr, hop_length=512, units="frames"
    )
    times = librosa.frames_to_time(frames, sr=sr, hop_length=512)
    return np.asarray(times, dtype=np.float64), np.asarray(env, dtype=np.float64)


def _onset_alignment_rate(
    beat_times: np.ndarray,
    onset_times: np.ndarray,
    tolerance: float = 0.07,
) -> float:
    if beat_times.size == 0 or onset_times.size == 0:
        return 0.0
    on_to_beat = np.min(np.abs(onset_times[:, None] - beat_times[None, :]), axis=1)
    beat_to_on = np.min(np.abs(beat_times[:, None] - onset_times[None, :]), axis=1)
    recall = float(np.mean(on_to_beat <= tolerance))
    precision = float(np.mean(beat_to_on <= tolerance))
    return 2.0 * precision * recall / (precision + recall) if precision + recall else 0.0


def test_independent_tempo_fixtures(pulse_track: Tuple[float, Path]):
    expected_bpm, path = pulse_track
    analysis = analyze_audio(path)
    assert abs(analysis.beats.bpm - expected_bpm) <= 3.0, (
        expected_bpm,
        analysis.beats.bpm,
        analysis.beats.tempo_diagnostics,
    )
    # None of these fixtures should be folded: they are already in band.
    assert analysis.beats.fold_factor == 1.0
    assert analysis.beats.tempo_confidence >= 0.7


def test_independent_onset_alignment_not_self_referential(pulse_track: Tuple[float, Path]):
    expected_bpm, path = pulse_track
    analysis = analyze_audio(path)
    onset_times, _ = _independent_onset_times(path)
    ground_truth = np.arange(
        0.0, analysis.duration, 60.0 / expected_bpm, dtype=np.float64
    )

    # Beat grid vs. actual pulse positions (ground truth, not beat_times).
    beat_to_truth = np.min(
        np.abs(analysis.beats.beat_times[:, None] - ground_truth[None, :]), axis=1
    )
    assert float(np.mean(beat_to_truth <= 0.07)) >= 0.95
    # Onsets vs. beat grid from an independently detected onset set.
    assert _onset_alignment_rate(analysis.beats.beat_times, onset_times) >= 0.9
    assert analysis.beats.onset_alignment >= 0.9


def test_weak_rhythm_uses_start_bpm_prior(weak_rhythm_track: Path):
    analysis = analyze_audio(weak_rhythm_track, start_bpm=83.0)
    assert abs(analysis.beats.bpm - 83.0) <= 3.0, analysis.beats.tempo_diagnostics
    assert analysis.beats.start_bpm == 83.0
    assert analysis.beats.tempo_diagnostics["start_bpm"] == 83.0
    assert analysis.beats.fold_factor == 1.0


def test_octave_fold_161_to_80_75(fast_track: Path):
    analysis = analyze_audio(fast_track)
    assert 78.0 <= analysis.beats.bpm <= 84.0, analysis.beats.tempo_diagnostics
    assert analysis.beats.fold_factor == pytest.approx(0.5)
    assert 158.0 <= float(analysis.beats.raw_bpm) <= 165.0
    diagnostics = analysis.beats.tempo_diagnostics
    assert diagnostics["folded"] is True
    assert diagnostics["raw_bpm"] == pytest.approx(analysis.beats.raw_bpm)
    assert diagnostics["autocorrelation"] > 0.5
    assert diagnostics["interval_match"] > 0.8


def test_invalid_start_bpm_rejected(fast_track: Path):
    y, sr = load_audio(fast_track)
    with pytest.raises(AudioAnalysisError):
        detect_beats(y, sr, start_bpm=0.0)
    with pytest.raises(AudioAnalysisError):
        detect_beats(y, sr, start_bpm=float("nan"))


def test_analysis_json_has_tempo_confidence_and_drift(fast_track: Path):
    analysis = analyze_audio(fast_track)
    summary = analysis.summary()
    beats: Dict[str, object] = summary["beats"]
    assert 0.0 <= float(beats["tempo_confidence"]) <= 1.0
    assert "tempo_diagnostics" in beats
    drift = beats["beat_drift"]
    assert drift["beats"] == int(summary["beats"]["beats"])
    assert np.isfinite(float(drift["drift_ms_per_min"]))
    assert float(drift["interval_std_ms"]) >= 0.0
    assert float(drift["max_abs_deviation_ms"]) >= 0.0
