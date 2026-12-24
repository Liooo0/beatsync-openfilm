# beatsync-openfilm

从零构建的、纯本机可运行的 **timelapse + BGM 节拍/能量同步引擎**。输入一条 BGM 和一个
timelapse 视频素材目录，输出：

1. `timeline.json` —— 内部帧精确时间线（能量分段 + 节拍切点 + 素材区间）；
2. `openfilm_timeline.json` —— 已验证的 OpenFilm 帧制时间线契约；
3. `overlays.json` —— 与现有 overlay 变体同构的 stage / safe_area / 四槽位契约。

本目录是独立工程，不依赖 `auto-edit` 的运行代码；只读参考了现有 OpenFilm 契约。

## 已验证结果（2026-11-30 本机）

| 验收项 | 实测结果 | 退出码 |
|---|---|---|
| 单元/集成测试 `python3 -m pytest -v` | **52 passed in 2.34s** | **0** |
| 端到端干跑 `python3 scripts/e2e_dryrun.py` | 9 镜 / 3 段 / 660 帧 / 8 of 9 on-beat，三份契约校验通过 | **0** |
| CLI `run`（build + adapt） | 22.000s / 660f，`verify=ok` | **0** |
| CLI `validate` 三份产物 | timeline / openfilm_timeline / overlays 全部 ok | **0** |
| 字节编译 `python3 -m compileall -q -b ...` | 全部通过 | **0** |

真实命令、完整输出和日志位置见 [`ACCEPTANCE.md`](ACCEPTANCE.md)。

## 目录结构

```text
beatsync-openfilm/
├── beatsync_openfilm/
│   ├── audio.py       # 解码、RMS/dB 能量包络、librosa 节拍/强拍、峰谷
│   ├── segment.py     # 能量分段、短段合并、节拍/谷值吸附
│   ├── timeline.py    # 帧精确镜头规划（DP）、素材分配、内部 timeline 校验
│   ├── openfilm.py    # OpenFilm 两件套适配器与契约校验
│   ├── synth.py       # 纯代码合成测试 BGM / 测试视频
│   ├── demo.py        # 合成 -> build -> adapt -> validate 一键干跑
│   ├── cli.py         # analyze/synth/build/adapt/run/demo/validate
│   ├── errors.py
│   ├── __init__.py
│   └── __main__.py    # python3 -m beatsync_openfilm
├── tests/             # 52 个测试，合成媒体 + 独立脉冲节拍夹具，不依赖外网/真素材
├── scripts/
│   └── e2e_dryrun.py  # 端到端干跑验收入口
├── examples/          # 本次真实验收产生的三份 JSON 样例 + acceptance
├── pyproject.toml
├── requirements.txt
├── README.md
└── ACCEPTANCE.md
```

## 环境（实测）

| 组件 | 实测版本 |
|---|---|
| macOS / 本机 | MacBook Air M4（本轮全程本机） |
| Python | 3.9.6 |
| librosa | 0.11.0 |
| numpy | 2.0.2 |
| scipy | 1.13.1 |
| soundfile | 0.13.1 |
| ffmpeg / ffprobe | 8.1.1 |
| node | v24.15.0（任务描述写 v22；实测 v24.15.0。本引擎不使用 node） |

安装依赖：

```bash
cd beatsync-openfilm
python3 -m pip install -r requirements.txt
```

如果环境里已经装好上述依赖，可直接运行。

> **本机 Numba 缓存兼容**：这台 Mac 的 Python 3.9 user-site 安装下，numba 默认缓存
> locator 会让 `librosa.load` 第一次调用报 `no locator available`。`audio.py` 在
> import librosa 之前把 `NUMBA_CACHE_DIR` 指到
> `$TMPDIR/beatsync-openfilm-numba`（可用同名环境变量覆盖）。首次节拍检测会触发
> JIT 编译，本机约 7 秒；之后同进程很快。

## 只读核对的契约（真实路径）

已逐一核对，未使用猜测路径：

