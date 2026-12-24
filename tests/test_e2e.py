"""End-to-end dry-run acceptance: synthetic media in, OpenFilm contracts out."""
from __future__ import annotations

import json
from pathlib import Path

from beatsync_openfilm.demo import run_demo
from beatsync_openfilm.openfilm import validate_openfilm_timeline, validate_overlays
from beatsync_openfilm.timeline import verify_timeline


def test_full_demo_dryrun(tmp_path: Path):
    result = run_demo(
        tmp_path / "demo",
        bpm=120.0,
        duration_sec=12.0,
        clips=3,
        clip_sec=4.0,
        fps=30,
        target_sec=10.0,
        min_shot_sec=1.0,
        max_shot_sec=2.5,
        aspect="16:9",
        overlay_template=None,
    )
    assert result["ok"] is True
    assert result["checks"] == {
        "timeline_verify_ok": True,
        "openfilm_contract_ok": True,
        "overlays_contract_ok": True,
    }
    assert result["summary"]["shots"] >= 3
    assert result["summary"]["sections"] >= 2
    assert result["summary"]["on_beat_shots"] >= result["summary"]["shots"] - 1

    timeline_path = Path(result["outputs"]["timeline"])
    of_path = Path(result["outputs"]["openfilm_timeline"])
    ov_path = Path(result["outputs"]["overlays"])
    acceptance_path = Path(result["outputs"]["acceptance"])
    assert timeline_path.is_file() and of_path.is_file() and ov_path.is_file()
    assert acceptance_path.is_file()

    timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
    openfilm = json.loads(of_path.read_text(encoding="utf-8"))
    overlays = json.loads(ov_path.read_text(encoding="utf-8"))
    assert verify_timeline(timeline) == []
    assert validate_openfilm_timeline(openfilm) == []
    assert validate_overlays(overlays) == []
    assert openfilm["bgm"]["out_f"] == timeline["verify"]["total_f"]
    assert overlays["duration"] == timeline["verify"]["total_sec"]
    assert all(
        b["tl_at_f"] == a["tl_out_f"] for a, b in zip(openfilm["clips"], openfilm["clips"][1:])
    )


def test_vertical_demo_dryrun(tmp_path: Path):
    result = run_demo(
        tmp_path / "vertical",
        bpm=120.0,
        duration_sec=9.0,
        clips=2,
        clip_sec=4.0,
        fps=30,
        target_sec=8.0,
        min_shot_sec=1.0,
        max_shot_sec=2.5,
        aspect="9:16",
        overlay_template=None,
    )
    assert result["ok"] is True
    assert result["summary"]["stage"] == {"width": 1080, "height": 1920}
    ov = json.loads(Path(result["outputs"]["overlays"]).read_text(encoding="utf-8"))
    assert ov["aspect"] == "9:16"
    assert ov["safe_area"]["bottom"] == 0.22
    assert validate_overlays(ov) == []
