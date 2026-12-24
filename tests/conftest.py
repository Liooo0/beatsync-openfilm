"""Shared fixtures and tiny helpers for the test suite."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Dict

import pytest

from beatsync_openfilm.audio import analyze_audio
from beatsync_openfilm.synth import synthesize_click_track, synthesize_test_video
from beatsync_openfilm.timeline import ClipMeta, build_timeline


@pytest.fixture(scope="session")
def bgm(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("media")
    return synthesize_click_track(root / "bgm_120.wav", bpm=120.0, duration_sec=24.0, sr=22050)


@pytest.fixture(scope="session")
def clips_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("clips")
    for i in range(4):
        synthesize_test_video(
            root / ("clip_%02d.mp4" % (i + 1)),
            seconds=6.0,
            width=320,
            height=180,
            fps=30,
            index=i,
        )
    return root


@pytest.fixture(scope="session")
def analysis(bgm: Path):
    return analyze_audio(bgm)


@pytest.fixture(scope="session")
def built(bgm: Path, clips_dir: Path) -> Dict[str, Any]:
    return build_timeline(
        bgm,
        clips_dir,
        target_sec=22.0,
        fps=30,
        aspect="16:9",
        min_shot_sec=1.2,
        max_shot_sec=4.0,
        min_section_sec=2.0,
    )


def make_clip(
    name: str = "clip.mp4",
    duration: float = 12.0,
    fps: int = 30,
    width: int = 1920,
    height: int = 1080,
    rotation: int = 0,
) -> ClipMeta:
    display_w, display_h = (height, width) if rotation in (90, 270) else (width, height)
    return ClipMeta(
        path="/fake/" + name,
        name=name,
        duration=duration,
        duration_f=max(1, int(round(duration * fps))),
        width=width,
        height=height,
        rotation=rotation,
        display_w=display_w,
        display_h=display_h,
        orientation="portrait" if display_h > display_w else "landscape",
    )


def clone(value: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(value)
