"""非整数帧率（23.976 / 29.97）的回归。

NTSC 系帧率不能无损取整：23.976 截断成 23 会让「帧号 × 秒」的换算整体偏移
（144 帧在 23.976fps 下是 6.006s，按 23fps 算却是 6.261s，差 0.25s）。
本文件锁死三件事：
1. CLI 接受小数帧率，整数写法仍然可用
2. 产物同时写出整数 fps（OpenFilm 渲染器用）与 fps_exact（内部换算用）
3. verify / adapt 都按精确帧率复核，不会因为取整判失败
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from beatsync_openfilm.cli import _positive_fps
from beatsync_openfilm.errors import ContractError
from beatsync_openfilm.openfilm import project_fps
from beatsync_openfilm.timeline import build_timeline, verify_timeline, write_json

def _build(bgm: Path, clips_dir: Path, fps: float) -> dict:
    """用共享的合成媒体在指定帧率下规划时间线。

    build_timeline 接收的是 BGM 路径与素材目录（内部自己做分析），
    所以这里也传路径，而不是预先算好的 analysis。
    """
    return build_timeline(
        bgm, clips_dir,
        target_sec=6.0, fps=fps,
        min_shot_sec=0.5, max_shot_sec=2.0,
        min_section_sec=1.0,
    )


class TestPositiveFpsParser:
    """argparse 类型转换器：小数可用，非法值必须被拒。"""

    @pytest.mark.parametrize("raw,expected", [
        ("30", 30.0),
        ("23.976", 23.976),
        ("29.97", 29.97),
        ("59.94", 59.94),
        ("1", 1.0),
        ("0.5", 0.5),
        ("  24  ", 24.0),  # float() 自己会去空白
    ])
    def test_accepts_positive_numbers(self, raw: str, expected: float) -> None:
        assert _positive_fps(raw) == pytest.approx(expected)

    @pytest.mark.parametrize("raw", [
        "0", "0.0", "-1", "-23.976", "nan", "inf", "-inf", "abc", "", "1e999",
    ])
    def test_rejects_non_positive_or_non_numeric(self, raw: str) -> None:
        with pytest.raises(argparse.ArgumentTypeError):
            _positive_fps(raw)


class TestFpsInTimeline:
    """产物里 fps 的两个字段。"""

    @pytest.mark.parametrize("fps", [23.976, 29.97, 59.94, 24000 / 1001])
    def test_fractional_fps_rounds_to_nearest_int(self, bgm, clips_dir, fps: float) -> None:
        tl = _build(bgm, clips_dir, fps)
        project = tl["project"]
        assert project["fps"] == round(fps)
        assert project["fps_exact"] == pytest.approx(fps, rel=0, abs=1e-6)

    def test_integer_fps_keeps_exact_field_equal(self, bgm, clips_dir) -> None:
        for fps in (24, 30, 60):
            tl = _build(bgm, clips_dir, float(fps))
            assert tl["project"]["fps"] == fps
            assert tl["project"]["fps_exact"] == pytest.approx(float(fps))

    def test_verify_passes_for_fractional_fps(self, bgm, clips_dir) -> None:
        for fps in (23.976, 29.97, 59.94):
            tl = _build(bgm, clips_dir, fps)
            assert verify_timeline(tl) == [], f"{fps}fps 的 timeline 不该报错"

    def test_truncation_would_have_broken_it(self, bgm, clips_dir) -> None:
        """反例：去掉 fps_exact、用截断的整数 fps 复核，必须报错。

        这条守住修复本身——如果有人删掉 fps_exact，测试要红。
        """
        tl = _build(bgm, clips_dir, 23.976)
        stale = json.loads(json.dumps(tl))
        stale["project"].pop("fps_exact")
        stale["project"]["fps"] = 23  # 模拟旧行为：截断
        errors = verify_timeline(stale)
        assert errors, "截断成 23fps 复核应当报错，否则说明校验失效"


class TestProjectFpsHelper:
    """openfilm.project_fps 的取值优先级。"""

    def test_prefers_fps_exact(self) -> None:
        assert project_fps({"fps": 24, "fps_exact": 23.976}) == pytest.approx(23.976)

    def test_falls_back_to_int_fps(self) -> None:
        assert project_fps({"fps": 30}) == pytest.approx(30.0)

    def test_ignores_invalid_fps_exact(self) -> None:
        for bad in (0, -1, None, "23.976", True, False):
            assert project_fps({"fps": 25, "fps_exact": bad}) == pytest.approx(25.0)

    def test_raises_when_neither_usable(self) -> None:
        for payload in ({}, {"fps": 0}, {"fps": None}, {"fps": "30"}):
            with pytest.raises(ContractError):
                project_fps(payload)


class TestEndToEndFractional:
    """从 build 到写盘再读回，帧数换算必须自洽。"""

    def test_written_file_roundtrips(self, bgm, clips_dir, tmp_path: Path) -> None:
        fps = 23.976
        tl = _build(bgm, clips_dir, fps)
        out = tmp_path / "timeline.json"
        write_json(out, tl)

        loaded = json.loads(out.read_text(encoding="utf-8"))
        assert verify_timeline(loaded) == []

        real_fps = project_fps(loaded["project"])
        total_frames = int(loaded["shots"][-1]["tl_out_f"])
        total_sec = total_frames / real_fps
        int_fps = int(loaded["project"]["fps"])
        if int_fps != real_fps:
            drift = abs(total_sec - total_frames / int_fps)
            # 误差随成片时长线性增长：约 total_sec * |1/real - 1/int|。
            # 6 秒成片在 23.976 vs 24 下约 6ms，占比 0.1%；用相对阈值才不会被
            # 短片长误判，同时仍能证明「两种换算确实不同」。
            rel = drift / max(total_sec, 1e-9)
            assert rel > 1e-4, (
                "非整数帧率下两种换算应该可见地不同（drift=%.6fs, rel=%.2e）"
                % (drift, rel)
            )
