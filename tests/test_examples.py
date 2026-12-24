"""Validate the checked-in example outputs against the live contract code."""
from __future__ import annotations

import json
from pathlib import Path

from beatsync_openfilm.openfilm import validate_openfilm_timeline, validate_overlays
from beatsync_openfilm.timeline import verify_timeline

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def _load(name: str):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def test_examples_are_valid_contracts():
    timeline = _load("timeline.example.json")
    openfilm = _load("openfilm_timeline.example.json")
    overlays = _load("overlays.example.json")
    assert verify_timeline(timeline) == []
    assert validate_openfilm_timeline(openfilm) == []
    assert validate_overlays(overlays) == []
    assert openfilm["bgm"]["out_f"] == timeline["verify"]["total_f"]
    assert overlays["duration"] == timeline["verify"]["total_sec"]


def test_acceptance_example_checks_are_true():
    acceptance = _load("acceptance.example.json")
    assert acceptance["ok"] is True
    assert all(acceptance["checks"].values())
