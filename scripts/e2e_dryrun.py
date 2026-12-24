#!/usr/bin/env python3
"""Run the complete dry acceptance chain with real synthetic media.

Usage:
  python3 scripts/e2e_dryrun.py --out-dir work/e2e --target-sec 22

Exit codes: 0 all checks passed; 2 input/tool failure.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from beatsync_openfilm.demo import (  # noqa: E402
    REFERENCE_OVERLAYS,
    REFERENCE_OVERLAYS_9X16,
    run_demo,
)
from beatsync_openfilm.errors import BeatsyncError  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="beatsync-openfilm e2e dry run")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "work" / "e2e")
    parser.add_argument("--bpm", type=float, default=120.0)
    parser.add_argument("--duration", type=float, default=24.0)
    parser.add_argument("--clips", type=int, default=4)
    parser.add_argument("--clip-sec", type=float, default=6.0)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--target-sec", type=float, default=22.0)
    parser.add_argument("--min-shot-sec", type=float, default=1.2)
    parser.add_argument("--max-shot-sec", type=float, default=4.0)
    parser.add_argument("--aspect", default="16:9", choices=["16:9", "9:16"])
    parser.add_argument("--overlay-template", type=Path, default=None)
    args = parser.parse_args()

    template = args.overlay_template
    if template is None:
        candidate = REFERENCE_OVERLAYS if args.aspect == "16:9" else REFERENCE_OVERLAYS_9X16
        if candidate.is_file():
            template = candidate
    try:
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
    except (BeatsyncError, FileNotFoundError, OSError) as exc:
        print("E2E_FAILED: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(
        {
            "ok": result["ok"],
            "checks": result["checks"],
            "summary": result["summary"],
            "inputs": result["inputs"],
            "outputs": result["outputs"],
        },
        ensure_ascii=False,
        indent=2,
    ))
    print("E2E_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
