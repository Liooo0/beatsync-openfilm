"""Command line interface: analyze / synth / build / adapt / run / demo / validate."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from .audio import analyze_audio
from .demo import REFERENCE_OVERLAYS, REFERENCE_OVERLAYS_9X16, run_demo
from .errors import BeatsyncError
from .openfilm import (
    adapt_timeline,
    validate_openfilm_timeline,
    validate_overlays,
)
from .synth import synthesize_click_track
from .timeline import build_timeline, verify_timeline, write_json


def _load_json(path: Path) -> Dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError("文件不存在: %s" % p)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BeatsyncError("JSON 解析失败 %s: %s" % (p, exc)) from exc
    if not isinstance(data, dict):
        raise BeatsyncError("JSON 根节点必须是对象: %s" % p)
    return data


def _positive_fps(raw: str) -> float:
    """argparse 的类型转换器：接受 23.976 / 29.97 这类非整数帧率。

    整数写法（30）仍然可用，返回值统一是 float，内部计算精度不受影响。
    非正数或无法解析时由 argparse 报标准错误。
    """
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("帧率必须是数字: %r" % (raw,))
    if not (value > 0.0) or value != value or value in (float("inf"),):
        raise argparse.ArgumentTypeError("帧率必须为有限正数: %r" % (raw,))
    return value


def _add_build_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--bgm", required=True, type=Path, help="BGM 音频文件")
    parser.add_argument("--clips-dir", required=True, type=Path, help="视频素材目录")
    parser.add_argument("--out-dir", required=True, type=Path, help="输出目录")
    parser.add_argument("--target-sec", type=float, default=30.0, help="成片目标秒数")
    parser.add_argument("--fps", type=_positive_fps, default=30.0,
                        help="帧率，支持非整数如 23.976 / 29.97（默认 30）")
    parser.add_argument("--aspect", default="16:9", choices=["16:9", "9:16"])
    parser.add_argument("--width", type=int, default=None, help="画布宽（默认按 aspect）")
    parser.add_argument("--height", type=int, default=None, help="画布高（默认按 aspect）")
    parser.add_argument("--min-shot-sec", type=float, default=1.2)
    parser.add_argument("--max-shot-sec", type=float, default=5.0)
    parser.add_argument("--speed", type=float, default=1.0, help="素材播放倍速（默认 1.0）")
    parser.add_argument("--min-section-sec", type=float, default=2.0)
    parser.add_argument("--sr", type=int, default=22050, help="分析采样率")
    parser.add_argument("--hop-length", type=int, default=512)
    parser.add_argument("--start-bpm", type=float, default=None,
                        help="节拍检测的起始 BPM 先验（默认由 librosa 决定）")


def _add_overlay_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--overlay-template", type=Path, default=None,
                        help="现成 overlays.json，用于对齐 stage/safe_area/skin")
    parser.add_argument("--skin", default=None, choices=["vlog-clean", "douyin-punch", "tech-hud"])
    parser.add_argument("--title", default="节拍延时")
    parser.add_argument("--title-kicker", default=None)
    parser.add_argument("--title-subtitle", default=None)
    parser.add_argument("--ending-title", default="节拍收束")
    parser.add_argument("--ending-kicker", default=None)
    parser.add_argument("--ending-subtitle", default=None)
    parser.add_argument("--chapter", default=None)
    parser.add_argument("--chapter-note", default=None)
    parser.add_argument("--section-subtitles", action="store_true",
                        help="按能量分段生成字幕 cue（演示用）")
    parser.add_argument("--cues", type=Path, default=None,
                        help="自定义字幕 cue JSON 数组")


def _overlay_kwargs(args: argparse.Namespace) -> Dict[str, Any]:
    cues = None
    if args.cues is not None:
        p = Path(args.cues)
        if not p.is_file():
            raise FileNotFoundError("cue 文件不存在: %s" % p)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise BeatsyncError("cue JSON 解析失败: %s" % exc) from exc
        if not isinstance(data, list):
            raise BeatsyncError("--cues 必须是 JSON 数组")
        cues = data
    return {
        "skin": args.skin,
        "title": args.title,
        "title_kicker": args.title_kicker,
        "title_subtitle": args.title_subtitle,
        "ending_title": args.ending_title,
        "ending_kicker": args.ending_kicker,
        "ending_subtitle": args.ending_subtitle,
        "chapter": args.chapter,
        "chapter_note": args.chapter_note,
        "section_subtitles": args.section_subtitles,
        "cues": cues,
    }


def _print_timeline_summary(tl: Dict[str, Any], path: Path) -> None:
    verify = tl.get("verify") or {}
    print("[beatsync] timeline: %s" % path)
    print(
        "  bpm=%.3f sections=%d shots=%d total=%.3fs/%df on_beat=%d/%d verify=%s"
        % (
            float(tl["bgm"]["bpm"]),
            len(tl.get("sections") or []),
            len(tl.get("shots") or []),
            float(verify.get("total_sec") or 0.0),
            int(verify.get("total_f") or 0),
            int(verify.get("on_beat_shots") or 0),
            int(verify.get("shots") or 0),
            "ok" if verify.get("ok") else "FAILED",
        )
    )
    for error in (verify.get("errors") or [])[:8]:
        print("  ✗ %s" % error, file=sys.stderr)


def cmd_analyze(args: argparse.Namespace) -> int:
    analysis = analyze_audio(
        args.bgm,
        sr=args.sr,
        hop_length=args.hop_length,
        start_bpm=args.start_bpm,
    )
    summary = analysis.summary()
    if args.out is not None:
        write_json(args.out, summary)
    print(
        "[beatsync] %s duration=%.3fs bpm=%.3f beats=%d strong=%d peaks=%d valleys=%d"
        % (
            analysis.path,
            analysis.duration,
            analysis.beats.bpm,
            analysis.beats.beat_times.size,
            analysis.beats.strong_beat_times.size,
            len(analysis.peaks),
            len(analysis.valleys),
        )
    )
    print(
        "  tempo: raw=%.3f folded=%.3f factor=%.2f confidence=%.3f onset_alignment=%.3f"
        % (
            float(analysis.beats.raw_bpm or analysis.beats.bpm),
            float(analysis.beats.bpm),
            float(analysis.beats.fold_factor),
            float(analysis.beats.tempo_confidence),
            float(analysis.beats.onset_alignment),
        )
    )
    if args.out is not None:
        print("  analysis: %s" % args.out)
    return 0


def cmd_synth(args: argparse.Namespace) -> int:
    path = synthesize_click_track(
        args.out, bpm=args.bpm, duration_sec=args.duration, sr=args.sr, seed=args.seed
    )
    print("[beatsync] synthetic BGM: %s (%.1fs, %.1f BPM)" % (path, args.duration, args.bpm))
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    timeline = build_timeline(
        args.bgm,
        args.clips_dir,
        target_sec=args.target_sec,
        fps=args.fps,
        aspect=args.aspect,
        width=args.width,
        height=args.height,
        min_shot_sec=args.min_shot_sec,
        max_shot_sec=args.max_shot_sec,
        speed=args.speed,
        min_section_sec=args.min_section_sec,
        sr=args.sr,
        hop_length=args.hop_length,
        start_bpm=args.start_bpm,
    )
    path = write_json(Path(args.out_dir) / "timeline.json", timeline)
    _print_timeline_summary(timeline, path)
    return 0 if timeline["verify"]["ok"] else 1


def cmd_adapt(args: argparse.Namespace) -> int:
    timeline = _load_json(args.timeline)
    result = adapt_timeline(
        timeline,
        args.out_dir,
        template_path=args.overlay_template,
        **_overlay_kwargs(args),
    )
    ov = result["overlays"]
    print("[beatsync] openfilm_timeline: %s" % result["paths"]["openfilm_timeline"])
    print("[beatsync] overlays:          %s" % result["paths"]["overlays"])
    print(
        "  stage=%dx%d aspect=%s skin=%s duration=%.3fs title=[%.2f,%.2f] chapter=[%.2f,%.2f] ending=[%.2f,%.2f]"
        % (
            ov["stage"]["width"],
            ov["stage"]["height"],
            ov["aspect"],
            ov["skin"],
            ov["duration"],
            ov["slots"]["title_card"]["start"],
            ov["slots"]["title_card"]["end"],
            ov["slots"]["chapter_callout"]["start"],
            ov["slots"]["chapter_callout"]["end"],
            ov["slots"]["ending_card"]["start"],
            ov["slots"]["ending_card"]["end"],
        )
    )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    timeline = build_timeline(
        args.bgm,
        args.clips_dir,
        target_sec=args.target_sec,
        fps=args.fps,
        aspect=args.aspect,
        width=args.width,
        height=args.height,
        min_shot_sec=args.min_shot_sec,
        max_shot_sec=args.max_shot_sec,
        speed=args.speed,
        min_section_sec=args.min_section_sec,
        sr=args.sr,
        hop_length=args.hop_length,
        start_bpm=args.start_bpm,
    )
    stage_dir = Path(args.out_dir) / "timeline"
    timeline_path = write_json(stage_dir / "timeline.json", timeline)
    _print_timeline_summary(timeline, timeline_path)
    if not timeline["verify"]["ok"]:
        return 1
    result = adapt_timeline(
        timeline,
        Path(args.out_dir) / "openfilm",
        template_path=args.overlay_template,
        **_overlay_kwargs(args),
    )
    print("[beatsync] openfilm_timeline: %s" % result["paths"]["openfilm_timeline"])
    print("[beatsync] overlays:          %s" % result["paths"]["overlays"])
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    template = args.overlay_template
    if template is None:
        candidate = REFERENCE_OVERLAYS if args.aspect == "16:9" else REFERENCE_OVERLAYS_9X16
        if candidate.is_file():
            template = candidate
    result = run_demo(
        args.out_dir,
        bpm=args.bpm,
        duration_sec=args.duration,
        clips=args.clips,
        clip_sec=args.clip_sec,
        fps=args.fps,
        target_sec=args.target_sec,
        min_shot_sec=args.min_shot_sec,
        max_shot_sec=args.max_shot_sec,
        aspect=args.aspect,
        overlay_template=template,
    )
    print("[beatsync] demo ok: %s" % result["outputs"]["acceptance"])
    print(
        "  bpm=%.3f shots=%d sections=%d total=%.3fs on_beat=%d/%d stage=%dx%d"
        % (
            result["summary"]["bpm"],
            result["summary"]["shots"],
            result["summary"]["sections"],
            result["summary"]["total_sec"],
            result["summary"]["on_beat_shots"],
            result["summary"]["shots"],
            result["summary"]["stage"]["width"],
            result["summary"]["stage"]["height"],
        )
    )
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    total_errors = 0
    if args.timeline is not None:
        errors = verify_timeline(_load_json(args.timeline))
        total_errors += len(errors)
        print("[beatsync] timeline %s: %s" % (args.timeline, "ok" if not errors else "FAILED"))
        for error in errors:
            print("  ✗ %s" % error, file=sys.stderr)
    if args.openfilm is not None:
        errors = validate_openfilm_timeline(_load_json(args.openfilm))
        total_errors += len(errors)
        print("[beatsync] openfilm_timeline %s: %s" % (args.openfilm, "ok" if not errors else "FAILED"))
        for error in errors:
            print("  ✗ %s" % error, file=sys.stderr)
    if args.overlays is not None:
        errors = validate_overlays(_load_json(args.overlays))
        total_errors += len(errors)
        print("[beatsync] overlays %s: %s" % (args.overlays, "ok" if not errors else "FAILED"))
        for error in errors:
            print("  ✗ %s" % error, file=sys.stderr)
    if not any((args.timeline, args.openfilm, args.overlays)):
        raise BeatsyncError("至少提供一个 --timeline/--openfilm/--overlays")
    return 1 if total_errors else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="beatsync-openfilm",
        description="BGM 节拍/能量同步的延时摄影剪辑引擎（OpenFilm 适配）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("analyze", help="分析 BGM 能量/节拍/峰谷")
    p.add_argument("--bgm", required=True, type=Path)
    p.add_argument("--out", type=Path, default=None)
    p.add_argument("--sr", type=int, default=22050)
    p.add_argument("--hop-length", type=int, default=512)
    p.add_argument("--start-bpm", type=float, default=None,
                   help="节拍检测的起始 BPM 先验（默认由 librosa 决定）")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("synth", help="合成测试 BGM（纯代码）")
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--bpm", type=float, default=120.0)
    p.add_argument("--duration", type=float, default=24.0)
    p.add_argument("--sr", type=int, default=22050)
    p.add_argument("--seed", type=int, default=7)
    p.set_defaults(func=cmd_synth)

    p = sub.add_parser("build", help="分析 + 分段 + 生成内部 timeline.json")
    _add_build_args(p)
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("adapt", help="把 timeline.json 转成 OpenFilm 两件套")
    p.add_argument("--timeline", required=True, type=Path)
    p.add_argument("--out-dir", required=True, type=Path)
    _add_overlay_args(p)
    p.set_defaults(func=cmd_adapt)

    p = sub.add_parser("run", help="build + adapt 一次完成")
    _add_build_args(p)
    _add_overlay_args(p)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("demo", help="合成音频/视频并跑完整干跑验收")
    p.add_argument("--out-dir", required=True, type=Path)
    p.add_argument("--bpm", type=float, default=120.0)
    p.add_argument("--duration", type=float, default=24.0)
    p.add_argument("--clips", type=int, default=4)
    p.add_argument("--clip-sec", type=float, default=6.0)
    p.add_argument("--fps", type=_positive_fps, default=30.0,
                   help="帧率，支持非整数如 23.976 / 29.97（默认 30）")
    p.add_argument("--target-sec", type=float, default=22.0)
    p.add_argument("--min-shot-sec", type=float, default=1.2)
    p.add_argument("--max-shot-sec", type=float, default=4.0)
    p.add_argument("--aspect", default="16:9", choices=["16:9", "9:16"])
    p.add_argument("--overlay-template", type=Path, default=None)
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("validate", help="校验 timeline/OpenFilm/overlays 契约")
    p.add_argument("--timeline", type=Path, default=None)
    p.add_argument("--openfilm", type=Path, default=None)
    p.add_argument("--overlays", type=Path, default=None)
    p.set_defaults(func=cmd_validate)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (BeatsyncError, FileNotFoundError, OSError) as exc:
        print("[beatsync] 错误: %s" % exc, file=sys.stderr)
        return 2