| 契约 | 实际路径 |
|---|---|
| OpenFilm 项目页 | `<OpenFilm 项目目录>/film.html` |
| overlays 变体根目录 | `$BEATSYNC_OVERLAY_DIR/` |
| 16:9 tech-hud | `$BEATSYNC_OVERLAY_DIR/16x9-tech-hud/overlays.json` |
| 16:9 其它变体 | `16x9-douyin-punch/`、`16x9-vlog-clean/` |
| 9:16 变体 | `9x16-douyin-punch/`、`9x16-tech-hud/`、`9x16-vlog-clean/` |
| 已验证的帧制时间线 | `examples/openfilm_timeline.example.json` |

### `openfilm_timeline.json` 对齐的字段

```json
{
  "version": 1,
  "project": {"fps": 30, "aspect": "16:9", "w": 1920, "h": 1080},
  "bgm": {"src": "...", "bpm": 117.454, "in_f": 0, "out_f": 660,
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

适配器输出的 `clips[*]` **只有**上述 10 个键；`bgm.sections` 与 `packaging` 保持
空对象/空数组，和已验证样例一致。内部 `timeline.json` 额外带 `sections`、
`analysis`、`verify`，不会混入 OpenFilm 契约。

### `overlays.json` 对齐的字段

```json
{
  "version": 1,
  "aspect": "16:9",
  "skin": "tech-hud",
  "stage": {"width": 1920, "height": 1080},
  "duration": 22.0,
  "safe_area": {"left": 0.06, "right": 0.06, "top": 0.06, "bottom": 0.08},
  "slots": {
    "title_card":   {"start": 0.0, "end": 2.2, "kicker": "...", "title": "...", "subtitle": "..."},
    "subtitle":     {"cues": []},
    "chapter_callout": {"start": 14.96, "end": 19.8, "index": "01",
                        "chapter": "高潮", "note": "...", "note_start": 15.686, "note_end": 18.59},
    "ending_card":  {"start": 19.8, "end": 22.0, "kicker": "...", "title": "...", "subtitle": "..."}
  }
}
```

* 传入 `--overlay-template` 时，适配器**原样复制**模板的 `skin`、`stage`、
  `safe_area`、`aspect`，只替换 `duration` 和四个槽位；模板 stage 与项目尺寸不一致
  会直接报错，不会偷偷拉伸。
* 不传模板时使用内置默认值；16:9 为
  `0.06/0.06/0.06/0.08`，9:16 为 `0.08/0.10/0.14/0.22`（取自实际
  `9x16-tech-hud/overlays.json`）。
* 注意：`overlay.js` 的 9:16 `SAFE_DEFAULTS` 写的是 `right=0.14, top=0.10`，与
  已交付的 9:16 `overlays.json` 不同。本工具在模板模式以实际 JSON 为准；内置默认
  也按实际 JSON 复制，不按 JS 猜测。

### `film.html` 的作用

`film.html` 用 `at`（秒）、`src#t=in,out`、`speed`、`muted` 描述轨道，是 OpenFilm
项目页语义参考。本轮适配器按任务要求输出的是**已验证的 machine timeline +
overlays 契约**，不生成 `film.html`，也不调用 OpenFilm 渲染器。

## 快速开始

### 1. 一键合成 + 干跑

```bash
cd beatsync-openfilm
python3 -m beatsync_openfilm demo --out-dir work/demo
```

实测输出：

```text
[beatsync] demo ok: work/demo/acceptance.json
  bpm=117.454 shots=9 sections=3 total=22.000s on_beat=8/9 stage=1920x1080
```

产物：

```text
work/demo/
├── acceptance.json
├── media/
│   ├── bgm_120bpm_24s.wav
│   └── clips/clip_01.mp4 ... clip_04.mp4
├── stage/timeline.json
└── openfilm/
    ├── openfilm_timeline.json
    └── overlays.json
```

`demo` 会自动使用真实参考模板（若本机存在）来验证 stage/safe_area 对齐；不存在时
退回内置值并把模板字段写进 `acceptance.json` 的 `inputs.overlay_template`。

### 2. 分步用法（真实素材）

分析 BGM：

