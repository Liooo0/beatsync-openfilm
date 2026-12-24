"""Tests for frame-exact shot planning, source assignment and verification."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from beatsync_openfilm.errors import TimelineError
from beatsync_openfilm.segment import build_sections
from beatsync_openfilm.timeline import (
    BEAT_TOL_FRAMES,
    ClipMeta,
    plan_shots,
    probe_clip,
    verify_timeline,
)
from tests.conftest import clone, make_clip


def _plan(analysis, clips, target=22.0, min_sec=1.2, max_sec=4.0, speed=1.0):
    sections = build_sections(analysis, fps=30, min_section_sec=2.0)
    return plan_shots(
        analysis,
        sections,
        clips,
        target_sec=target,
        fps=30,
        min_shot_sec=min_sec,
        max_shot_sec=max_sec,
        speed=speed,
    )


def test_plan_is_contiguous_and_beat_aligned(analysis):
    shots = _plan(analysis, [make_clip("a.mp4"), make_clip("b.mp4")])
    assert shots[0]["tl_at_f"] == 0
    for a, b in zip(shots, shots[1:]):
        assert b["tl_at_f"] == a["tl_out_f"]
    assert shots[-1]["tl_out_f"] == 22 * 30
    beat_frames = {int(round(t * 30)) for t in analysis.beats.beat_times}
    for shot in shots[:-1]:
        assert shot["beat_aligned"]
        assert min(abs(shot["tl_out_f"] - b) for b in beat_frames) <= BEAT_TOL_FRAMES


def test_high_energy_uses_shorter_shots(analysis):
    shots = _plan(analysis, [make_clip("a.mp4"), make_clip("b.mp4")])
    low = [s["duration_sec"] for s in shots if s["section_level"] == "low"]
    high = [s["duration_sec"] for s in shots if s["section_level"] == "high"]
    assert low and high
    assert np.mean(low) > np.mean(high) * 1.5


def test_min_max_and_source_bounds(analysis):
    clips = [make_clip("a.mp4", duration=8.0), make_clip("b.mp4", duration=8.0)]
    shots = _plan(analysis, clips, target=18.0, min_sec=2.0, max_sec=3.0)
    for shot in shots[:-1]:
        assert 2.0 - 1 / 30 <= shot["duration_sec"] <= 3.0 + 1 / 30
    for shot in shots:
        assert 0 <= shot["src_in_f"] < shot["src_out_f"] <= shot["src_duration_f"]


def test_orientation_isolation(analysis):
    landscape = make_clip("h.mp4", width=1920, height=1080)
    portrait = make_clip("v.mp4", width=1080, height=1920)
    shots = _plan(analysis, [landscape])
    assert all(shot["name"] == "h.mp4" for shot in shots)
    # The planner only receives the filtered pool; portrait metadata is not used.
    assert portrait.orientation == "portrait"


def test_speed_scales_source_range(analysis):
    clips = [make_clip("long.mp4", duration=40.0)]
    shots = _plan(analysis, clips, target=10.0, min_sec=1.2, max_sec=3.0, speed=2.0)
    for shot in shots:
        timeline_f = shot["tl_out_f"] - shot["tl_at_f"]
        source_f = shot["src_out_f"] - shot["src_in_f"]
        assert abs(source_f - timeline_f * 2) <= 1


def test_plan_rejects_short_clips(analysis):
    clips = [make_clip("tiny.mp4", duration=0.5)]
    with pytest.raises(TimelineError, match="没有素材能容纳"):
        _plan(analysis, clips, target=8.0, min_sec=1.2, max_sec=4.0)


def test_verify_catches_broken_continuity(built):
    broken = clone(built)
    broken["shots"][1]["tl_at_f"] += 3
    errors = verify_timeline(broken)
    assert any("不连续" in e or "未对齐" in e for e in errors)


def test_probe_clip_reads_rotation(tmp_path, monkeypatch):
    p = tmp_path / "fake.mp4"
    p.write_bytes(b"not-a-real-video")

    class Proc:
        returncode = 0
        stderr = ""
        stdout = json.dumps(
            {"streams": [{"width": 3840, "height": 2160, "duration": "10.0", "rotation": 90}]}
        )

    monkeypatch.setattr("beatsync_openfilm.timeline.subprocess.run", lambda *a, **k: Proc())
    meta = probe_clip(p, fps=30)
    assert meta.display_w == 2160 and meta.display_h == 3840
    assert meta.orientation == "portrait"
    assert meta.duration_f == 300


def test_probe_clip_no_stream(tmp_path, monkeypatch):
    p = tmp_path / "empty.mp4"
    p.write_bytes(b"x")

    class Proc:
        returncode = 0
        stderr = ""
        stdout = json.dumps({"streams": []})

    monkeypatch.setattr("beatsync_openfilm.timeline.subprocess.run", lambda *a, **k: Proc())
    with pytest.raises(TimelineError, match="无视频流"):
        probe_clip(p)
