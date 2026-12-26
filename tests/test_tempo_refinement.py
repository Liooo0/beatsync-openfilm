"""节奏精度的回归测试。

librosa 的 ``beat_track`` 在 onset 包络的帧分辨率上报 tempo。hop=512 @ 22050Hz
意味着一个 lag 步长约 23ms，120 BPM 对应的理想 lag（21.53 帧）只能落在 21 或
22 帧，报出 125.5 或 119.8 BPM。20 秒的曲子累计下来是 120ms 的漂移——切点会
肉眼可见地偏出拍子。

本包用「拍点帧号 → 最小二乘直线」把周期恢复到亚帧精度。下面的测试守住这件事：
如果有人把精化去掉、或者把容差放宽到失去意义，这些用例会立刻红。
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from beatsync_openfilm.audio import (
    _refine_tempo_from_frames,
    analyze_audio,
    detect_beats,
)
from beatsync_openfilm.synth import synthesize_click_track

SR = 22050
HOP = 512


def _write_impulse_track(path: Path, bpm: float, duration_sec: float = 16.0) -> Path:
    """确定性脉冲串：每拍一个短噪声脉冲，没有 off-beat 或和弦层。

    click 合成轨有宽频能量和低频 bass，librosa 在 60-62 BPM 上会直接检出
    117-124 BPM 的八度误检。要测折叠带边界就得用这种「只有拍点」的信号。
    """
    import soundfile as sf

    rng = np.random.default_rng(3)
    n = int(round(SR * duration_sec))
    y = np.zeros(n, dtype=np.float64)
    for beat in np.arange(0.0, float(duration_sec), 60.0 / float(bpm)):
        i = int(round(float(beat) * SR))
        length = min(n - i, int(0.006 * SR))
        if length <= 0:
            continue
        y[i:i + length] += 0.9 * rng.normal(0.0, 1.0, length) * np.hanning(length)
    y += rng.normal(0.0, 0.001, n)
    peak = float(np.max(np.abs(y))) if n else 0.0
    if peak > 0.0:
        y = y / peak * 0.90
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), y.astype(np.float32), SR, subtype="PCM_16")
    return path


# --------------------------------------------------------------------------
# 纯函数：_refine_tempo_from_frames
# --------------------------------------------------------------------------


class TestRefinementMath:
    def test_perfect_grid_recovers_exact_tempo(self):
        """完美等距拍点必须还原到取样精度以内。"""
        for bpm in (83.0, 90.0, 100.0, 120.0, 140.0):
            period = 60.0 * SR / (bpm * HOP)  # 每拍多少帧
            frames = np.arange(40, dtype=np.float64) * period
            fit = _refine_tempo_from_frames(frames, SR, HOP)
            assert fit is not None, bpm
            assert fit["bpm"] == pytest.approx(bpm, rel=1e-6), (bpm, fit)

    def test_sub_frame_period_is_not_rounded(self):
        """核心回归：周期不能被取整到整数帧。

        120 BPM 在 hop=512/22050Hz 下是每拍 21.5332... 帧。取整成 22 帧就是
        117.45 BPM——这正是 librosa 报出来的值。精化必须保留小数。
        """
        exact = 60.0 * SR / (120.0 * HOP)
        assert abs(exact - round(exact)) > 0.4, "这个帧率下正好整帧，测试失去意义"
        frames = np.arange(50, dtype=np.float64) * exact
        fit = _refine_tempo_from_frames(frames, SR, HOP)
        assert fit is not None
        assert fit["bpm"] == pytest.approx(120.0, rel=1e-6)
        # 取整版本会差 2% 以上
        rounded_bpm = 60.0 * SR / (round(exact) * HOP)
        assert abs(rounded_bpm - 120.0) > 2.0

    def test_single_outlier_beat_is_rejected(self):
        """一个离谱的拍点不能把斜率拖走。"""
        period = 60.0 * SR / (120.0 * HOP)
        frames = np.arange(40, dtype=np.float64) * period
        frames[17] += period * 0.6  # 往后退了大半拍
        fit = _refine_tempo_from_frames(frames, SR, HOP)
        assert fit is not None
        assert fit["bpm"] == pytest.approx(120.0, rel=1e-3)
        assert fit["beats_used"] < fit["beats_total"], "应当剔除掉那个离群点"

    def test_expressive_timing_within_quarter_beat_is_kept(self):
        """真实演奏的微小抖动属于正常timing，不该被当作离群点丢弃。

        真人鼓手的拍点会偏离理想网格几十毫秒。容差设成 1/4 拍就是为了容纳
        这个，同时仍然拦得住真正的误检。
        """
        period = 60.0 * SR / (100.0 * HOP)
        rng = np.random.default_rng(11)
        jitter = rng.uniform(-0.12, 0.12, size=40) * period
        frames = np.arange(40, dtype=np.float64) * period + jitter
        fit = _refine_tempo_from_frames(frames, SR, HOP)
        assert fit is not None
        assert fit["bpm"] == pytest.approx(100.0, rel=2e-3)
        assert fit["beats_used"] == 40, "微小抖动不该被剔除"

    def test_too_few_beats_returns_none(self):
        for n in (0, 1, 5):
            frames = np.arange(n, dtype=np.float64) * 20.0
            assert _refine_tempo_from_frames(frames, SR, HOP) is None, n

    def test_non_positive_slope_returns_none(self):
        """拍点倒序排列时拟合斜率为负，必须拒绝而不是给个负 BPM。"""
        frames = np.arange(20, dtype=np.float64)[::-1] * 20.0
        assert _refine_tempo_from_frames(frames, SR, HOP) is None

    def test_degenerate_inputs_do_not_raise(self):
        assert _refine_tempo_from_frames(np.array([]), SR, HOP) is None
        assert _refine_tempo_from_frames(np.zeros(20), SR, 0) is None
        assert _refine_tempo_from_frames(np.zeros(20), 0, HOP) is None

    def test_random_frames_are_refused(self):
        """不规则的拍点根本没有周期。

        三轮剔除后若仍无法让所有点落在容差内，就必须返回 None；如果真的收敛
        了，说明这批「随机」点碰巧等距，那也不是这条测试要抓的东西——所以这里
        直接构造一批间距差异极大的点，保证必然不收敛。
        """
        rng = np.random.default_rng(3)
        frames = np.cumsum(rng.uniform(1.0, 400.0, size=40))
        fit = _refine_tempo_from_frames(frames, SR, HOP)
        assert fit is None, fit

    def test_residual_is_reported(self):
        period = 60.0 * SR / (120.0 * HOP)
        frames = np.arange(40, dtype=np.float64) * period
        fit = _refine_tempo_from_frames(frames, SR, HOP)
        assert fit is not None
        assert fit["max_residual_ms"] == pytest.approx(0.0, abs=0.5)
        assert fit["beats_total"] == 40


# --------------------------------------------------------------------------
# 端到端：合成音频 → 分析 → 与真值比较
# --------------------------------------------------------------------------


class TestEndToEndTempoAccuracy:
    @pytest.mark.parametrize("bpm", [83.0, 90.0, 100.0, 110.0, 120.0])
    def test_detected_tempo_matches_synthesized(self, bpm: float, tmp_path: Path):
        """合成多少 BPM，就得报回多少 BPM。

        容差 0.2 BPM。精化之前 120 BPM 会报 117.45（差 2.55），这个断言会红。
        """
        path = synthesize_click_track(tmp_path / ("c%g.wav" % bpm), bpm=bpm,
                                      duration_sec=24.0, sr=SR)
        analysis = analyze_audio(path)
        assert analysis.beats.bpm == pytest.approx(bpm, abs=0.2), (
            bpm, analysis.beats.bpm, analysis.beats.tempo_diagnostics,
        )

    def test_librosa_value_is_preserved_for_comparison(self, tmp_path: Path):
        """原始 librosa 值要留在诊断里，方便排查「为什么和 librosa 对不上」。"""
        path = synthesize_click_track(tmp_path / "c120.wav", bpm=120.0,
                                      duration_sec=24.0, sr=SR)
        diag = analyze_audio(path).beats.tempo_diagnostics
        assert "librosa_bpm" in diag
        assert diag["librosa_bpm"] == pytest.approx(117.45, abs=0.5)
        assert diag["bpm"] == pytest.approx(120.0, abs=0.2)

    def test_fit_diagnostics_are_exposed(self, tmp_path: Path):
        path = synthesize_click_track(tmp_path / "c110.wav", bpm=110.0,
                                      duration_sec=24.0, sr=SR)
        fit = analyze_audio(path).beats.tempo_diagnostics.get("tempo_fit")
        assert isinstance(fit, dict), "精化结果应当出现在诊断里"
        assert fit["beats_used"] >= 6
        assert fit["max_residual_ms"] < 25.0, fit

    def test_drift_over_twenty_seconds_stays_small(self, tmp_path: Path):
        """整整 20 秒的曲子，最后一个拍点仍要贴着真值。

        117.45 vs 120 BPM 在 20 秒末尾累积约 120ms；精化后应当低于 30ms。
        """
        path = synthesize_click_track(tmp_path / "c120.wav", bpm=120.0,
                                      duration_sec=20.0, sr=SR)
        beats = analyze_audio(path).beats
        drift = beats.beat_drift
        assert drift["max_abs_deviation_ms"] < 30.0, drift
        assert abs(drift["drift_ms_per_min"]) < 60.0, drift

    def test_start_bpm_prior_still_wins_on_weak_rhythm(self, tmp_path: Path):
        """弱节拍曲目靠 start_bpm 先验定位，精化不能把它带跑。"""
        path = synthesize_click_track(tmp_path / "weak.wav", bpm=83.0,
                                      duration_sec=18.0, sr=SR)
        analysis = detect_beats(
            __import__("librosa").load(str(path), sr=SR, mono=True)[0],
            SR, hop_length=HOP, start_bpm=83.0,
        )
        assert analysis.bpm == pytest.approx(83.0, abs=1.0), analysis.tempo_diagnostics
        assert analysis.start_bpm == 83.0


class TestOctaveBoundaryNotBrokenByRefinement:
    def test_slightly_below_band_lower_edge_does_not_fold(self, tmp_path: Path):
        """回归：59.953 BPM 曾被折叠成 119.9。

        精化把一条真实 60 BPM 的脉冲轨从 60.093 拉到 59.953，而折叠带的下边界
        是硬性的 60.0，于是 identity 候选被判定「出界」、剩下唯一候选是翻倍的
        119.9。修复是给 identity 候选 1.5 BPM 的余量。

        用脉冲轨而不是 click 合成轨：后者的宽频能量会让 librosa 直接检出
        117 BPM，测不到这个边界。
        """
        path = _write_impulse_track(tmp_path / "p60.wav", 60.0)
        analysis = analyze_audio(path)
        assert analysis.beats.bpm == pytest.approx(60.0, abs=1.5), (
            analysis.beats.bpm, analysis.beats.tempo_diagnostics,
        )
        assert analysis.beats.tempo_diagnostics["fold_factor"] == 1.0, (
            "59.953 BPM 不该被折叠成 119.9", analysis.beats.tempo_diagnostics,
        )

    def test_out_of_band_raw_still_folds(self, tmp_path: Path):
        """真正的八度误检该折还是要折——余量只给 identity 候选。"""
        path = synthesize_click_track(tmp_path / "c161.wav", bpm=161.5,
                                      duration_sec=24.0, sr=SR)
        analysis = analyze_audio(path)
        assert 78.0 <= analysis.beats.bpm <= 84.0, analysis.beats.tempo_diagnostics
        assert analysis.beats.tempo_diagnostics["folded"] is True
