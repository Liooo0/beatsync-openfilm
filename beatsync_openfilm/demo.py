"""Self-contained demo / e2e dry run: synth media -> build -> adapt -> validate."""
from __future__ import annotations

import json
import os
import shlex
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .errors import BeatsyncError
from .openfilm import (
    adapt_timeline,
    validate_openfilm_timeline,
    validate_overlays,
)
from .synth import synthesize_click_track, synthesize_test_video
from .timeline import build_timeline, verify_timeline, write_json

# 默认 overlay 模板位置：优先读环境变量，其次读本机约定路径。
# 两者都没有时返回 None，调用方会退化为「不带 overlay 模板」的 demo。
_OVERLAY_ENV = "BEATSYNC_OVERLAY_DIR"
_OVERLAY_FALLBACK = Path.home() / ".beatsync" / "overlay-ab"

_REFERENCE_ROOT = Path(os.environ.get(_OVERLAY_ENV) or _OVERLAY_FALLBACK)
REFERENCE_OVERLAYS = _REFERENCE_ROOT / "16x9-tech-hud" / "overlays.json"
REFERENCE_OVERLAYS_9X16 = _REFERENCE_ROOT / "9x16-tech-hud" / "overlays.json"


def _cmd(parts: List[str]) -> str:
    return " ".join(shlex.quote(str(p)) for p in parts)


def run_demo(
    out_dir: Path,
    bpm: float = 120.0,
    duration_sec: float = 24.0,
    clips: int = 4,
    clip_sec: float = 6.0,
    fps: float = 30.0,
    target_sec: float = 22.0,
    min_shot_sec: float = 1.2,
    max_shot_sec: float = 4.0,
    aspect: str = "16:9",
    overlay_template: Optional[Path] = None,
) -> Dict[str, Any]:
    """Run the complete dry chain and write ``acceptance.json``."""
    if clips < 1:
        raise BeatsyncError("clips 至少为 1")
    if clip_sec < max_shot_sec:
        raise BeatsyncError("clip_sec 必须 >= max_shot_sec，否则素材装不下镜头")
    out = Path(out_dir)
    media = out / "media"
    clips_dir = media / "clips"
    stage = out / "stage"
    openfilm_dir = out / "openfilm"
    media.mkdir(parents=True, exist_ok=True)

    bgm = media / ("bgm_%dbpm_%ds.wav" % (int(round(bpm)), int(round(duration_sec))))
    synthesize_click_track(bgm, bpm=bpm, duration_sec=duration_sec, sr=22050, seed=11)

    width, height = (320, 180) if aspect == "16:9" else (180, 320)
    for i in range(clips):
        synthesize_test_video(
            clips_dir / ("clip_%02d.mp4" % (i + 1)),
            seconds=clip_sec,
            width=width,
            height=height,
            fps=fps,
            index=i,
        )

    timeline = build_timeline(
        bgm,
        clips_dir,
        target_sec=target_sec,
        fps=fps,
        aspect=aspect,
        min_shot_sec=min_shot_sec,
        max_shot_sec=max_shot_sec,
        min_section_sec=max(1.0, min(2.0, duration_sec / 8.0)),
    )
    timeline_path = write_json(stage / "timeline.json", timeline)
    timeline_errors = verify_timeline(timeline)
    if timeline_errors:
        raise BeatsyncError("demo timeline 校验失败: %s" % "; ".join(timeline_errors[:5]))

    adapted = adapt_timeline(
        timeline,
        openfilm_dir,
        template_path=overlay_template,
        title="节拍延时演示",
        title_kicker="BEATSYNC / DEMO",
        title_subtitle="%s · 合成素材" % aspect,
        section_subtitles=True,
    )
    loaded_overfilm = json.loads(Path(adapted["paths"]["openfilm_timeline"]).read_text(encoding="utf-8"))
    loaded_overlays = json.loads(Path(adapted["paths"]["overlays"]).read_text(encoding="utf-8"))
    of_errors = validate_openfilm_timeline(loaded_overfilm)
    ov_errors = validate_overlays(loaded_overlays)
    if of_errors or ov_errors:
        raise BeatsyncError(
            "demo OpenFilm 契约校验失败: %s"
            % "; ".join((of_errors + ov_errors)[:5])
        )

    of = adapted["openfilm"]
    commands = [
        _cmd(["python3", "-m", "beatsync_openfilm", "synth", "--out", bgm, "--bpm", bpm, "--duration", duration_sec]),
        _cmd(["python3", "-m", "beatsync_openfilm", "build", "--bgm", bgm, "--clips-dir", clips_dir, "--out-dir", stage, "--target-sec", target_sec, "--fps", fps, "--aspect", aspect, "--min-shot-sec", min_shot_sec, "--max-shot-sec", max_shot_sec]),
        _cmd(["python3", "-m", "beatsync_openfilm", "adapt", "--timeline", timeline_path, "--out-dir", openfilm_dir, "--section-subtitles"] + (["--overlay-template", overlay_template] if overlay_template else [])),
    ]
    result = {
        "ok": True,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commands": commands,
        "inputs": {
            "bgm": str(bgm),
            "clips_dir": str(clips_dir),
            "clips": clips,
            "overlay_template": str(overlay_template) if overlay_template else None,
        },
        "outputs": {
            "timeline": str(timeline_path),
            "openfilm_timeline": adapted["paths"]["openfilm_timeline"],
            "overlays": adapted["paths"]["overlays"],
            "acceptance": str(out / "acceptance.json"),
        },
        "summary": {
            "bpm": of["bgm"]["bpm"],
            "shots": len(of["clips"]),
            "sections": len(timeline["sections"]),
            "total_sec": timeline["verify"]["total_sec"],
            "total_f": timeline["verify"]["total_f"],
            "on_beat_shots": timeline["verify"]["on_beat_shots"],
            "off_beat_shots": timeline["verify"]["off_beat_shots"],
            "stage": loaded_overlays["stage"],
            "safe_area": loaded_overlays["safe_area"],
            "skin": loaded_overlays["skin"],
        },
        "checks": {
            "timeline_verify_ok": bool(timeline["verify"]["ok"]),
            "openfilm_contract_ok": not of_errors,
            "overlays_contract_ok": not ov_errors,
        },
    }
    acceptance_path = out / "acceptance.json"
    acceptance_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result
