"""OpenFilm adapters: frame timeline + overlays.json contract validation.

The emitted files intentionally mirror the two verified contracts:

* ``openfilm_timeline.json`` — same shape as
  ``~/projects/auto-edit/work/beatsync_dryrun/openfilm_timeline.json``.
* ``overlays.json`` — same shape/validation rules as the shipped
  ``overlay-ab/*/overlays.json`` files (stage, safe_area, four slots, duration).

Nothing here renders video; it produces the exact inputs OpenFilm already
consumes in the verified chain.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .errors import ContractError
from .timeline import verify_timeline

SKINS = {"vlog-clean", "douyin-punch", "tech-hud"}
ASPECTS = {"16:9", "9:16"}

DEFAULT_STAGE = {
    "16:9": {"width": 1920, "height": 1080},
    "9:16": {"width": 1080, "height": 1920},
}

# Copied from the shipped overlay variants (not guessed from overlay.js):
# 16x9-tech-hud and 9x16-tech-hud safe_area values.
DEFAULT_SAFE_AREA = {
    "16:9": {"left": 0.06, "right": 0.06, "top": 0.06, "bottom": 0.08},
    "9:16": {"left": 0.08, "right": 0.10, "top": 0.14, "bottom": 0.22},
}

DEFAULT_RENDER = {
    "v_codec": "h264",
    "crf": 18,
    "preset": "medium",
    "pix_fmt": "yuv420p",
    "audio_codec": "aac",
    "abitrate": "192k",
}

SECTION_LABELS = {"low": "铺陈", "mid": "推进", "high": "高潮"}


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def project_fps(project: Dict[str, Any]) -> float:
    """时间线的真实帧率。

    OpenFilm 渲染器只认整数 fps（project.fps），但 23.976 / 29.97 这类
    NTSC 帧率不能无损取整——截断成 23 会让帧号与秒数的换算整体偏移。
    所以 timeline 里除了整数 `fps` 还会写一个 `fps_exact`；
    换算优先用它，缺失时回退到整数 fps（兼容旧产物与外部手写时间线）。
    """
    exact = project.get("fps_exact")
    if _is_num(exact) and float(exact) > 0.0:
        return float(exact)
    fps = project.get("fps")
    if _is_num(fps) and int(fps) > 0:
        return float(int(fps))
    raise ContractError("project.fps 缺失或非正数")


def _window_errors(prefix: str, start: Any, end: Any, duration: float) -> List[str]:
    if not _is_num(start) or not _is_num(end):
        return ["%s.start/end 必须是数字" % prefix]
    if float(start) < 0 or float(end) <= float(start):
        return ["%s 的区间无效：%s → %s" % (prefix, start, end)]
    if float(end) > duration + 1e-6:
        return ["%s.end=%s 超出成片时长 %s" % (prefix, end, duration)]
    return []


def validate_overlays(cfg: Dict[str, Any]) -> List[str]:
    """Mirror overlay.js validation; return all errors, never raise on shape."""
    errors: List[str] = []
    if not isinstance(cfg, dict):
        return ["根节点必须是对象"]
    if cfg.get("version") != 1:
        errors.append("version 必须是 1，收到 %r" % cfg.get("version"))
    if cfg.get("aspect") not in ASPECTS:
        errors.append("aspect 必须是 16:9 或 9:16，收到 %r" % cfg.get("aspect"))
    if cfg.get("skin") not in SKINS:
        errors.append("skin 必须是 vlog-clean/douyin-punch/tech-hud，收到 %r" % cfg.get("skin"))
    duration = cfg.get("duration")
    if not _is_num(duration) or float(duration) <= 0:
        errors.append("duration 必须是正数")
        duration = 0.0
    stage = cfg.get("stage")
    if not isinstance(stage, dict) or not _is_num(stage.get("width")) or not _is_num(stage.get("height")):
        errors.append("stage.width/height 必须是数字")
    elif float(stage["width"]) <= 0 or float(stage["height"]) <= 0:
        errors.append("stage.width/height 必须是正数")

    safe = cfg.get("safe_area")
    if not isinstance(safe, dict):
        errors.append("safe_area 必须是对象")
    else:
        for side in ("left", "right", "top", "bottom"):
            value = safe.get(side)
            if not _is_num(value) or float(value) < 0 or float(value) > 0.45:
                errors.append("safe_area.%s 必须在 0 到 0.45 之间" % side)
        if all(_is_num(safe.get(s)) for s in ("left", "right")):
            if float(safe["left"]) + float(safe["right"]) >= 1:
                errors.append("safe_area 左右之和必须小于 1")
        if all(_is_num(safe.get(s)) for s in ("top", "bottom")):
            if float(safe["top"]) + float(safe["bottom"]) >= 1:
                errors.append("safe_area 上下之和必须小于 1")

    slots = cfg.get("slots")
    if not isinstance(slots, dict):
        return errors + ["slots 必须是对象"]
    for name in ("title_card", "subtitle", "chapter_callout", "ending_card"):
        if not isinstance(slots.get(name), dict):
            errors.append("缺少 slots.%s" % name)
    if not all(isinstance(slots.get(n), dict) for n in ("title_card", "subtitle", "chapter_callout", "ending_card")):
        return errors

    title = slots["title_card"]
    errors.extend(_window_errors("title_card", title.get("start"), title.get("end"), duration))
    if not isinstance(title.get("title"), str) or not title["title"].strip():
        errors.append("title_card.title 必须是非空字符串")

    ending = slots["ending_card"]
    errors.extend(_window_errors("ending_card", ending.get("start"), ending.get("end"), duration))
    if not isinstance(ending.get("title"), str) or not ending["title"].strip():
        errors.append("ending_card.title 必须是非空字符串")

    chapter = slots["chapter_callout"]
    errors.extend(
        _window_errors("chapter_callout", chapter.get("start"), chapter.get("end"), duration)
    )
    if not isinstance(chapter.get("chapter"), str) or not chapter["chapter"].strip():
        errors.append("chapter_callout.chapter 必须是非空字符串")
    note_start = chapter.get("note_start", chapter.get("start"))
    note_end = chapter.get("note_end", chapter.get("end"))
    errors.extend(_window_errors("chapter_callout.note", note_start, note_end, duration))
    if _is_num(note_start) and _is_num(note_end) and _is_num(chapter.get("start")) and _is_num(chapter.get("end")):
        if float(note_start) < float(chapter["start"]) - 1e-6 or float(note_end) > float(chapter["end"]) + 1e-6:
            errors.append("chapter_callout.note 区间必须落在 chapter_callout 区间内")
    if chapter.get("note") and (not isinstance(chapter["note"], str) or not chapter["note"].strip()):
        errors.append("chapter_callout.note 必须是非空字符串或省略")

    subtitle = slots["subtitle"]
    cues = subtitle.get("cues")
    if not isinstance(cues, list):
        errors.append("subtitle.cues 必须是数组")
        return errors
    previous_end = -1.0
    for i, cue in enumerate(cues):
        if not isinstance(cue, dict):
            errors.append("subtitle.cues[%d] 必须是对象" % i)
            continue
        errors.extend(
            _window_errors(
                "subtitle.cues[%d]" % i, cue.get("start"), cue.get("end"), duration
            )
        )
        if not isinstance(cue.get("text"), str) or not cue["text"].strip():
            errors.append("subtitle.cues[%d].text 必须是非空字符串" % i)
        if _is_num(cue.get("start")) and float(cue["start"]) < previous_end - 1e-6:
            errors.append("subtitle.cues[%d] 与上一条重叠" % i)
        if _is_num(cue.get("end")):
            previous_end = float(cue["end"])
    return errors


def validate_openfilm_timeline(cfg: Dict[str, Any]) -> List[str]:
    """Validate the frame-based OpenFilm timeline contract."""
    errors: List[str] = []
    if not isinstance(cfg, dict):
        return ["根节点必须是对象"]
    if cfg.get("version") != 1:
        errors.append("version 必须是 1")
    project = cfg.get("project")
    if not isinstance(project, dict):
        return errors + ["project 必须是对象"]
    fps = project.get("fps")
    if not _is_num(fps) or int(fps) <= 0:
        errors.append("project.fps 必须是正整数")
    elif float(fps) != float(int(fps)):
        # 渲染器只认整数；非整数必须走 fps_exact，写进 fps 会被静默取整。
        errors.append("project.fps 必须是整数（非整数帧率请写 fps_exact）")
    exact = project.get("fps_exact")
    if exact is not None:
        if not _is_num(exact) or float(exact) <= 0:
            errors.append("project.fps_exact 必须是正数")
        elif _is_num(fps) and round(float(exact)) != int(fps):
            # fps_exact 四舍五入后必须等于 fps。23.976 → 24 ✓；23.976 配 23 ✗；
            # 23.0 配 24 ✗。比「差值小于 1」更准，也不会放过 24 配 23.0 这种。
            errors.append(
                "project.fps_exact 四舍五入后应等于 fps（%s vs %s）"
                % (int(round(float(exact))), int(fps))
            )
    if project.get("aspect") not in ASPECTS:
        errors.append("project.aspect 必须是 16:9 或 9:16")
    for key in ("w", "h"):
        if not _is_num(project.get(key)) or int(project[key]) <= 0:
            errors.append("project.%s 必须是正整数" % key)
    bgm = cfg.get("bgm")
    if not isinstance(bgm, dict):
        return errors + ["bgm 必须是对象"]
    if not isinstance(bgm.get("src"), str) or not bgm["src"].strip():
        errors.append("bgm.src 必须是非空字符串")
    if not _is_num(bgm.get("bpm")) or float(bgm["bpm"]) <= 0:
        errors.append("bgm.bpm 必须是正数")
    in_f, out_f = bgm.get("in_f"), bgm.get("out_f")
    if not _is_num(in_f) or not _is_num(out_f) or int(in_f) < 0 or int(out_f) <= int(in_f):
        errors.append("bgm.in_f/out_f 区间非法")
    fade = bgm.get("fade_out_f", 0)
    if not _is_num(fade) or int(fade) < 0:
        errors.append("bgm.fade_out_f 必须是非负整数")
    elif _is_num(out_f) and int(fade) > int(out_f):
        errors.append("bgm.fade_out_f 不能超过 out_f")
    if not isinstance(bgm.get("sections"), list):
        errors.append("bgm.sections 必须是数组")

    clips = cfg.get("clips")
    if not isinstance(clips, list) or not clips:
        return errors + ["clips 必须是非空数组"]
    seen = set()
    previous_out: Optional[int] = None
    for i, clip in enumerate(clips):
        if not isinstance(clip, dict):
            errors.append("clips[%d] 必须是对象" % i)
            continue
        cid = clip.get("id")
        if not isinstance(cid, str) or not cid:
            errors.append("clips[%d].id 必须是非空字符串" % i)
        elif cid in seen:
            errors.append("clips[%d].id 重复: %s" % (i, cid))
        else:
            seen.add(cid)
        for key in ("src", "name"):
            if not isinstance(clip.get(key), str) or not clip[key].strip():
                errors.append("clips[%d].%s 必须是非空字符串" % (i, key))
        if clip.get("section") not in ("low", "mid", "high"):
            errors.append("clips[%d].section 必须是 low/mid/high" % i)
        if not isinstance(clip.get("beats"), list):
            errors.append("clips[%d].beats 必须是数组" % i)
        nums = ("src_in_f", "src_out_f", "tl_at_f", "tl_out_f")
        if not all(_is_num(clip.get(k)) for k in nums):
            errors.append("clips[%d] 帧字段必须是数字" % i)
            continue
        src_in, src_out = int(clip["src_in_f"]), int(clip["src_out_f"])
        tl_at, tl_out = int(clip["tl_at_f"]), int(clip["tl_out_f"])
        if src_in < 0 or src_out <= src_in:
            errors.append("clips[%d] 素材区间非法" % i)
        if tl_at < 0 or tl_out <= tl_at:
            errors.append("clips[%d] 时间线区间非法" % i)
        if previous_out is None:
            if tl_at != 0:
                errors.append("clips[0].tl_at_f 必须为 0")
        elif tl_at != previous_out:
            errors.append("clips[%d] 与上一条不连续" % i)
        previous_out = tl_out
        speed = clip.get("speed", 1.0)
        if not _is_num(speed) or float(speed) <= 0:
            errors.append("clips[%d].speed 必须为正数" % i)
    if previous_out is not None and _is_num(out_f) and previous_out != int(out_f):
        errors.append("最后一条 tl_out_f 必须等于 bgm.out_f")
    if not isinstance(cfg.get("packaging"), dict):
        errors.append("packaging 必须是对象")
    render = cfg.get("render")
    if not isinstance(render, dict):
        errors.append("render 必须是对象")
    else:
        for key in ("v_codec", "crf", "preset", "pix_fmt", "audio_codec", "abitrate"):
            if key not in render:
                errors.append("render.%s 缺失" % key)
    return errors


def _load_template(path: Optional[Path] = None, template: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    if template is not None:
        cfg = copy.deepcopy(template)
    elif path is not None:
        p = Path(path)
        if not p.is_file():
            raise ContractError("overlays 模板不存在: %s" % p)
        try:
            cfg = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ContractError("无法读取 overlays 模板 %s: %s" % (p, exc)) from exc
    else:
        return None
    errors = validate_overlays(cfg)
    if errors:
        raise ContractError("overlays 模板不合法: %s" % "; ".join(errors[:5]))
    return cfg


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(value, high))


def make_overlays(
    timeline: Dict[str, Any],
    template_path: Optional[Path] = None,
    template: Optional[Dict[str, Any]] = None,
    skin: Optional[str] = None,
    title: str = "节拍延时",
    title_kicker: Optional[str] = None,
    title_subtitle: Optional[str] = None,
    ending_title: str = "节拍收束",
    ending_kicker: Optional[str] = None,
    ending_subtitle: Optional[str] = None,
    chapter: Optional[str] = None,
    chapter_note: Optional[str] = None,
    section_subtitles: bool = False,
    cues: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build an overlays.json aligned to a shipped template (or built-ins)."""
    project = timeline["project"]
    fps = project_fps(project)
    aspect = str(project["aspect"])
    shots = timeline.get("shots") or []
    if not shots:
        raise ContractError("timeline 没有镜头，无法生成 overlays")
    total_sec = float(shots[-1]["tl_out_f"]) / float(fps)
    if total_sec <= 0:
        raise ContractError("成片时长必须为正数")

    template_cfg = _load_template(template_path, template)
    if template_cfg is not None:
        if template_cfg["aspect"] != aspect:
            raise ContractError(
                "overlays 模板 aspect=%s 与项目 %s 不一致" % (template_cfg["aspect"], aspect)
            )
        expected = (int(project["w"]), int(project["h"]))
        actual = (int(template_cfg["stage"]["width"]), int(template_cfg["stage"]["height"]))
        if actual != expected:
            raise ContractError(
                "overlays 模板 stage=%dx%d 与项目 %dx%d 不一致；"
                "请用 build --width/--height 对齐模板"
                % (actual[0], actual[1], expected[0], expected[1])
            )
        stage = {"width": actual[0], "height": actual[1]}
        safe = copy.deepcopy(template_cfg["safe_area"])
        resolved_skin = skin or str(template_cfg.get("skin") or "tech-hud")
    else:
        stage = dict(DEFAULT_STAGE[aspect])
        safe = dict(DEFAULT_SAFE_AREA[aspect])
        resolved_skin = skin or "tech-hud"
    if resolved_skin not in SKINS:
        raise ContractError("skin 必须是 vlog-clean/douyin-punch/tech-hud")
    if (int(project["w"]), int(project["h"])) != (stage["width"], stage["height"]):
        raise ContractError(
            "项目尺寸 %dx%d 与 overlays stage %dx%d 不一致"
            % (project["w"], project["h"], stage["width"], stage["height"])
        )

    bpm = float(timeline.get("bgm", {}).get("bpm") or 0.0)
    title_end = min(2.2, max(0.25, total_sec * 0.35))
    if title_end >= total_sec:
        title_end = max(0.1, total_sec * 0.9)
    ending_start = max(title_end, total_sec - min(2.2, total_sec * 0.5))
    ending_start = min(ending_start, max(0.0, total_sec - 0.1))

    sections = timeline.get("sections") or []
    if sections:
        climax = max(
            sections,
            key=lambda s: (
                {"low": 0, "mid": 1, "high": 2}.get(str(s.get("level")), 0),
                float(s.get("mean_energy") or 0.0),
            ),
        )
        center = (float(climax["start_sec"]) + float(climax["end_sec"])) / 2.0
    else:
        center = total_sec * 0.5
    chapter_window = min(5.0, max(1.5, total_sec * 0.22))
    # Keep the chapter card clear of the ending card; otherwise the last
    # seconds show two competing text layers.
    chapter_end_limit = max(title_end + 0.5, ending_start)
    chapter_end = min(total_sec, chapter_end_limit)
    chapter_start = _clamp(
        center - chapter_window / 2.0,
        0.0,
        max(0.0, chapter_end - min(chapter_window, max(0.2, chapter_end))),
    )
    chapter_end = min(chapter_end, chapter_start + chapter_window)
    if chapter_end - chapter_start < 1.0:
        chapter_start = max(0.0, chapter_end - min(1.0, chapter_end))
    note_start = chapter_start + min(0.8, (chapter_end - chapter_start) * 0.15)
    note_end = min(chapter_end, note_start + max(0.6, (chapter_end - chapter_start) * 0.6))
    if note_end <= note_start:
        note_end = chapter_end

    if cues is not None:
        subtitle_cues = [dict(c) for c in cues]
    elif section_subtitles:
        subtitle_cues = []
        for section in sections:
            start = float(section["start_sec"]) + 0.05
            if start >= total_sec:
                continue
            end = min(float(section["end_sec"]) - 0.05, total_sec)
            if end <= start:
                continue
            label = SECTION_LABELS.get(str(section.get("level")), str(section.get("level")))
            subtitle_cues.append(
                {
                    "start": round(start, 3),
                    "end": round(end, 3),
                    "text": "%s · %.1fs" % (label, float(section["end_sec"]) - float(section["start_sec"])),
                }
            )
    else:
        subtitle_cues = []

    k = title_kicker or "BEATSYNC / %.0f BPM" % bpm
    ts = title_subtitle or "%s · %.2fs" % (aspect, total_sec)
    ek = ending_kicker or "END / %.0f SEC" % total_sec
    es = ending_subtitle or "%.1f BPM · %.2fs" % (bpm, total_sec)
    chapter_text = chapter or (
        SECTION_LABELS.get(str(climax.get("level")), "现场") if sections else "现场"
    )
    note_text = chapter_note or "BGM %.1f BPM · 自动切镜" % bpm

    overlays = {
        "version": 1,
        "aspect": aspect,
        "skin": resolved_skin,
        "stage": {"width": int(stage["width"]), "height": int(stage["height"])},
        "duration": round(total_sec, 4),
        "safe_area": {
            "left": float(safe["left"]),
            "right": float(safe["right"]),
            "top": float(safe["top"]),
            "bottom": float(safe["bottom"]),
        },
        "slots": {
            "title_card": {
                "start": 0.0,
                "end": round(title_end, 4),
                "kicker": str(k),
                "title": str(title),
                "subtitle": str(ts),
            },
            "subtitle": {"cues": subtitle_cues},
            "chapter_callout": {
                "start": round(chapter_start, 4),
                "end": round(chapter_end, 4),
                "index": "01",
                "chapter": str(chapter_text),
                "note": str(note_text),
                "note_start": round(note_start, 4),
                "note_end": round(note_end, 4),
            },
            "ending_card": {
                "start": round(ending_start, 4),
                "end": round(total_sec, 4),
                "kicker": str(ek),
                "title": str(ending_title),
                "subtitle": str(es),
            },
        },
    }
    errors = validate_overlays(overlays)
    if errors:
        raise ContractError("生成的 overlays 不合法: %s" % "; ".join(errors[:5]))
    return overlays


