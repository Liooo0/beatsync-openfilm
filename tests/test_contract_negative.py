"""契约校验的负例：坏输入必须报出**具体**错误，而不是笼统失败。

validate_openfilm_timeline 与 validate_overlays 是产物的最后一道闸门。
它们的主要价值不在「好输入能过」，而在「坏输入能被指出是哪个字段坏了」——
否则接入方只会看到一句「不合法」，无从下手。

产物结构（实测）：
- openfilm_timeline: version / project{fps,aspect,w,h} / bgm / clips / packaging / render
- overlays:         version / aspect / skin / stage / duration / safe_area / slots
  slots 里才是 title_card / subtitle{cues} / chapter_callout / ending_card
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from beatsync_openfilm.errors import ContractError
from beatsync_openfilm.openfilm import (
    adapt_timeline,
    make_overlays,
    to_openfilm_timeline,
    validate_openfilm_timeline,
    validate_overlays,
)

from tests.conftest import clone


def _base_openfilm(built) -> dict:
    """从一份合法的内部 timeline 生成合法的 openfilm_timeline（纯函数，不写文件）。"""
    return to_openfilm_timeline(clone(built), bgm_src="bgm.wav")


def _base_overlays(built) -> dict:
    return make_overlays(clone(built))


def _assert_error_mentions(errors, needle: str) -> None:
    assert errors, "应当报错但没报"
    joined = " | ".join(errors)
    assert needle in joined, f"错误信息应当提到 {needle!r}，实际: {joined}"


class TestOpenfilmTimelineValidation:
    def test_valid_passes(self, built) -> None:
        assert validate_openfilm_timeline(_base_openfilm(built)) == []

    @pytest.mark.parametrize("bad", [[], "str", 42, None])
    def test_rejects_non_dict(self, bad) -> None:
        assert validate_openfilm_timeline(bad), f"{bad!r} 应当被拒"

    def test_bad_version(self, built) -> None:
        cfg = clone(_base_openfilm(built))
        cfg["version"] = 999
        _assert_error_mentions(validate_openfilm_timeline(cfg), "version")

    def test_bad_aspect(self, built) -> None:
        cfg = clone(_base_openfilm(built))
        cfg["project"]["aspect"] = "4:3"
        _assert_error_mentions(validate_openfilm_timeline(cfg), "aspect")

    @pytest.mark.parametrize("bad_w", [0, -1, "1920", None])
    def test_bad_stage_width(self, built, bad_w) -> None:
        cfg = clone(_base_openfilm(built))
        cfg["project"]["w"] = bad_w
        _assert_error_mentions(validate_openfilm_timeline(cfg), "w")

    def test_bad_bgm_fade(self, built) -> None:
        cfg = clone(_base_openfilm(built))
        cfg["bgm"]["fade_out_f"] = -5
        _assert_error_mentions(validate_openfilm_timeline(cfg), "fade")

    def test_bad_bgm_range(self, built) -> None:
        cfg = clone(_base_openfilm(built))
        cfg["bgm"]["in_f"] = 100
        cfg["bgm"]["out_f"] = 50  # out < in
        _assert_error_mentions(validate_openfilm_timeline(cfg), "in_f")

    def test_missing_project(self, built) -> None:
        cfg = clone(_base_openfilm(built))
        cfg.pop("project")
        _assert_error_mentions(validate_openfilm_timeline(cfg), "project")

    def test_bad_render_codec(self, built) -> None:
        cfg = clone(_base_openfilm(built))
        cfg["render"] = {"v_codec": ""}
        assert validate_openfilm_timeline(cfg), "空 v_codec 应当被拒"


class TestOverlaysValidation:
    def test_valid_passes(self, built) -> None:
        assert validate_overlays(_base_overlays(built)) == []

    @pytest.mark.parametrize("bad", [[], "x", 1, None])
    def test_rejects_non_dict(self, bad) -> None:
        assert validate_overlays(bad)

    def test_bad_version(self, built) -> None:
        ov = clone(_base_overlays(built))
        ov["version"] = 42
        _assert_error_mentions(validate_overlays(ov), "version")

    def test_bad_aspect(self, built) -> None:
        ov = clone(_base_overlays(built))
        ov["aspect"] = "4:3"
        _assert_error_mentions(validate_overlays(ov), "aspect")

    def test_bad_skin(self, built) -> None:
        ov = clone(_base_overlays(built))
        ov["skin"] = "not-a-real-skin"
        _assert_error_mentions(validate_overlays(ov), "skin")

    def test_bad_safe_area_object(self, built) -> None:
        ov = clone(_base_overlays(built))
        ov["safe_area"] = "not an object"
        _assert_error_mentions(validate_overlays(ov), "safe_area")

    def test_safe_area_out_of_range(self, built) -> None:
        ov = clone(_base_overlays(built))
        ov["safe_area"] = {"left": 0.9, "right": 0.05, "top": 0.05, "bottom": 0.05}
        _assert_error_mentions(validate_overlays(ov), "safe_area")

    def test_missing_slot(self, built) -> None:
        ov = clone(_base_overlays(built))
        ov["slots"].pop("title_card")
        _assert_error_mentions(validate_overlays(ov), "title_card")

    def test_empty_title(self, built) -> None:
        ov = clone(_base_overlays(built))
        ov["slots"]["title_card"]["title"] = ""
        _assert_error_mentions(validate_overlays(ov), "title")

    def test_empty_ending_title(self, built) -> None:
        ov = clone(_base_overlays(built))
        ov["slots"]["ending_card"]["title"] = 123
        _assert_error_mentions(validate_overlays(ov), "ending")

    def test_bad_subtitle_cues_type(self, built) -> None:
        ov = clone(_base_overlays(built))
        ov["slots"]["subtitle"] = {"cues": "should be a list"}
        _assert_error_mentions(validate_overlays(ov), "cues")

    def test_subtitle_cue_with_empty_text(self, built) -> None:
        ov = clone(_base_overlays(built))
        ov["slots"]["subtitle"] = {"cues": [{"start": 0.0, "end": 1.0, "text": ""}]}
        assert validate_overlays(ov), "空 text 的 cue 应当被拒"

    def test_slot_window_inverted(self, built) -> None:
        ov = clone(_base_overlays(built))
        slot = ov["slots"]["title_card"]
        slot["start"], slot["end"] = slot["end"], slot["start"]
        assert validate_overlays(ov), "start > end 的槽位应当被拒"

    def test_slot_window_exceeds_duration(self, built) -> None:
        ov = clone(_base_overlays(built))
        ov["slots"]["title_card"]["end"] = float(ov["duration"]) + 100.0
        assert validate_overlays(ov), "超出成片时长的窗口应当被拒"


class TestAdaptErrorPaths:
    """adapt_timeline 对坏输入的兜底（会写文件，所以用 tmp_path）。"""

    def test_rejects_non_dict_timeline(self, tmp_path: Path) -> None:
        with pytest.raises((ContractError, TypeError, AttributeError, KeyError)):
            adapt_timeline("not a dict", tmp_path)

    def test_rejects_timeline_without_shots(self, built, tmp_path: Path) -> None:
        tl = clone(built)
        tl["shots"] = []
        with pytest.raises(ContractError):
            adapt_timeline(tl, tmp_path)


class TestProjectFpsHelper:
    """project_fps 的取值优先级（小数帧率修复的配套）。"""

    def test_prefers_fps_exact(self) -> None:
        from beatsync_openfilm.openfilm import project_fps
        assert project_fps({"fps": 24, "fps_exact": 23.976}) == pytest.approx(23.976)

    def test_falls_back_to_int_fps(self) -> None:
        from beatsync_openfilm.openfilm import project_fps
        assert project_fps({"fps": 30}) == pytest.approx(30.0)

    def test_raises_when_unusable(self) -> None:
        from beatsync_openfilm.openfilm import project_fps
        for payload in ({}, {"fps": 0}, {"fps": None}):
            with pytest.raises(ContractError):
                project_fps(payload)
