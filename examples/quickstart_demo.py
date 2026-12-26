#!/usr/bin/env python3
"""一键演示：30 秒内跑出可肉眼验证的成片结构。

克隆仓库后直接跑：

    python examples/quickstart_demo.py

它会做四件事，全部在临时目录里完成，不写入仓库：

1. 用 numpy 合成一条 120 BPM 的测试 BGM（纯程序生成，无版权素材）
2. 用 ffmpeg testsrc2 合成几段测试视频
3. 跑完整的 analyze → build → adapt → validate 链路
4. 打印一份人能看懂的校验摘要：切点在哪、是不是踩在拍上、三份契约是否都通过

产物默认写到 /tmp/beatsync-quickstart，可以用 --keep 保留下来自己看。

这个脚本同时被 tests/test_quickstart_demo.py 调用验证，
所以它既是给陌生人的入口，也是 CI 里的端到端检查。
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

# 允许从仓库根目录直接运行（未安装时）
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from beatsync_openfilm.errors import BeatsyncError  # noqa: E402
from beatsync_openfilm.openfilm import (  # noqa: E402
    adapt_timeline,
    validate_openfilm_timeline,
    validate_overlays,
)
from beatsync_openfilm.synth import (  # noqa: E402
    synthesize_click_track,
    synthesize_test_video,
)
from beatsync_openfilm.timeline import build_timeline, verify_timeline  # noqa: E402

BPM = 120.0
CLIP_SECONDS = 8.0
CLIP_COUNT = 4
TARGET_SEC = 12.0


def _hr(char: str = "─", width: int = 62) -> str:
    return char * width


def _print_header() -> None:
    print(_hr("═"))
    print("  beatsync-openfilm · 一键演示")
    print("  全部素材由程序合成，零版权、零外网、零额外依赖")
    print(_hr("═"))
    print()


def _synthesize_media(root: Path) -> tuple[Path, Path]:
    """造出 BGM 与素材，返回 (bgm_path, clips_dir)。"""
    print("[1/4] 合成测试素材")
    bgm = root / "bgm_120bpm.wav"
    synthesize_click_track(bgm, bpm=BPM, duration_sec=20.0, sr=22050)
    print(f"      BGM   {bgm.name}  {BPM:.0f} BPM / 20.0s / 22050 Hz")

    clips_dir = root / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    for i in range(CLIP_COUNT):
        synthesize_test_video(
            clips_dir / f"clip_{i:02d}.mp4",
            seconds=CLIP_SECONDS, width=1920, height=1080, fps=30, index=i,
        )
    print(f"      素材  {CLIP_COUNT} 段 × {CLIP_SECONDS:.0f}s / 1920×1080 / 30fps")
    print()
    return bgm, clips_dir


def _build(bgm: Path, clips_dir: Path, out_dir: Path) -> Dict[str, Any]:
    print("[2/4] 分析 BGM 并规划镜头")
    timeline = build_timeline(
        bgm, clips_dir,
        target_sec=TARGET_SEC,
        fps=30,
        aspect="16:9",
        min_shot_sec=1.0,
        max_shot_sec=4.0,
        min_section_sec=2.0,
    )
    errors = verify_timeline(timeline)
    if errors:
        raise BeatsyncError("内部时间线不合法: %s" % "; ".join(errors[:3]))
    bgm_info = timeline.get("bgm") or {}
    print(f"      检出 BPM  {float(bgm_info.get('bpm') or 0.0):.1f}")
    print(f"      节拍数    {len(bgm_info.get('beat_times') or [])}")
    print(f"      置信度    {float(bgm_info.get('tempo_confidence') or 0.0):.2f}")
    print()
    return timeline


def _adapt(timeline: Dict[str, Any], out_dir: Path) -> Dict[str, Any]:
    print("[3/4] 生成 OpenFilm 契约")
    result = adapt_timeline(timeline, out_dir)
    paths = result["paths"]
    for label, key in (("openfilm_timeline", "openfilm_timeline"),
                       ("overlays", "overlays")):
        p = paths.get(key)
        if p:
            print(f"      {label:18s} {Path(p).name}")
    print()
    return result


def _summarize(timeline: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
    """打印人能看懂的校验摘要，返回结构化结果供测试断言。"""
    print("[4/4] 校验摘要")
    shots: List[Dict[str, Any]] = timeline.get("shots") or []
    bgm_info = timeline.get("bgm") or {}
    beat_times: List[float] = list(bgm_info.get("beat_times") or [])
    fps = float(timeline["project"].get("fps_exact") or timeline["project"]["fps"])

    print()
    print("      切点（秒 → 帧）")
    on_beat = 0
    for i, shot in enumerate(shots):
        start_f = int(shot.get("tl_at_f", shot.get("tl_in_f", 0)))
        end_f = int(shot.get("tl_out_f", 0))
        start_s = start_f / fps
        end_s = end_f / fps
        # 距最近拍点多少秒
        nearest = min((abs(start_s - b) for b in beat_times), default=None)
        mark = ""
        if nearest is not None:
            if nearest <= 0.05:
                mark = "  ← 踩在拍上"
                on_beat += 1
            elif nearest <= 0.10:
                mark = f"  (距最近拍 {nearest*1000:.0f}ms)"
        print(f"        #{i+1}  {start_s:6.2f}s → {end_s:6.2f}s   "
              f"[{start_f:4d} → {end_f:4d} 帧]{mark}")

    print()
    total_f = int(shots[-1]["tl_out_f"]) if shots else 0
    print(f"      成片时长    {total_f} 帧 / {total_f / fps:.3f}s @ {fps:g}fps")
    print(f"      镜头数      {len(shots)}")
    print(f"      踩拍切点    {on_beat}/{len(shots)}")

    # 契约三连
    print()
    paths = result["paths"]
    of = json.loads(Path(paths["openfilm_timeline"]).read_text(encoding="utf-8"))
    ov = json.loads(Path(paths["overlays"]).read_text(encoding="utf-8"))
    of_errors = validate_openfilm_timeline(of)
    ov_errors = validate_overlays(ov)
    print(f"      openfilm_timeline  {'✅ 通过' if not of_errors else '❌ ' + str(of_errors[:2])}")
    print(f"      overlays           {'✅ 通过' if not ov_errors else '❌ ' + str(ov_errors[:2])}")
    print("      内部 timeline      ✅ 通过（已在规划阶段校验）")

    print()
    print(_hr("═"))
    print(f"  完成。产物在 {Path(paths['openfilm_timeline']).parent}")
    print(_hr("═"))

    return {
        "shots": len(shots),
        "total_frames": total_f,
        "fps": fps,
        "on_beat": on_beat,
        "bpm": float(bgm_info.get("bpm") or 0.0),
        "beats": len(beat_times),
        "openfilm_ok": not of_errors,
        "overlays_ok": not ov_errors,
        "paths": paths,
    }


def run(out_root: Optional[Path] = None, keep: bool = False) -> Dict[str, Any]:
    """完整跑一遍，返回摘要字典。测试直接调用这个函数。"""
    tmp_ctx = None
    if out_root is None:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="beatsync-quickstart-")
        root = Path(tmp_ctx.name)
    else:
        root = Path(out_root)
        root.mkdir(parents=True, exist_ok=True)

    try:
        _print_header()
        bgm, clips_dir = _synthesize_media(root)
        out_dir = root / "output"
        timeline = _build(bgm, clips_dir, out_dir)
        result = _adapt(timeline, out_dir)
        summary = _summarize(timeline, result)
        summary["root"] = str(root)
        if keep:
            print(f"\n  已保留产物：{root}")
            print("  （不指定 --keep 时会用临时目录并在结束后删除）")
        return summary
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="beatsync-openfilm 一键演示：合成素材 → 规划 → 生成契约 → 校验",
    )
    parser.add_argument("--out", type=Path, default=None,
                        help="产物输出目录（默认用临时目录，跑完删除）")
    parser.add_argument("--keep", action="store_true",
                        help="保留产物（配合 --out 使用）")
    args = parser.parse_args(argv)

    try:
        summary = run(out_root=args.out, keep=args.keep)
    except BeatsyncError as exc:
        print(f"\n  ❌ 演示失败：{exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"\n  ❌ 缺少外部程序：{exc}", file=sys.stderr)
        print("     这个演示需要 ffmpeg（合成测试视频）。", file=sys.stderr)
        print("     macOS: brew install ffmpeg  /  Ubuntu: sudo apt install ffmpeg",
              file=sys.stderr)
        return 2

    if not summary["openfilm_ok"] or not summary["overlays_ok"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