```bash
python3 -m beatsync_openfilm analyze \
  --bgm /path/to/bgm.wav \
  --out work/analysis.json \
  --start-bpm 83   # 可选：节拍检测起始 BPM 先验
```

生成内部 timeline（只读 ffprobe 素材，不转码）：

```bash
python3 -m beatsync_openfilm build \
  --bgm /path/to/bgm.wav \
  --clips-dir /path/to/timelapse_clips \
  --out-dir work/stage \
  --target-sec 45 \
  --fps 30 \
  --aspect 16:9 \
  --min-shot-sec 1.2 \
  --max-shot-sec 5.0
```

转换成 OpenFilm 可消费的两件套：

```bash
python3 -m beatsync_openfilm adapt \
  --timeline work/stage/timeline.json \
  --out-dir work/openfilm \
  --overlay-template "$BEATSYNC_OVERLAY_DIR/16x9-tech-hud/overlays.json" \
  --title "川西延时" \
  --title-kicker "BEATSYNC / 2026" \
  --ending-title "路上见"
```

一次完成 build + adapt：

```bash
python3 -m beatsync_openfilm run \
  --bgm /path/to/bgm.wav \
  --clips-dir /path/to/timelapse_clips \
  --out-dir work/film \
  --target-sec 45 \
  --max-shot-sec 5.0 \
  --section-subtitles \
  --overlay-template "$BEATSYNC_OVERLAY_DIR/9x16-tech-hud/overlays.json" \
  --aspect 9:16
```

> `--section-subtitles` 只用于演示/验收：按能量段自动生成“铺陈/推进/高潮”cue。
> 真实成片请用 `--cues cues.json` 提供自己的字幕，或省略以保持空 cues。

校验任意产物：

```bash
python3 -m beatsync_openfilm validate \
  --timeline work/film/timeline/timeline.json \
  --openfilm work/film/openfilm/openfilm_timeline.json \
  --overlays work/film/openfilm/overlays.json
```

### 3. 合成测试素材

```bash
# 24s、120 BPM、低/中/高三段能量的 WAV
python3 -m beatsync_openfilm synth --out work/test/bgm.wav --bpm 120 --duration 24

# 或直接用 Python API 生成 320x180 测试视频
python3 - <<'PY'
from pathlib import Path
from beatsync_openfilm.synth import synthesize_test_video
for i in range(4):
    synthesize_test_video(Path("work/test/clips") / f"clip_{i+1:02d}.mp4",
                          seconds=6, width=320, height=180, fps=30, index=i)
PY
```

### 4. 端到端干跑验收

```bash
python3 scripts/e2e_dryrun.py \
  --out-dir work/acceptance/e2e \
  --target-sec 22
```

成功的标志是最后一行 `E2E_OK`，退出码 0；详细 JSON 见
`work/acceptance/e2e/acceptance.json`。

## 算法与规则

### 音频分析（`audio.py`）

* 解码为 mono，默认 22050 Hz；RMS 用 2048 帧长、512 hop。
* dB 以峰值归一，截断到 -80 dB；再线性归一化到 `[0,1]`，做中值 + 均值平滑，
  默认 0.18s。
* 节拍：librosa `beat_track`（onset envelope），可用 `--start-bpm` 传入起始
  BPM 先验；检测结果若落在 60–125 BPM 之外，会用 onset 自相关、独立 onset
  对齐率和相邻 onset 间隔做倍频/半频折叠（如 161.5 → 80.75）。输出 BPM、
  节拍时间、onset 时间，以及 `tempo_confidence`、`tempo_diagnostics`、
  `beat_drift` 诊断字段；强拍取节拍位置上 onset strength 的前 35%（分位阈值
  0.65）。
* 峰谷：在平滑能量曲线上用 `scipy.signal.find_peaks` 找峰和谷，默认最小间隔
  0.8s、prominence 0.08。

### 能量分段（`segment.py`）

* 用全曲能量的 33%/66% 分位切成 `low/mid/high`，对离散标签做 0.45s 中值平滑，
  避免瞬态制造假切段。
