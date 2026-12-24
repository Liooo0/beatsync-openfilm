# beatsync-openfilm

[![CI](https://github.com/Liooo0/beatsync-openfilm/actions/workflows/ci.yml/badge.svg)](https://github.com/Liooo0/beatsync-openfilm/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%20%7C%203.11%20%7C%203.13-blue.svg)](https://www.python.org/downloads/)

**Cut a timelapse to the music — frame-exactly, offline, no GPU.**

beatsync-openfilm takes a music track and a folder of timelapse clips and emits a
frame-accurate edit decision list: which clip, which source range, which timeline
frame, with every cut landing on a beat. It outputs the timeline in the
[OpenFilm](https://github.com/Liooo0) contract format, plus an overlay
(`title` / `subtitle` / `chapter` / `ending`) contract for the same cut points.

No cloud, no model weights, no rendering. It is a **planner**: it decides *when*
to cut. Hand the output to whatever renders video.

```
  BGM.wav ──┐
            ├─► analyze ─► segment ─► plan shots ─► timeline.json
  clips/*.mp4┘                            │              │
                                          │              ├─► openfilm_timeline.json
                                          └─ beat grid   └─► overlays.json
```

---

## 中文说明（先看这里）

从 BGM 和一堆延时素材，自动规划出一条**帧精确**的剪辑时间线：切点全部落在节拍上，
镜头长度跟着音乐能量走（低能量长镜、高潮短镜）。输出的是 OpenFilm 契约格式的
时间线 + overlay 四槽位，交给下游渲染器出片。**它只做规划，不渲染视频。**

不需要 GPU、不需要联网、不需要任何模型权重。全部在本机跑完，产物是纯 JSON。

核心特性：

- **切点踩拍**：内部切点强制落在节拍帧上（容差 0.5 帧），末镜收在精确目标时长
- **能量分段**：按全曲 33%/66% 分位分 low/mid/high，段落边界吸附到最近的节拍或谷值
- **节奏精度**：把 librosa 的帧级 tempo 用最小二乘精化到亚帧精度（120 BPM 报 117.45 → 报 120.00）
- **非整数帧率**：23.976 / 29.97 / 59.94 全链路支持，帧号 ↔ 秒换算不累积偏移
- **契约校验**：内部的 `verify` 加上两份 JSON 契约的正向/反向校验，不合法直接拒绝而不是产出坏数据
- **零版权 Demo**：`python examples/quickstart_demo.py` 30 秒跑出可肉眼验证的成片结构

---

## Install

```bash
pip install -e .
# or, from a clone with dev tooling:
pip install -e ".[dev]"
```

Requires **Python ≥ 3.9**. `ffmpeg` must be on `PATH` (the timeline planner uses
`ffprobe` to read clip durations; the demo uses `ffmpeg` to synthesize test clips).

```bash
# macOS
brew install ffmpeg
# Debian / Ubuntu
sudo apt install ffmpeg
```

## 30-second smoke test

```bash
python examples/quickstart_demo.py
```

Everything is synthesized in-process — BGM from numpy, clips from ffmpeg's
`testsrc2` — so there is nothing to download. It runs the full
synthesize → analyze → plan → adapt → validate chain and prints a cut table you
can check by eye:

```
[2/4] 分析 BGM 并规划镜头
      检出 BPM  120.0
      节拍数    38
      置信度    0.69

[4/4] 校验摘要

      切点（秒 → 帧）
        #1    0.00s →   3.53s   [   0 →  106 帧]
        #2    3.53s →   7.03s   [ 106 →  211 帧]  ← 踩在拍上
        #3    7.03s →   9.53s   [ 211 →  286 帧]  ← 踩在拍上
        #4    9.53s →  12.00s   [ 286 →  360 帧]  ← 踩在拍上

      成片时长    360 帧 / 12.000s @ 30fps
      镜头数      4
      踩拍切点    3/4

      openfilm_timeline  ✅ 通过
      overlays           ✅ 通过
```

Add `--out ./out --keep` to keep the artifacts.

## CLI

```bash
# 1. inspect the music
beatsync-openfilm analyze --bgm track.wav
```

```
[beatsync] track.wav duration=24.000s bpm=119.991 beats=46 strong=16 peaks=22 valleys=22
  tempo: raw=117.454 folded=119.991 factor=1.00 confidence=0.692 onset_alignment=0.652
```

```bash
# 2. plan the edit and emit both contracts in one shot
beatsync-openfilm run \
  --bgm track.wav \
  --clips-dir ./clips \
  --out-dir ./out \
  --target-sec 20 --max-shot-sec 4.0 \
  --section-subtitles
```

```
[beatsync] timeline: out/timeline/timeline.json
  bpm=119.991 sections=3 shots=7 total=20.000s/600f on_beat=7/7 verify=ok
[beatsync] openfilm_timeline: out/openfilm/openfilm_timeline.json
[beatsync] overlays:          out/openfilm/overlays.json
```

```bash
# 3. re-validate any of the artifacts later
beatsync-openfilm validate \
  --timeline out/timeline/timeline.json \
  --openfilm out/openfilm/openfilm_timeline.json \
  --overlays out/openfilm/overlays.json
```

Subcommands: `analyze` · `synth` · `build` · `adapt` · `run` · `demo` · `validate`.
`run` is `build` + `adapt`. `demo` is a self-contained dry run that writes an
`acceptance.json` summarizing every invariant it checked.

### Common flags

| Flag | Meaning |
|---|---|
| `--target-sec` | Total runtime. Clamped to the BGM's own length. |
| `--fps` | `30`, `23.976`, `29.97`, … Integers and NTSC rates both work. |
| `--aspect` | `16:9` or `9:16`. Clips of the wrong orientation are dropped, not cropped. |
| `--min-shot-sec` / `--max-shot-sec` | Shot length bounds (the last shot may tail-trim). |
| `--speed` | Source playback speed multiplier (an 8× timelapse needs 8× the source range). |
| `--start-bpm` | Tempo prior for weak or ambiguous rhythms. |
| `--section-subtitles` | Fill the `subtitle` slot from section boundaries. |
| `--overlay-template` | Copy `skin`/`stage`/`safe_area` from an existing overlays JSON. |

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `BEATSYNC_OVERLAY_DIR` | `~/.beatsync/overlay-ab` | Where `demo` looks for reference overlay variants. Missing → runs without a template. |
| `NUMBA_CACHE_DIR` | `<tmp>/beatsync-openfilm-numba` | Where librosa/numba caches JIT output. Only matters on first run. |

## How it works

**Audio analysis** (`audio.py`). Decode to mono at 22050 Hz. RMS envelope at
2048/512, converted to dB, peak-normalized, clipped at −80 dB, smoothed (median +
mean, default 0.18 s). Beats come from librosa's `beat_track`; the reported tempo
is then **refined by least squares over the beat frames**, because librosa reports
tempo at the onset-envelope's frame resolution — one lag step is ~23 ms at
hop=512, which quantizes a 120 BPM track to 117.45 and drifts ~120 ms over 20 s.
Off-band detections are folded back into 60–125 BPM using autocorrelation,
onset alignment and onset-interval evidence (161.5 → 80.75).

**Energy segmentation** (`segment.py`). Split at the 33rd/66th percentile of the
whole track's energy, median-smooth the discrete labels for 0.45 s so transients
don't invent sections, merge sections shorter than `min_section_sec` into the
energy-nearest neighbour, then snap each boundary to the nearest beat (or valley,
with a 0.035 s penalty against valleys).

**Shot planning** (`timeline.py`). Candidate cut points are beat frames plus the
exact end. A DP over those candidates minimizes
`(shot_frames − target_frames)² / target_frames²`, where the target length is a
function of the section's energy level: `min + 85%·span` for low, 50% for mid,
15% for high — long shots in quiet passages, short ones at the drop. Cuts landing
on strong beats get a further 0.82× cost multiplier. Clips are filtered by
orientation and consumed round-robin; if a clip is too short the allocation wraps,
and if it still doesn't fit the planner errors out rather than silently overrunning.

**Contracts** (`openfilm.py`). `to_openfilm_timeline` and `make_overlays` are pure
functions; `adapt_timeline` writes them. Both have validators that reject missing
fields, wrong types, out-of-range values and unknown keys — see
`tests/test_contract_negative.py`.

### Invariants (`verify`)

Exit code 0 is only returned when all of these hold:

1. First shot starts at `tl_at_f = 0`; shots are contiguous with zero overlap.
2. Every interior cut is on a beat (tolerance 0.5 frames); the last shot ends exactly at the target.
3. Non-final shots respect `min_shot_sec`/`max_shot_sec`; the last may tail-trim.
4. `src_in_f ≥ 0`, `src_out_f > src_in_f`, `src_out_f ≤ src_duration_f`.
5. Energy sections cover the whole track with no gaps; shot orientation matches the project aspect.
6. After adaption, `bgm.out_f == last shot's tl_out_f` and `overlays.duration` equals the runtime.

## Output

Three JSON files. `timeline.json` is internal (it carries `sections`, `analysis`
and the `verify` block); the other two are the OpenFilm contracts.

### `openfilm_timeline.json`

```json
{
  "version": 1,
  "project": {"fps": 30, "fps_exact": 30.0, "aspect": "16:9", "w": 1920, "h": 1080},
  "bgm": {"src": "...", "bpm": 119.991, "in_f": 0, "out_f": 600,
          "fade_out_f": 45, "sections": []},
  "clips": [{
    "id": "s0001", "src": "...", "name": "...",
    "src_in_f": 0, "src_out_f": 106,
    "tl_at_f": 0, "tl_out_f": 106,
    "speed": 1.0, "section": "low", "beats": []
  }],
  "packaging": {},
  "render": {"v_codec": "h264", "crf": 18, "preset": "medium",
             "pix_fmt": "yuv420p", "audio_codec": "aac", "abitrate": "192k"}
}
```

`clips[*]` has exactly those 10 keys. The renderer only understands integer
`fps`, so `fps` is always an integer and `fps_exact` carries the true value
(23.976 → `fps: 24, fps_exact: 23.976`). Downstream code that needs frame↔second
math should read `fps_exact`; the validator rejects a fractional `fps` and a
`fps_exact` that doesn't round back to `fps`.

### `overlays.json`

```json
{
  "version": 1,
  "aspect": "16:9",
  "skin": "tech-hud",
  "stage": {"width": 1920, "height": 1080},
  "duration": 20.0,
  "safe_area": {"left": 0.06, "right": 0.06, "top": 0.06, "bottom": 0.08},
  "slots": {
    "title_card":      {"start": 0.0, "end": 2.2, "kicker": "...", "title": "...", "subtitle": "..."},
    "subtitle":        {"cues": []},
    "chapter_callout": {"start": 13.4, "end": 17.8, "index": "01",
                        "chapter": "高潮", "note": "...", "note_start": 14.06, "note_end": 16.7},
    "ending_card":     {"start": 17.8, "end": 20.0, "kicker": "...", "title": "...", "subtitle": "..."}
  }
}
```

Passing `--overlay-template` copies the template's `skin`, `stage`, `safe_area`
and `aspect` verbatim and only replaces `duration` and the four slots. A template
whose stage disagrees with the project size is an error, never a silent stretch.

## FAQ

**Does it render video?** No. It emits the timeline and overlay contracts; the
renderer is a separate step. This is deliberate — planning is the part that needs
to be frame-exact and testable, and rendering is the part that wants a GPU farm.

**Why not just use librosa's BPM?** `beat_track` reports tempo at the resolution
of its onset envelope. At hop 512 / 22050 Hz one lag step is ~23 ms, so a true
120 BPM track comes back as 117.45. Over 20 s that is ~120 ms of drift — enough
to knock a cut visibly off the beat. We fit a line to the beat frames instead,
which recovers the period to a fraction of a frame.

**My track is 128 BPM and it says 64.** 128 is above the 60–125 band, so the
octave folder pulls it down to 64. Double it in your head, or pass
`--start-bpm 128` to bias the detector.

**Non-integer frame rates?** `--fps 23.976` works end to end. Internally the
timeline stores `fps` (integer, for the renderer) *and* `fps_exact` (the true
value); every conversion uses `fps_exact` so frame→second math doesn't accumulate
error.

**Does it need the network?** No. No downloads, no models, no telemetry.

**What about 4K / HDR / rotated clips?** Untested. The planner reads duration and
dimensions via `ffprobe`; rotation metadata and 10-bit sources have not been
exercised against real footage.

## Development

```bash
pip install -e ".[dev]"
python -m pytest -q                     # 182 tests
python -m coverage run --source=beatsync_openfilm -m pytest
python -m coverage report -m            # 86%
```

Tests use only synthesized media: numpy click tracks, impulse trains, and ffmpeg
`testsrc2` clips. Nothing is downloaded and no real footage is required, so the
suite runs identically on a laptop and in CI. CI covers Python 3.9 / 3.11 / 3.13,
builds an sdist and wheel, and runs `twine check`.

See [`ACCEPTANCE.md`](ACCEPTANCE.md) for the raw command log of the original
on-machine acceptance run, and [`examples/`](examples/) for reference outputs.

## License

MIT — see [LICENSE](LICENSE). Dependencies are all permissive
(numpy BSD, scipy BSD, librosa ISC, soundfile BSD).
