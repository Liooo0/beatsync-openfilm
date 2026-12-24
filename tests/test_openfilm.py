"""Tests for the OpenFilm timeline and overlays.json adapters."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatsync_openfilm.demo import REFERENCE_OVERLAYS, REFERENCE_OVERLAYS_9X16
from beatsync_openfilm.errors import ContractError
from beatsync_openfilm.openfilm import (
    DEFAULT_SAFE_AREA,
    adapt_timeline,
    make_overlays,
    to_openfilm_timeline,
    validate_openfilm_timeline,
    validate_overlays,
)
from tests.conftest import clone


def test_openfilm_contract_exact_fields(built):
    of = to_openfilm_timeline(built)
    assert set(of) == {"version", "project", "bgm", "clips", "packaging", "render"}
    # fps_exact 是给非整数帧率用的精确值；整数帧率下它也总是存在，
    # 下游可以无条件读它而不必先判断。
    assert set(of["project"]) == {"fps", "aspect", "w", "h", "fps_exact"}
    assert set(of["bgm"]) == {"src", "bpm", "in_f", "out_f", "fade_out_f", "sections"}
    assert set(of["clips"][0]) == {
        "id", "src", "name", "src_in_f", "src_out_f", "tl_at_f", "tl_out_f",
        "speed", "section", "beats",
    }
    assert of["version"] == 1
    assert of["clips"][0]["tl_at_f"] == 0
    for a, b in zip(of["clips"], of["clips"][1:]):
        assert b["tl_at_f"] == a["tl_out_f"]
    assert of["clips"][-1]["tl_out_f"] == of["bgm"]["out_f"]
    assert of["bgm"]["out_f"] == built["verify"]["total_f"]
    assert validate_openfilm_timeline(of) == []
    json.dumps(of)


def test_overlay_defaults_and_slots(built):
    ov = make_overlays(built)
    assert ov["version"] == 1
    assert ov["aspect"] == "16:9"
    assert ov["stage"] == {"width": 1920, "height": 1080}
    assert ov["safe_area"] == DEFAULT_SAFE_AREA["16:9"]
    assert set(ov["slots"]) == {"title_card", "subtitle", "chapter_callout", "ending_card"}
    assert ov["slots"]["title_card"]["start"] == 0.0
    assert ov["slots"]["ending_card"]["end"] == pytest.approx(built["verify"]["total_sec"])
    assert ov["slots"]["chapter_callout"]["note_start"] >= ov["slots"]["chapter_callout"]["start"]
    assert ov["slots"]["chapter_callout"]["note_end"] <= ov["slots"]["chapter_callout"]["end"]
    assert ov["slots"]["chapter_callout"]["end"] <= ov["slots"]["ending_card"]["start"]
    assert validate_overlays(ov) == []


def test_overlay_template_preserves_stage_and_safe_area(built):
    template = {
        "version": 1,
        "aspect": "16:9",
        "skin": "vlog-clean",
        "stage": {"width": 1920, "height": 1080},
        "duration": 12.0,
        "safe_area": {"left": 0.05, "right": 0.07, "top": 0.04, "bottom": 0.09},
        "slots": {
            "title_card": {"start": 0, "end": 1, "kicker": "K", "title": "T", "subtitle": "S"},
            "subtitle": {"cues": []},
            "chapter_callout": {"start": 2, "end": 4, "index": "01", "chapter": "C", "note": "N", "note_start": 2.2, "note_end": 3.8},
            "ending_card": {"start": 10, "end": 12, "kicker": "E", "title": "T", "subtitle": "S"},
        },
    }
    ov = make_overlays(built, template=template)
    assert ov["skin"] == "vlog-clean"
    assert ov["safe_area"] == template["safe_area"]
    assert ov["stage"] == template["stage"]
    assert ov["duration"] == pytest.approx(built["verify"]["total_sec"])
    assert validate_overlays(ov) == []


def test_overlay_template_mismatch_rejected(built):
    template = {
        "version": 1, "aspect": "9:16", "skin": "tech-hud",
        "stage": {"width": 1080, "height": 1920}, "duration": 10.0,
        "safe_area": {"left": 0.08, "right": 0.1, "top": 0.14, "bottom": 0.22},
        "slots": {
            "title_card": {"start": 0, "end": 1, "title": "T"},
            "subtitle": {"cues": []},
            "chapter_callout": {"start": 2, "end": 4, "chapter": "C"},
            "ending_card": {"start": 8, "end": 10, "title": "T"},
        },
    }
    with pytest.raises(ContractError, match="aspect"):
        make_overlays(built, template=template)


def test_overlay_section_subtitles_are_non_overlapping(built):
    ov = make_overlays(built, section_subtitles=True)
    cues = ov["slots"]["subtitle"]["cues"]
    assert len(cues) == len(built["sections"])
    for a, b in zip(cues, cues[1:]):
        assert b["start"] >= a["end"]
    assert validate_overlays(ov) == []


def test_validate_overlays_rejects_bad_windows(built):
    ov = clone(make_overlays(built))
    ov["slots"]["subtitle"]["cues"] = [
        {"start": 1.0, "end": 3.0, "text": "a"},
        {"start": 2.0, "end": 4.0, "text": "b"},
    ]
    errors = validate_overlays(ov)
    assert any("重叠" in e for e in errors)

    ov2 = clone(make_overlays(built))
    ov2["slots"]["chapter_callout"]["note_start"] = 0.0
    errors2 = validate_overlays(ov2)
    assert any("note 区间" in e for e in errors2)


def test_validate_openfilm_rejects_gap(built):
    of = clone(to_openfilm_timeline(built))
    of["clips"][1]["tl_at_f"] += 2
    errors = validate_openfilm_timeline(of)
    assert any("不连续" in e for e in errors)
    of2 = clone(to_openfilm_timeline(built))
    of2["bgm"]["out_f"] += 1
    assert any("bgm.out_f" in e for e in validate_openfilm_timeline(of2))


def test_adapt_writes_both_files(built, tmp_path: Path):
    result = adapt_timeline(built, tmp_path, section_subtitles=True)
    assert Path(result["paths"]["openfilm_timeline"]).is_file()
    assert Path(result["paths"]["overlays"]).is_file()
    of = json.loads(Path(result["paths"]["openfilm_timeline"]).read_text(encoding="utf-8"))
    ov = json.loads(Path(result["paths"]["overlays"]).read_text(encoding="utf-8"))
    assert validate_openfilm_timeline(of) == []
    assert validate_overlays(ov) == []
    assert ov["slots"]["title_card"]["title"] == "节拍延时"


@pytest.mark.skipif(not REFERENCE_OVERLAYS.is_file(), reason="reference overlays not mounted")
def test_actual_16x9_reference_template(built):
    ov = make_overlays(built, template_path=REFERENCE_OVERLAYS)
    ref = json.loads(REFERENCE_OVERLAYS.read_text(encoding="utf-8"))
    assert ov["stage"] == ref["stage"]
    assert ov["safe_area"] == ref["safe_area"]
    assert ov["skin"] == ref["skin"]
    assert ov["aspect"] == ref["aspect"]
    assert validate_overlays(ov) == []


@pytest.mark.skipif(not REFERENCE_OVERLAYS_9X16.is_file(), reason="reference overlays not mounted")
def test_actual_9x16_reference_template(built):
    portrait = clone(built)
    portrait["project"]["aspect"] = "9:16"
    portrait["project"]["w"] = 1080
    portrait["project"]["h"] = 1920
    ov = make_overlays(portrait, template_path=REFERENCE_OVERLAYS_9X16)
    ref = json.loads(REFERENCE_OVERLAYS_9X16.read_text(encoding="utf-8"))
    assert ov["stage"] == ref["stage"]
    assert ov["safe_area"] == ref["safe_area"]
    assert ov["aspect"] == "9:16"
    assert validate_overlays(ov) == []