* 太短的段（默认 < 2.0s，短曲会自动缩小）合并到能量更接近的邻段。
* 段边界优先吸附到最近的节拍；若谷值更近则用谷值（谷值有 0.035s 距离惩罚），
  吸附容差为 `max(0.06, 0.45 × 节拍中位间隔)`。
* 结果覆盖 `[0, BGM 时长]`，连续、无空洞。

### 镜头规划（`timeline.py`）

* 候选切点 = 节拍帧 + 终点；在候选点上做 DP，边权是
  `(镜头帧数 - 目标帧数) / 目标帧数` 的平方。
* 目标镜头长度：`low` 取 `min + 85% × span`，`mid` 取 50%，`high` 取 15%；
  也就是低能量长镜、高潮短镜。
* 高潮段切在强拍上时成本再乘 0.82，优先强拍。
* 内部切点必须落在节拍帧上；最后一条收在精确目标终点，允许非节拍
  （`tail_trim=true`，`verify.off_beat_shots` 会如实计数）。
* 素材按方向过滤（16:9 只用 landscape，9:16 只用 portrait），round-robin
  分配并顺序消耗；素材不够长时回卷，仍放不下则报错，不静默越界。
* `--speed` 表示 OpenFilm 的源播放倍速：源区间长度 = 时间线长度 × speed。
  例如 8x 延时素材要提供至少 `镜头时长 × 8` 的源区间。默认 1.0。

### 不变量（`verify`）

满足才返回退出码 0：

1. 首镜 `tl_at_f=0`；镜头首尾连续、零重叠；
2. 内部切点全部 on-beat（容差 0.5 帧）；末镜收在目标终点；
3. 非末镜满足 `min_shot_sec`/`max_shot_sec`（末镜允许尾截断）；
4. `src_in_f >= 0`、`src_out_f > src_in_f`、`src_out_f <= src_duration_f`；
5. 能量段连续覆盖，镜头方向与项目 aspect 一致；
6. OpenFilm 适配后的 `bgm.out_f == 最后一镜 tl_out_f`，`overlays.duration` 等于成片时长。

## 输出契约

### 内部 `timeline.json`（关键字段）

```json
{
  "version": 1,
  "kind": "beatsync.timeline",
  "project": {"fps": 30, "aspect": "16:9", "w": 1920, "h": 1080,
              "target_sec": 22.0, "requested_target_sec": 22.0},
  "planning": {"min_shot_sec": 1.2, "max_shot_sec": 4.0, "speed": 1.0,
               "min_section_sec": 2.0, "beat_tolerance_frames": 0.5},
  "bgm": {"src": "...", "duration_sec": 24.0, "sr": 22050, "bpm": 117.454,
          "beat_times": [...], "strong_beat_times": [...], "onset_count": 94},
  "analysis": {"hop_length": 512, "levels": {"q33": ..., "q66": ...},
               "peaks": [...], "valleys": [...], "peaks_count": 22, "valleys_count": 22},
  "assets": {"scanned": 4, "used": 4, "dropped_wrong_orientation": [],
             "clips": [...]},
  "sections": [{"index": 1, "start_sec": 0.0, "end_sec": 8.0341,
                "start_f": 0, "end_f": 241, "level": "low",
                "duration_sec": 8.0341, "mean_energy": ..., "peak_energy": ...}],
  "shots": [{"id": "s0001", "src": "...", "name": "...",
             "src_in_f": 0, "src_out_f": 106, "src_duration_f": 180,
             "tl_at_f": 0, "tl_out_f": 106, "speed": 1.0,
             "section_index": 1, "section_level": "low",
             "cut_beat_sec": 3.5333, "beat_aligned": true,
             "tail_trim": false, "energy": 0.41,
             "duration_sec": 3.5333}],
  "verify": {"ok": true, "errors": [], "total_f": 660, "total_sec": 22.0,
             "target_sec": 22.0, "shots": 9,
             "on_beat_shots": 8, "off_beat_shots": 1}
}
```

### OpenFilm 适配器

* `to_openfilm_timeline()`：内部 timeline -> 帧制强契约；`fade_out_f` 默认
  1.5s（可调），`render` 默认 h264/crf18/medium/yuv420p/aac 192k。
