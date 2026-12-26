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
from beatsync_openfilm.errors import ContractError, TimelineError
from beatsync_openfilm.openfilm import (
    project_fps,
    to_openfilm_timeline,
    validate_openfilm_timeline,
)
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


class TestOpenfilmContractCarriesFpsExact:
    """下游契约必须同时带整数 fps 和精确值。

    OpenFilm 渲染器只认整数 fps，但把 23.976 直接写进 ``project.fps`` 会让任何
    读它的下游一头雾水（渲染器取整、脚本按 23.976 算，两边对不上）。契约里明确
    拆成 ``fps``（整数）和 ``fps_exact``（真值）。
    """

    def test_integer_fps_is_written(self, bgm, clips_dir) -> None:
        tl = _build(bgm, clips_dir, 23.976)
        of = to_openfilm_timeline(tl)
        assert of["project"]["fps"] == 24
        assert isinstance(of["project"]["fps"], int)

    def test_exact_value_is_preserved(self, bgm, clips_dir) -> None:
        tl = _build(bgm, clips_dir, 23.976)
        of = to_openfilm_timeline(tl)
        assert of["project"]["fps_exact"] == pytest.approx(23.976, abs=1e-6)

    @pytest.mark.parametrize("fps", [23.976, 29.97, 59.94])
    def test_ntsc_rates_round_to_nearest_integer(self, bgm, clips_dir, fps: float) -> None:
        tl = _build(bgm, clips_dir, fps)
        of = to_openfilm_timeline(tl)
        assert of["project"]["fps"] == int(round(fps))
        assert of["project"]["fps_exact"] == pytest.approx(fps, abs=1e-6)

    def test_integer_rate_keeps_clean_values(self, bgm, clips_dir) -> None:
        """整数帧率下 fps_exact 不该冒出 30.000001 之类的噪声。"""
        tl = _build(bgm, clips_dir, 30.0)
        of = to_openfilm_timeline(tl)
        assert of["project"]["fps"] == 30
        assert of["project"]["fps_exact"] == 30.0

    def test_generated_contract_validates(self, bgm, clips_dir) -> None:
        tl = _build(bgm, clips_dir, 23.976)
        assert validate_openfilm_timeline(to_openfilm_timeline(tl)) == []


class TestOpenfilmValidatorRejectsBadFps:
    """校验器必须拦住「把小数写进 fps」这类错误。"""

    def _mutate(self, bgm, clips_dir, **changes):
        of = to_openfilm_timeline(_build(bgm, clips_dir, 23.976))
        of["project"].update(changes)
        return of

    def test_fractional_fps_in_fps_field_is_rejected(self, bgm, clips_dir) -> None:
        of = self._mutate(bgm, clips_dir, fps=23.976)
        errors = validate_openfilm_timeline(of)
        assert any("整数" in e for e in errors), errors

    def test_non_positive_fps_exact_is_rejected(self, bgm, clips_dir) -> None:
        for bad in (0, -1, 0.0):
            of = self._mutate(bgm, clips_dir, fps_exact=bad)
            errors = validate_openfilm_timeline(of)
            assert any("fps_exact" in e for e in errors), (bad, errors)

    def test_non_numeric_fps_exact_is_rejected(self, bgm, clips_dir) -> None:
        of = self._mutate(bgm, clips_dir, fps_exact="23.976")
        errors = validate_openfilm_timeline(of)
        assert any("fps_exact" in e for e in errors), errors

    def test_fps_exact_that_rounds_elsewhere_is_rejected(self, bgm, clips_dir) -> None:
        """fps=24 配 fps_exact=23.0 是明显的写错（23.0 应该配 23）。"""
        of = self._mutate(bgm, clips_dir, fps=24, fps_exact=23.0)
        errors = validate_openfilm_timeline(of)
        assert any("四舍五入" in e for e in errors), errors

    def test_omitting_fps_exact_is_still_valid(self, bgm, clips_dir) -> None:
        """fps_exact 是可选字段：整数帧率的外部手写契约不该被拒。"""
        of = self._mutate(bgm, clips_dir)
        of["project"].pop("fps_exact")
        assert validate_openfilm_timeline(of) == []


class TestSubOneFpsRejectedEarly:
    """小于 1 的帧率必须在入口就被拒绝。

    回归：0.4 / 0.5 fps 曾经能一路规划到底，直到 to_openfilm_timeline 才
    报「project.fps 必须是正整数」——错误离输入太远，用户根本不知道是 fps 的问题。
    现在 build_timeline 入口直接拒绝，信息里点名是 OpenFilm 契约的限制。
    """

    @pytest.mark.parametrize("fps", [0.001, 0.4, 0.5, 0.9, 0.999])
    def test_sub_one_fps_rejected(self, bgm, clips_dir, fps: float) -> None:
        with pytest.raises(TimelineError) as exc:
            build_timeline(bgm, clips_dir, target_sec=4.0, fps=fps)
        msg = str(exc.value)
        assert "fps 必须 >= 1" in msg, msg
        assert "OpenFilm" in msg, "错误信息应当说明这是契约限制: %s" % msg

    @pytest.mark.parametrize("fps", [1.0, 23.976, 24.0, 29.97, 30.0, 60.0])
    def test_fps_at_or_above_one_accepted(self, bgm, clips_dir, fps: float) -> None:
        tl = build_timeline(bgm, clips_dir, target_sec=4.0, fps=fps,
                            min_shot_sec=0.5, max_shot_sec=2.0,
                            min_section_sec=1.0)
        assert tl["project"]["fps_exact"] == pytest.approx(fps)

    def test_cli_rejects_sub_one_fps_before_planning(self, clips_dir, bgm,
                                                     tmp_path, capsys) -> None:
        """CLI 应该在 build 阶段就失败，而不是跑完分析再炸。"""
        from beatsync_openfilm.cli import main as cli_main

        rc = cli_main([
            "build", "--bgm", str(bgm), "--clips-dir", str(clips_dir),
            "--out-dir", str(tmp_path / "out"), "--fps", "0.5",
        ])
        assert rc == 2, "应当返回 2（用户输入错误）"
        err = capsys.readouterr().err
        assert "fps 必须 >= 1" in err, err
