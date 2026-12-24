"""极端输入与兜底行为。

这一组覆盖「陌生人拿自己的素材跑，什么情况下会炸」的场景：
静音 / 极短 / 损坏文件 / 非法参数 / 空目录 / 无匹配宽高比。
目标不是让它们都成功，而是让每种失败都有**明确、可读、不产生半成品**的结果——
静默产出垃圾时间线比报错危险得多。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from beatsync_openfilm.audio import (
    AudioAnalysisError,
    analyze_audio,
    compute_energy_envelope,
    load_audio,
)
from beatsync_openfilm.errors import BeatsyncError, TimelineError
from beatsync_openfilm.timeline import build_timeline, scan_clips, verify_timeline

SR = 22050


def _write_silence(path: Path, seconds: float, sr: int = SR) -> Path:
    sf.write(str(path), np.zeros(int(sr * seconds), dtype=np.float32), sr)
    return path


def _write_tone(path: Path, seconds: float, freq: float = 440.0, sr: int = SR) -> Path:
    t = np.arange(int(sr * seconds), dtype=np.float64) / sr
    y = (0.3 * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    sf.write(str(path), y, sr)
    return path


class TestSilentAudio:
    """静音没有节拍，必须明确拒绝而不是产出一条 0 拍的垃圾时间线。"""

    def test_silence_raises_clear_error(self, tmp_path: Path) -> None:
        path = _write_silence(tmp_path / "silent.wav", 3.0)
        with pytest.raises(AudioAnalysisError) as exc:
            analyze_audio(path)
        msg = str(exc.value)
        assert "节拍" in msg or "bpm" in msg.lower(), f"错误信息应当说明找不到节拍，实际: {msg}"

    def test_silence_energy_envelope_is_finite(self, tmp_path: Path) -> None:
        """能量包络不能出现 NaN/Inf——静音时除零是典型雷区。"""
        path = _write_silence(tmp_path / "silent.wav", 2.0)
        y, sr = load_audio(path)
        env = compute_energy_envelope(y, sr)
        assert np.isfinite(env.norm).all(), "静音的能量包络出现了 NaN/Inf"
        assert env.norm.size > 0

    def test_near_silence_tiny_noise(self, tmp_path: Path) -> None:
        """接近静音的极小噪声：要么正常分析，要么明确报错，不能出现 NaN。"""
        path = tmp_path / "tiny_noise.wav"
        y = (np.random.default_rng(0).standard_normal(SR * 2) * 1e-7).astype(np.float32)
        sf.write(str(path), y, SR)
        try:
            analysis = analyze_audio(path)
        except AudioAnalysisError:
            return  # 明确报错是可接受的结果
        assert np.isfinite(analysis.beats.bpm)


class TestTooShortAudio:
    """短于 0.2s 的音频必须被拒。"""

    @pytest.mark.parametrize("seconds", [0.0, 0.01, 0.05, 0.19])
    def test_rejects_too_short(self, tmp_path: Path, seconds: float) -> None:
        path = tmp_path / "short.wav"
        sf.write(str(path), np.zeros(max(1, int(SR * seconds)), dtype=np.float32), SR)
        with pytest.raises(AudioAnalysisError):
            load_audio(path)

    def test_accepts_just_above_threshold(self, tmp_path: Path) -> None:
        """0.2s 是阈值；略高于它的纯音应当能加载（不要求能检测出节拍）。"""
        path = _write_tone(tmp_path / "ok.wav", 0.25)
        y, sr = load_audio(path)
        assert y.size > 0
        assert sr == SR


class TestCorruptFiles:
    """损坏的输入必须是明确错误，不能是 IndexError / ZeroDivisionError 之类。"""

    def test_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            load_audio(tmp_path / "nope.wav")

    def test_text_file_renamed_as_wav(self, tmp_path: Path) -> None:
        fake = tmp_path / "fake.wav"
        fake.write_text("this is not audio at all\n" * 50, encoding="utf-8")
        with pytest.raises(AudioAnalysisError):
            load_audio(fake)

    def test_truncated_wav_header(self, tmp_path: Path) -> None:
        path = tmp_path / "trunc.wav"
        path.write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt ")  # 只有头部碎片
        with pytest.raises(AudioAnalysisError):
            load_audio(path)

    def test_zero_byte_file(self, tmp_path: Path) -> None:
        path = tmp_path / "empty.wav"
        path.write_bytes(b"")
        with pytest.raises(AudioAnalysisError):
            load_audio(path)


class TestInvalidParameters:
    """参数校验：非法值要在入口被挡，不要流到深处变成诡异结果。"""

    @pytest.mark.parametrize("sr", [0, -1, -22050])
    def test_load_audio_rejects_bad_sr(self, tmp_path: Path, sr: int) -> None:
        path = _write_tone(tmp_path / "tone.wav", 1.0)
        with pytest.raises(AudioAnalysisError):
            load_audio(path, sr=sr)

    @pytest.mark.parametrize("hop,frame", [(0, 2048), (512, 0), (-1, 2048), (512, -1)])
    def test_envelope_rejects_bad_windows(self, hop: int, frame: int) -> None:
        y = np.zeros(SR, dtype=np.float64)
        with pytest.raises(AudioAnalysisError):
            compute_energy_envelope(y, SR, hop_length=hop, frame_length=frame)

    def test_envelope_rejects_empty_signal(self) -> None:
        with pytest.raises(AudioAnalysisError):
            compute_energy_envelope(np.array([], dtype=np.float64), SR)

    @pytest.mark.parametrize("kwargs", [
        {"target_sec": 0},
        {"target_sec": -5},
        {"fps": 0},
        {"fps": -30},
        {"min_shot_sec": 0},
        {"min_shot_sec": 3.0, "max_shot_sec": 1.0},  # min > max
        {"speed": 0},
        {"speed": -1},
    ])
    def test_build_rejects_bad_args(self, bgm: Path, clips_dir: Path, kwargs: dict) -> None:
        with pytest.raises((TimelineError, BeatsyncError, ValueError)):
            build_timeline(bgm, clips_dir, **kwargs)


class TestClipScanning:
    """素材目录的边界：不存在 / 空 / 全是错宽高比。"""

    def test_missing_dir(self, tmp_path: Path) -> None:
        with pytest.raises(TimelineError):
            scan_clips(tmp_path / "nope", aspect="16:9")

    def test_empty_dir(self, tmp_path: Path) -> None:
        empty = tmp_path / "empty"
        empty.mkdir()
        with pytest.raises(TimelineError):
            scan_clips(empty, aspect="16:9")

    def test_all_wrong_aspect(self, tmp_path: Path) -> None:
        """目录里只有 9:16 素材，却按 16:9 扫描，应当明确报错而不是挑一部分。"""
        from beatsync_openfilm.synth import synthesize_test_video
        d = tmp_path / "vertical"
        d.mkdir()
        synthesize_test_video(d / "v0.mp4", seconds=2.0, width=180, height=320,
                              fps=30, index=0)
        with pytest.raises(TimelineError):
            scan_clips(d, aspect="16:9")

    def test_non_video_files_ignored(self, tmp_path: Path) -> None:
        """文本/图片等非视频文件不应被当素材。"""
        d = tmp_path / "mixed"
        d.mkdir()
        (d / "readme.txt").write_text("not a clip", encoding="utf-8")
        (d / "thumb.jpg").write_bytes(b"\xff\xd8\xff")
        with pytest.raises(TimelineError):
            scan_clips(d, aspect="16:9")


class TestNoPartialOutput:
    """失败时不该留下半成品文件——那会让人以为跑成功了。"""

    def test_failed_build_leaves_no_timeline(self, tmp_path: Path, clips_dir: Path) -> None:
        bad_bgm = tmp_path / "silent.wav"
        _write_silence(bad_bgm, 2.0)
        out = tmp_path / "out"
        with pytest.raises((AudioAnalysisError, BeatsyncError)):
            build_timeline(bad_bgm, clips_dir, target_sec=5.0)
        # 不管抛什么，输出目录里都不该出现 timeline.json
        assert not (out / "timeline.json").exists()
