"""CLI smoke tests with real synthesized media."""
from __future__ import annotations

import json
from pathlib import Path

from beatsync_openfilm.cli import main


def test_cli_synth_analyze_and_build(bgm, clips_dir, tmp_path: Path):
    assert main(["synth", "--out", str(tmp_path / "synth.wav"), "--duration", "4"]) == 0
    assert (tmp_path / "synth.wav").is_file()

    analysis_path = tmp_path / "analysis.json"
    assert main(["analyze", "--bgm", str(bgm), "--out", str(analysis_path)]) == 0
    payload = json.loads(analysis_path.read_text(encoding="utf-8"))
    assert payload["beats"]["beats"] >= 10
    assert 105 <= payload["beats"]["bpm"] <= 135

    assert main([
        "build", "--bgm", str(bgm), "--clips-dir", str(clips_dir),
        "--out-dir", str(tmp_path / "stage"), "--target-sec", "12",
        "--max-shot-sec", "3.0",
    ]) == 0
    assert (tmp_path / "stage" / "timeline.json").is_file()


def test_cli_run_and_validate(bgm, clips_dir, tmp_path: Path):
    out = tmp_path / "run"
    rc = main([
        "run", "--bgm", str(bgm), "--clips-dir", str(clips_dir),
        "--out-dir", str(out), "--target-sec", "12",
        "--max-shot-sec", "3.0", "--section-subtitles",
    ])
    assert rc == 0
    timeline = out / "timeline" / "timeline.json"
    openfilm = out / "openfilm" / "openfilm_timeline.json"
    overlays = out / "openfilm" / "overlays.json"
    assert timeline.is_file() and openfilm.is_file() and overlays.is_file()
    assert main([
        "validate", "--timeline", str(timeline),
        "--openfilm", str(openfilm), "--overlays", str(overlays),
    ]) == 0


def test_cli_missing_input_returns_2(tmp_path: Path):
    assert main(["analyze", "--bgm", str(tmp_path / "nope.wav")]) == 2


def test_cli_validate_bad_contract_returns_1(tmp_path: Path):
    bad = tmp_path / "overlays.json"
    bad.write_text(json.dumps({"version": 2}), encoding="utf-8")
    assert main(["validate", "--overlays", str(bad)]) == 1


def test_cli_build_missing_clips_returns_2(analysis, tmp_path: Path):
    # An empty clip directory is an actionable input error (exit 2), not a
    # partially written timeline that silently passes verification.
    assert main([
        "build", "--bgm", str(Path(analysis.path)), "--clips-dir", str(tmp_path),
        "--out-dir", str(tmp_path / "out"),
    ]) == 2


def test_cli_start_bpm_for_analyze_build_and_run(clips_dir, tmp_path: Path):
    from beatsync_openfilm.synth import synthesize_click_track

    bgm = synthesize_click_track(
        tmp_path / "bgm_83.wav", bpm=83.0, duration_sec=16.0, sr=22050
    )

    analysis_path = tmp_path / "analysis_83.json"
    assert main([
        "analyze", "--bgm", str(bgm), "--out", str(analysis_path),
        "--start-bpm", "83",
    ]) == 0
    payload = json.loads(analysis_path.read_text(encoding="utf-8"))
    assert payload["beats"]["start_bpm"] == 83.0
    assert 80.0 <= payload["beats"]["bpm"] <= 86.0
    assert 0.0 <= payload["beats"]["tempo_confidence"] <= 1.0
    assert "beat_drift" in payload["beats"]

    assert main([
        "build", "--bgm", str(bgm), "--clips-dir", str(clips_dir),
        "--out-dir", str(tmp_path / "stage83"), "--target-sec", "10",
        "--max-shot-sec", "3.0", "--start-bpm", "83",
    ]) == 0
    timeline = json.loads(
        (tmp_path / "stage83" / "timeline.json").read_text(encoding="utf-8")
    )
    assert 80.0 <= timeline["bgm"]["bpm"] <= 86.0
    assert timeline["bgm"]["tempo_diagnostics"]["start_bpm"] == 83.0

    out = tmp_path / "run83"
    assert main([
        "run", "--bgm", str(bgm), "--clips-dir", str(clips_dir),
        "--out-dir", str(out), "--target-sec", "10",
        "--max-shot-sec", "3.0", "--start-bpm", "83",
    ]) == 0
    openfilm = json.loads(
        (out / "openfilm" / "openfilm_timeline.json").read_text(encoding="utf-8")
    )
    assert 80.0 <= openfilm["bgm"]["bpm"] <= 86.0
