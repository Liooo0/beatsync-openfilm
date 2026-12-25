"""Shot planning and the internal frame-exact timeline contract."""
from __future__ import annotations

import json
import math
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .audio import AudioAnalysis, analyze_audio
from .errors import TimelineError
from .segment import Section, build_sections, section_at, sections_as_dicts

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}
BEAT_TOL_FRAMES = 0.5


@dataclass
class ClipMeta:
    path: str
    name: str
    duration: float
    duration_f: int
    width: int
    height: int
    rotation: int
    display_w: int
    display_h: int
    orientation: str

    def as_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "name": self.name,
            "duration_sec": round(float(self.duration), 4),
            "duration_f": int(self.duration_f),
            "width": int(self.width),
            "height": int(self.height),
            "rotation": int(self.rotation),
            "display_w": int(self.display_w),
            "display_h": int(self.display_h),
            "orientation": self.orientation,
        }


def probe_clip(path: Path, fps: int = 30) -> ClipMeta:
    """Read display dimensions/duration through ffprobe (read-only)."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError("素材不存在: %s" % p)
    if fps <= 0:
        raise TimelineError("fps 必须为正数")
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,duration,rotation",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(p),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise TimelineError(
            "ffprobe 失败: %s\n%s" % (p, (proc.stderr or "").strip()[:300])
        )
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise TimelineError("ffprobe 输出不是 JSON: %s" % p) from exc
    streams = data.get("streams") or []
    if not streams:
        raise TimelineError("无视频流: %s" % p)
    stream = streams[0]
    try:
        width = int(stream["width"])
        height = int(stream["height"])
    except (KeyError, TypeError, ValueError) as exc:
        raise TimelineError("ffprobe 缺少宽高: %s" % p) from exc
    raw_duration = stream.get("duration") or (data.get("format") or {}).get("duration") or 0
    try:
        duration = float(raw_duration)
    except (TypeError, ValueError):
        duration = 0.0
    if not math.isfinite(duration) or duration <= 0:
        raise TimelineError("无法读取素材时长: %s" % p)
    try:
        rotation = int(float(stream.get("rotation") or 0)) % 360
    except (TypeError, ValueError):
        rotation = 0
    display_w, display_h = (height, width) if rotation in (90, 270) else (width, height)
    orientation = "portrait" if display_h > display_w else "landscape"
    duration_f = max(1, int(round(duration * fps)))
    return ClipMeta(
        path=str(p),
        name=p.name,
        duration=duration,
        duration_f=duration_f,
        width=width,
        height=height,
        rotation=rotation,
        display_w=display_w,
        display_h=display_h,
        orientation=orientation,
    )


def scan_clips(
    clips_dir: Path, aspect: str = "16:9", fps: int = 30
) -> Tuple[List[ClipMeta], List[ClipMeta], List[str]]:
    """Scan a directory, probe every clip, keep only matching orientation."""
    directory = Path(clips_dir)
    if not directory.is_dir():
        raise TimelineError("素材目录不存在: %s" % directory)
    paths = sorted(
        p for p in directory.iterdir() if p.suffix.lower() in VIDEO_EXTS and p.is_file()
    )
    if not paths:
        raise TimelineError("素材目录没有视频文件: %s" % directory)
    all_meta = [probe_clip(p, fps=fps) for p in paths]
    wanted = "portrait" if aspect == "9:16" else "landscape"
    matching = [c for c in all_meta if c.orientation == wanted]
    dropped = [c.path for c in all_meta if c.orientation != wanted]
    if not matching:
        raise TimelineError(
            "没有 %s 方向素材（探测 %d 条，全部被过滤）" % (wanted, len(all_meta))
        )
    return matching, all_meta, dropped


def _desired_seconds(level: str, min_shot_sec: float, max_shot_sec: float) -> float:
    span = max(0.001, float(max_shot_sec) - float(min_shot_sec))
    if level == "low":
        return min_shot_sec + span * 0.85
    if level == "high":
        return min_shot_sec + span * 0.15
    return min_shot_sec + span * 0.50


def _find_path(
    nodes: Sequence[int],
    total_f: int,
    min_f: int,
    max_f: int,
    final_min_f: int,
    level_at_frame: Callable[[int], str],
    desired_frames: Callable[[str], int],
    strong_frames: set,
    fps: int,
    final_max_f: Optional[int] = None,
) -> Optional[List[int]]:
    inf = float("inf")
    dp: Dict[int, float] = {0: 0.0}
    prev: Dict[int, int] = {}
    final_max = max_f if final_max_f is None else max(max_f, int(final_max_f))

    for j_idx in range(1, len(nodes)):
        j = int(nodes[j_idx])
        is_final = j == total_f
        for i in nodes[:j_idx]:
            if i not in dp:
                continue
            dur = j - i
            required_min = final_min_f if is_final else min_f
            if dur < required_min:
                continue
            if dur > (final_max if is_final else max_f):
                continue
            level = level_at_frame(i)
            desired = max(1, desired_frames(level))
            error = (dur - desired) / float(desired)
            cost = error * error
            if level == "high" and j in strong_frames:
                cost *= 0.82
            candidate = dp[i] + cost
            if candidate < dp.get(j, inf):
                dp[j] = candidate
                prev[j] = i

    if total_f not in dp:
        return None
    path = [total_f]
    while path[-1] != 0:
        path.append(prev[path[-1]])
    return list(reversed(path))


def _cut_path(
    total_f: int,
    beat_frames: Sequence[int],
    fps: int,
    sections: Sequence[Section],
    min_f: int,
    max_f: int,
    strong_frames: set,
) -> List[int]:
    if total_f < 1:
        raise TimelineError("目标时长至少 1 帧")
    if total_f < min_f:
        return [0, total_f]
    nodes = sorted(
        {0, total_f}
        | {
            int(b)
            for b in beat_frames
            if int(min_f) <= int(b) <= int(total_f - min_f)
        }
    )

    def level_at_frame(frame: int) -> str:
        return section_at(sections, float(frame) / float(fps)).level

    def desired_fn(level: str) -> int:
        return int(round(_desired_seconds(level, min_f / fps, max_f / fps) * fps))

    for final_min in (min_f, 1):
        path = _find_path(
            nodes, total_f, min_f, max_f, final_min,
            level_at_frame, desired_fn, strong_frames, fps,
        )
        if path:
            return path
    path = _find_path(
        nodes, total_f, min_f, max_f, 1,
        level_at_frame, desired_fn, strong_frames, fps, final_max_f=total_f,
    )
    if path:
        return path
    # Last resort: one shot that ends exactly at the target.  It is the only
    # shot, so the "cut on beat" invariant has no interior cut to enforce.
    return [0, total_f]


def _assign_sources(
    cuts: Sequence[int],
    clips: Sequence[ClipMeta],
    fps: int,
    speed: float,
) -> List[Dict[str, Any]]:
    if not clips:
        raise TimelineError("没有可用素材")
    if speed <= 0 or not math.isfinite(speed):
        raise TimelineError("speed 必须为正数")
    used: Dict[str, int] = {c.path: 0 for c in clips}
    cursor = 0
    assigned: List[Dict[str, Any]] = []
    for a, b in zip(cuts, cuts[1:]):
        dur_f = int(b - a)
        if dur_f < 1:
            raise TimelineError("出现零时长镜头")
        need = max(1, int(round(dur_f * float(speed))))
        chosen: Optional[ClipMeta] = None
        chosen_index = 0
        for offset in range(len(clips)):
            idx = (cursor + offset) % len(clips)
            c = clips[idx]
            start = used.get(c.path, 0)
            if start + need <= c.duration_f:
                chosen, chosen_index = c, idx
                break
        if chosen is None:
            # Source pools are finite; wrap only after a complete pass.
            for idx, c in enumerate(clips):
                if need <= c.duration_f:
                    chosen, chosen_index = c, idx
                    used[c.path] = 0
                    break
        if chosen is None:
            raise TimelineError(
                "没有素材能容纳 %.3fs 镜头（speed=%.2f 需要 %d 帧）；"
                "请降低 --max-shot-sec 或使用更长的素材"
                % (dur_f / fps, speed, need)
            )
        start = int(used.get(chosen.path, 0))
        used[chosen.path] = start + need
        cursor = (chosen_index + 1) % len(clips)
        assigned.append(
            {
                "src": chosen.path,
                "name": chosen.name,
                "src_in_f": start,
                "src_out_f": start + need,
                "src_duration_f": chosen.duration_f,
                "speed": float(speed),
            }
        )
    return assigned


def plan_shots(
    analysis: AudioAnalysis,
    sections: Sequence[Section],
    clips: Sequence[ClipMeta],
    target_sec: float,
    fps: int = 30,
    min_shot_sec: float = 1.2,
    max_shot_sec: float = 5.0,
    speed: float = 1.0,
) -> List[Dict[str, Any]]:
    """Choose beat-aligned cuts with energy-dependent shot lengths."""
    if fps <= 0:
        raise TimelineError("fps 必须为正数")
    if target_sec <= 0:
        raise TimelineError("target_sec 必须为正数")
    if not (0 < min_shot_sec <= max_shot_sec):
        raise TimelineError("需要 0 < min_shot_sec <= max_shot_sec")
    total_f = min(
        int(round(float(target_sec) * fps)),
        int(round(float(analysis.duration) * fps)),
    )
    if total_f < 1:
        raise TimelineError("目标时长不足 1 帧")
    min_f = max(1, int(round(float(min_shot_sec) * fps)))
    max_f = max(min_f, int(round(float(max_shot_sec) * fps)))

    beat_frames = sorted(
        {
            int(round(float(t) * fps))
            for t in analysis.beats.beat_times
            if 0 < float(t) < total_f / float(fps)
        }
    )
    strong_frames = {
        int(round(float(t) * fps))
        for t in analysis.beats.strong_beat_times
        if 0 < float(t) < total_f / float(fps)
    }
    cuts = _cut_path(total_f, beat_frames, fps, sections, min_f, max_f, strong_frames)
    sources = _assign_sources(cuts, clips, fps, speed)

    beat_times = np.asarray(analysis.beats.beat_times, dtype=np.float64)
    shots: List[Dict[str, Any]] = []
    for i, ((a, b), source) in enumerate(zip(zip(cuts, cuts[1:]), sources)):
        is_last = i == len(sources) - 1
        section = section_at(sections, float(a) / fps)
        aligned = False
        nearest_beat: Optional[float] = None
        if beat_times.size:
            arr = np.asarray([int(round(float(t) * fps)) for t in beat_times], dtype=int)
            nearest_idx = int(np.argmin(np.abs(arr - int(b))))
            aligned = abs(int(arr[nearest_idx]) - int(b)) <= BEAT_TOL_FRAMES
            nearest_beat = float(beat_times[nearest_idx])
        shot = {
            "id": "s%04d" % (i + 1),
            "src": source["src"],
            "name": source["name"],
            "src_in_f": int(source["src_in_f"]),
            "src_out_f": int(source["src_out_f"]),
            "src_duration_f": int(source["src_duration_f"]),
            "tl_at_f": int(a),
            "tl_out_f": int(b),
            "speed": float(speed),
            "section_index": int(section.index),
            "section_level": section.level,
            "cut_beat_sec": round(nearest_beat, 4) if nearest_beat is not None else None,
            "beat_aligned": bool(aligned),
            "tail_trim": bool(is_last and not aligned),
            "energy": round(float(analysis.energy.value_at((float(a) + float(b)) / (2.0 * fps))), 6),
            "duration_sec": round(float(b - a) / fps, 4),
        }
        shots.append(shot)
    return shots


def verify_timeline(timeline: Dict[str, Any]) -> List[str]:
    """Return contract violations for an internal timeline; empty means OK."""
    errors: List[str] = []
    try:
        project = timeline["project"]
        # 优先用 fps_exact（非整数帧率），缺失时回退整数 fps（兼容旧产物）
        exact = project.get("fps_exact")
        if isinstance(exact, (int, float)) and not isinstance(exact, bool) and float(exact) > 0:
            fps = float(exact)
        else:
            fps = int(project["fps"])
        target_sec = float(project["target_sec"])
        shots = timeline.get("shots") or []
    except (KeyError, TypeError, ValueError) as exc:
        return ["timeline 缺少必要字段: %s" % exc]
    if fps <= 0:
        return ["project.fps 必须为正数"]
    if target_sec <= 0:
        errors.append("project.target_sec 必须为正数")
    if not shots:
        return ["shots 为空"]

    total_f = int(round(target_sec * fps))
    if int(shots[0]["tl_at_f"]) != 0:
        errors.append("首条镜头不是从 0 开始")
    previous_out = 0
    for i, shot in enumerate(shots):
        try:
            a = int(shot["tl_at_f"])
            b = int(shot["tl_out_f"])
            src_in = int(shot["src_in_f"])
            src_out = int(shot["src_out_f"])
            src_duration = int(shot["src_duration_f"])
            speed = float(shot.get("speed", 1.0))
        except (KeyError, TypeError, ValueError) as exc:
            errors.append("镜头 %s 字段非法: %s" % (shot.get("id", i), exc))
            continue
        if a != previous_out:
            errors.append("%s 与上一条不连续（%d != %d）" % (shot.get("id"), a, previous_out))
        if b <= a:
            errors.append("%s 时长非正" % shot.get("id"))
        if src_in < 0 or src_out <= src_in:
            errors.append("%s 素材区间非法" % shot.get("id"))
        if src_out > src_duration:
            errors.append("%s 素材出点越界（%d > %d）" % (shot.get("id"), src_out, src_duration))
        if speed <= 0:
            errors.append("%s speed 非正" % shot.get("id"))
        if shot.get("section_level") not in ("low", "mid", "high"):
            errors.append("%s section_level 非法" % shot.get("id"))
        is_last = i == len(shots) - 1
        if not is_last:
            dur_f = b - a
            if dur_f < int(round(float(timeline.get("planning", {}).get("min_shot_sec", 1.2)) * fps)) - 1:
                errors.append("%s 短于最小镜长" % shot.get("id"))
            if dur_f > int(round(float(timeline.get("planning", {}).get("max_shot_sec", 5.0)) * fps)) + 1:
                errors.append("%s 超过最大镜长" % shot.get("id"))
            if not shot.get("beat_aligned"):
                errors.append("%s 非末条切点未对齐节拍" % shot.get("id"))
        previous_out = b
    if previous_out > total_f:
        errors.append("总时长越界目标（%d > %d）" % (previous_out, total_f))
    if abs(previous_out - total_f) > 1:
        errors.append("最后一条未收在目标终点（%d != %d）" % (previous_out, total_f))

    sections = timeline.get("sections") or []
    if sections:
        if abs(float(sections[0]["start_sec"])) > 1e-6:
            errors.append("能量分段未从 0 开始")
        for a, b in zip(sections, sections[1:]):
            if abs(float(a["end_sec"]) - float(b["start_sec"])) > 1e-6:
                errors.append("能量分段不连续")
    return errors


def build_timeline(
    bgm: Path,
    clips_dir: Path,
    target_sec: float = 30.0,
    fps: int = 30,
    aspect: str = "16:9",
    width: Optional[int] = None,
    height: Optional[int] = None,
    min_shot_sec: float = 1.2,
    max_shot_sec: float = 5.0,
    speed: float = 1.0,
    min_section_sec: float = 2.0,
    sr: int = 22050,
    hop_length: int = 512,
    start_bpm: Optional[float] = None,
) -> Dict[str, Any]:
    """Analyze audio, scan clips, plan shots and return the internal timeline."""
    if aspect not in ("16:9", "9:16"):
        raise TimelineError("aspect 只能是 16:9 或 9:16")
    if fps <= 0:
        raise TimelineError("fps 必须为正数")
    # OpenFilm 契约要求 fps 是正整数。小于 1 的帧率（0.4/0.5）能一路规划到底，
    # 直到最后写 OpenFilm 契约时才炸——错误离输入太远，用户不知道是哪一步错了。
    # 在入口就拦住，并说清楚这是契约限制而不是引擎限制。
    if fps < 1.0:
        raise TimelineError(
            "fps 必须 >= 1：OpenFilm 契约的 project.fps 是正整数，"
            "低于 1 的帧率无法表达（收到 %s）" % fps
        )
    if width is None:
        width = 1920 if aspect == "16:9" else 1080
    if height is None:
        height = 1080 if aspect == "16:9" else 1920
    if int(width) <= 0 or int(height) <= 0:
        raise TimelineError("width/height 必须为正数")
    if aspect == "9:16" and width >= height:
        raise TimelineError("9:16 项目需要 height > width")
    if aspect == "16:9" and width <= height:
        raise TimelineError("16:9 项目需要 width > height")

    analysis = analyze_audio(
        bgm, sr=sr, hop_length=hop_length, start_bpm=start_bpm
    )
    sections = build_sections(analysis, fps=fps, min_section_sec=min_section_sec)
    clips, all_clips, dropped = scan_clips(clips_dir, aspect=aspect, fps=fps)
    total_f = min(
        int(round(float(target_sec) * fps)),
        int(round(float(analysis.duration) * fps)),
    )
    shots = plan_shots(
        analysis,
        sections,
        clips,
        target_sec=float(total_f) / fps,
        fps=fps,
        min_shot_sec=min_shot_sec,
        max_shot_sec=max_shot_sec,
        speed=speed,
    )
    q33, q66 = (
        float(np.quantile(analysis.energy.norm, 0.33)),
        float(np.quantile(analysis.energy.norm, 0.66)),
    )
    total_sec = float(shots[-1]["tl_out_f"]) / fps if shots else 0.0
    effective_target_sec = float(total_f) / float(fps)
    timeline: Dict[str, Any] = {
        "version": 1,
        "kind": "beatsync.timeline",
        "generator": "beatsync-openfilm/1.0.0",
        "project": {
            # OpenFilm 渲染器只认整数 fps；非整数帧率（23.976/29.97）额外记一份
            # fps_exact，让本包内部与 verify 用真值换算，避免截断造成整体偏移。
            "fps": int(round(fps)) if float(fps) != float(int(fps)) else int(fps),
            "fps_exact": round(float(fps), 6),
            "aspect": aspect,
            "w": int(width),
            "h": int(height),
            "target_sec": round(effective_target_sec, 4),
            "requested_target_sec": round(float(target_sec), 4),
        },
        "planning": {
            "min_shot_sec": round(float(min_shot_sec), 4),
            "max_shot_sec": round(float(max_shot_sec), 4),
            "speed": round(float(speed), 4),
            "min_section_sec": round(float(min_section_sec), 4),
            "beat_tolerance_frames": BEAT_TOL_FRAMES,
        },
        "bgm": {
            "src": str(Path(bgm)),
            "duration_sec": round(float(analysis.duration), 4),
            "sr": int(analysis.sr),
            "bpm": round(float(analysis.beats.bpm), 3),
            "beat_times": [round(float(t), 4) for t in analysis.beats.beat_times],
            "strong_beat_times": [
                round(float(t), 4) for t in analysis.beats.strong_beat_times
            ],
            "onset_count": int(analysis.beats.onset_times.size),
            "tempo_confidence": round(float(analysis.beats.tempo_confidence), 4),
            "tempo_fold_factor": round(float(analysis.beats.fold_factor), 4),
            "tempo_diagnostics": analysis.beats.tempo_diagnostics,
            "beat_drift": analysis.beats.beat_drift,
        },
        "analysis": {
            "hop_length": int(hop_length),
            "energy": analysis.energy.summary(),
            "levels": {
                "q33": round(q33, 6),
                "q66": round(q66, 6),
                "low": "<= q33",
                "mid": "q33..q66",
                "high": "> q66",
            },
            "peaks": [p.as_dict() for p in analysis.peaks],
            "valleys": [v.as_dict() for v in analysis.valleys],
            "peaks_count": len(analysis.peaks),
            "valleys_count": len(analysis.valleys),
        },
        "assets": {
            "scanned": len(all_clips),
            "used": len(clips),
            "dropped_wrong_orientation": dropped,
            "clips": [c.as_dict() for c in clips],
        },
        "sections": sections_as_dicts(sections),
        "shots": shots,
    }
    errors = verify_timeline(timeline)
    on_beat = sum(1 for s in shots if s["beat_aligned"])
    timeline["verify"] = {
        "ok": not errors,
        "errors": errors,
        "total_f": int(shots[-1]["tl_out_f"]) if shots else 0,
        "total_sec": round(total_sec, 4),
        "target_sec": round(float(total_f) / fps, 4),
        "shots": len(shots),
        "on_beat_shots": int(on_beat),
        "off_beat_shots": int(len(shots) - on_beat),
    }
    return timeline


def write_json(path: Path, data: Dict[str, Any]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p