* `make_overlays()`：生成四槽位；章节槽位选能量最高的段，片尾槽位覆盖最后
  2.2s（短于 4.4s 时自适应）；常规时长下章节窗口截止在片尾开始处，极短成片
  窗口可能被迫重叠（校验仍会保证每个窗口合法）。
* `adapt_timeline()`：先校验内部 timeline，再写两文件；任何契约错误直接抛
  `ContractError`，CLI 返回 2。

## 测试与验收

全部测试真实执行，使用代码合成的音频/视频：

```bash
python3 -m pytest -v
# 52 passed in 2.34s
# exit 0
```

端到端：

```bash
python3 scripts/e2e_dryrun.py --out-dir work/acceptance/e2e --target-sec 22
# E2E_OK
# exit 0
```

CLI：

```bash
python3 -m beatsync_openfilm run \
  --bgm work/acceptance/e2e/media/bgm_120bpm_24s.wav \
  --clips-dir work/acceptance/e2e/media/clips \
  --out-dir work/acceptance/cli \
  --target-sec 22 --max-shot-sec 4.0 --section-subtitles \
  --overlay-template "$BEATSYNC_OVERLAY_DIR/16x9-tech-hud/overlays.json"
# exit 0

python3 -m beatsync_openfilm validate \
  --timeline work/acceptance/cli/timeline/timeline.json \
  --openfilm work/acceptance/cli/openfilm/openfilm_timeline.json \
  --overlays work/acceptance/cli/openfilm/overlays.json
# 三行 ok；exit 0
```

测试覆盖：

* BPM/节拍网格/强拍/能量包络/峰谷；静音与缺失文件；
* 独立 60/83/120 BPM 脉冲夹具、弱节奏包络、161.5→80.75 倍频折叠、
  onset 独立对齐率、tempo 置信度与节拍漂移字段；
* 分段覆盖、能量弧、节拍吸附、短段合并、平坦输入；
* DP 连续性、on-beat、min/max、素材越界、方向隔离、speed 源区间；
* OpenFilm 精确键集、帧连续性、overlays 槽位窗口、模板对齐、非法契约拒绝；
* 真实合成 mp4 的探测、CLI 全链路、16:9 与 9:16 端到端；
* 真实参考 overlays 模板（本机存在时）对齐测试。

## 边界与未验证项

* **不渲染视频**：本轮只交付 OpenFilm 消费所需的时间线/overlays 输入，
  没有调用 OpenFilm 0.2.7 做最终 4K 渲染；渲染结果未验收。
* **没有真实素材**：本机 T7 未挂载，`openfilm-ep1/assets` 是断链软链；端到端用
  320×180 合成 testsrc2 视频 + 合成 WAV。真实 4K 10-bit、旋转元数据、长素材
  吞吐未压测。
* **node 未使用**：任务环境里提供了 node v24.15.0，但本链路纯 Python/ffmpeg。
* **首次 JIT 约 7s**：librosa/numba 首次节拍检测有编译开销；这是启动成本，
  不是单曲处理时间。
* **`--speed` 不做自动调速**：需要用户提供足够长的源区间；不足会报错而不是
  悄悄改变切点。
* **短片的槽位可能重叠**：时长极短时标题/章节/片尾窗口无法完全错开；契约校验
  只保证窗口合法与章节-片尾不重叠（按当前实现），视觉层未做真实浏览器截图验收。
* **只在本机**：本工程全程离线运行，未连接任何外部算力或数据目录，
  未 push、未对外发信。

## 参考文件

* `film.html`：`<OpenFilm 项目目录>/film.html`
* overlay 变体：`$BEATSYNC_OVERLAY_DIR/`
* 已验证帧制契约：`examples/openfilm_timeline.example.json`
* 本工程样例：`examples/*.json`（本次真实验收输出，可直接对比字段）

## 许可

MIT（见 [LICENSE](LICENSE)）。依赖均为宽松许可（numpy BSD / scipy BSD / librosa ISC / soundfile BSD），
可放心用于下游工具，包括商业剪辑软件集成。