def to_openfilm_timeline(
    timeline: Dict[str, Any],
    bgm_src: Optional[str] = None,
    fade_out_sec: float = 1.5,
    render: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Convert the internal timeline to the verified OpenFilm frame contract."""
    errors = verify_timeline(timeline)
    if errors:
        raise ContractError("内部 timeline 不合法: %s" % "; ".join(errors[:5]))
    project = timeline["project"]
    fps = project_fps(project)
    shots = timeline["shots"]
    total_f = int(shots[-1]["tl_out_f"])
    fade_f = max(0, min(int(round(float(fade_out_sec) * fps)), total_f))
    render_cfg = dict(DEFAULT_RENDER)
    if render:
        render_cfg.update(render)
    # OpenFilm 渲染器只认整数 fps。非整数帧率（23.976/29.97）在这里必须取整，
    # 真值另存 fps_exact，让下游能做精确换算而不必反推。
    fps_int = int(round(fps))
    openfilm = {
        "version": 1,
        "project": {
            "fps": fps_int,
            "fps_exact": round(float(fps), 6),
            "aspect": str(project["aspect"]),
            "w": int(project["w"]),
            "h": int(project["h"]),
        },
        "bgm": {
            "src": str(bgm_src if bgm_src is not None else timeline["bgm"]["src"]),
            "bpm": round(float(timeline["bgm"]["bpm"]), 3),
            "in_f": 0,
            "out_f": total_f,
            "fade_out_f": fade_f,
            "sections": [],
        },
        "clips": [
            {
                "id": str(shot["id"]),
                "src": str(shot["src"]),
                "name": str(shot["name"]),
                "src_in_f": int(shot["src_in_f"]),
                "src_out_f": int(shot["src_out_f"]),
                "tl_at_f": int(shot["tl_at_f"]),
                "tl_out_f": int(shot["tl_out_f"]),
                "speed": float(shot.get("speed", 1.0)),
                "section": str(shot["section_level"]),
                "beats": [],
            }
            for shot in shots
        ],
        "packaging": {},
        "render": render_cfg,
    }
    errors = validate_openfilm_timeline(openfilm)
    if errors:
        raise ContractError("生成的 openfilm_timeline 不合法: %s" % "; ".join(errors[:5]))
    return openfilm


def adapt_timeline(
    timeline: Dict[str, Any],
    out_dir: Path,
    template_path: Optional[Path] = None,
    template: Optional[Dict[str, Any]] = None,
    **overlay_kwargs: Any,
) -> Dict[str, Any]:
    """Write openfilm_timeline.json + overlays.json and return both objects."""
    errors = verify_timeline(timeline)
    if errors:
        raise ContractError("内部 timeline 不合法: %s" % "; ".join(errors[:5]))
    openfilm = to_openfilm_timeline(timeline)
    overlays = make_overlays(
        timeline, template_path=template_path, template=template, **overlay_kwargs
    )
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    of_path = out / "openfilm_timeline.json"
    ov_path = out / "overlays.json"
    of_path.write_text(json.dumps(openfilm, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    ov_path.write_text(json.dumps(overlays, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "openfilm": openfilm,
        "overlays": overlays,
        "paths": {"openfilm_timeline": str(of_path), "overlays": str(ov_path)},
    }
