# ACCEPTANCE — beatsync-openfilm（2026-11-30 本机）

本文件只记录**真实执行**过的命令、输出摘要和退出码。原始日志在
`work/acceptance/logs/`（`work/` 被 `.gitignore` 忽略，保留在本机供复核）。

## 0. 环境与契约路径核对

```bash
python3 - <<'PY'
import sys, librosa, numpy, scipy, soundfile
print("python", sys.version.split()[0])
print("librosa", librosa.__version__)
print("numpy", numpy.__version__)
print("scipy", scipy.__version__)
print("soundfile", soundfile.__version__)
PY
ffmpeg -version | head -1
ffprobe -version | head -1
node -v
```

实测输出（`work/acceptance/logs/environment.log`，exit 0）：

```text
python 3.9.6
librosa 0.11.0
numpy 2.0.2
scipy 1.13.1
soundfile 0.13.1
ffmpeg version 8.1.1 ...
ffprobe version 8.1.1 ...
v24.15.0
```

契约路径发现（只读）：

```bash
find $BEATSYNC_OVERLAY_DIR \
  -maxdepth 3 -name overlays.json -print | sort
```

输出 6 条，`overlays_find_exit=0`：

```text
.../16x9-douyin-punch/overlays.json
.../16x9-tech-hud/overlays.json
.../16x9-vlog-clean/overlays.json
.../9x16-douyin-punch/overlays.json
.../9x16-tech-hud/overlays.json
.../9x16-vlog-clean/overlays.json
```

另外核对了：

```text
<OpenFilm 项目目录>/film.html                          # 存在，3229 bytes
examples/openfilm_timeline.example.json  # 存在，5565 bytes
```

## 1. 单元/集成测试

```bash
cd beatsync-openfilm
python3 -m pytest -q
```

真实输出（`work/acceptance/logs/pytest.log`）：

```text
.......................................                                  [100%]
41 passed in 1.87s
pytest_exit=0
```

退出码：**0**。

覆盖范围：音频 BPM/节拍/强拍/能量/峰谷、静音与缺失文件、能量分段与吸附、DP
规划连续性/on-beat/min-max/素材越界/方向隔离/speed、OpenFilm 精确键集与帧连续、
overlays 槽位窗口与模板对齐、非法契约拒绝、CLI 全链路、16:9 与 9:16 合成视频
端到端，以及 `examples/` 下三份 JSON 与 live 校验器的一致性。

## 2. 端到端干跑验收（合成音频 + 合成视频）

```bash
python3 scripts/e2e_dryrun.py \
  --out-dir work/acceptance/e2e \
  --target-sec 22
```

真实输出（`work/acceptance/logs/e2e.log`，完整 JSON 见
`work/acceptance/e2e/acceptance.json`）：

```text
{
  "ok": true,
  "checks": {
    "timeline_verify_ok": true,
    "openfilm_contract_ok": true,
    "overlays_contract_ok": true
  },
  "summary": {
    "bpm": 117.454,
    "shots": 9,
    "sections": 3,
    "total_sec": 22.0,
    "total_f": 660,
    "on_beat_shots": 8,
    "off_beat_shots": 1,
    "stage": {"width": 1920, "height": 1080},
    "safe_area": {"left": 0.06, "right": 0.06, "top": 0.06, "bottom": 0.08},
    "skin": "tech-hud"
  },
  "inputs": {
    "bgm": "work/acceptance/e2e/media/bgm_120bpm_24s.wav",
    "clips_dir": "work/acceptance/e2e/media/clips",
    "clips": 4,
    "overlay_template": ".../overlay-ab/16x9-tech-hud/overlays.json"
  },
  "outputs": {
    "timeline": "work/acceptance/e2e/stage/timeline.json",
    "openfilm_timeline": "work/acceptance/e2e/openfilm/openfilm_timeline.json",
    "overlays": "work/acceptance/e2e/openfilm/overlays.json",
    "acceptance": "work/acceptance/e2e/acceptance.json"
  }
}
E2E_OK
e2e_exit=0
```

退出码：**0**。

输入是代码合成：24s、120 BPM、低/中/高三段能量的 WAV；4 条 6s、320×180、
30fps 的 testsrc2 H.264 视频。没有使用真实 T7 素材。

## 3. CLI build + adapt 全链路

```bash
python3 -m beatsync_openfilm run \
  --bgm work/acceptance/e2e/media/bgm_120bpm_24s.wav \
  --clips-dir work/acceptance/e2e/media/clips \
  --out-dir work/acceptance/cli \
  --target-sec 22 --fps 30 --aspect 16:9 \
  --min-shot-sec 1.2 --max-shot-sec 4.0 \
  --section-subtitles \
  --overlay-template "$BEATSYNC_OVERLAY_DIR/16x9-tech-hud/overlays.json"
```

真实输出（`work/acceptance/logs/cli_run.log`）：

```text
[beatsync] timeline: work/acceptance/cli/timeline/timeline.json
  bpm=117.454 sections=3 shots=9 total=22.000s/660f on_beat=8/9 verify=ok
[beatsync] openfilm_timeline: work/acceptance/cli/openfilm/openfilm_timeline.json
[beatsync] overlays:          work/acceptance/cli/openfilm/overlays.json
cli_run_exit=0
```

退出码：**0**。

## 4. 三份产物契约校验

```bash
python3 -m beatsync_openfilm validate \
  --timeline work/acceptance/cli/timeline/timeline.json \
  --openfilm work/acceptance/cli/openfilm/openfilm_timeline.json \
  --overlays work/acceptance/cli/openfilm/overlays.json
```

真实输出（`work/acceptance/logs/cli_validate.log`）：

```text
[beatsync] timeline work/acceptance/cli/timeline/timeline.json: ok
[beatsync] openfilm_timeline work/acceptance/cli/openfilm/openfilm_timeline.json: ok
[beatsync] overlays work/acceptance/cli/openfilm/overlays.json: ok
cli_validate_exit=0
```

退出码：**0**。

## 5. 静态编译检查

```bash
python3 -m compileall -q -b beatsync_openfilm tests scripts
```

真实输出（`work/acceptance/logs/compile.log`）：

```text
compile_exit=0
```

退出码：**0**。

> 直接 `python3 -m compileall`（不带 `-b`）会尝试写
> `~/Library/Caches/com.apple.python/...`，在当前文件沙箱下被拒绝；这不是代码
> 语法错误。本验收使用 `-b` 把 `.pyc` 写进工作区，因此真实通过。

## 6. 产物摘要

`work/acceptance/cli/`：

```text
timeline/timeline.json
openfilm/openfilm_timeline.json
openfilm/overlays.json
```

关键数字：

* BGM 检出 BPM：`117.454`（合成音频标称 120 BPM；librosa 的结果，属预期范围）
* 能量段：3（低/中/高）
* 镜头：9
* 成片：22.000s = 660 帧 @ 30fps
* on-beat 内部切点：8/9（最后 1 条是收尾终点，允许 off-beat）
* OpenFilm：`bgm.out_f=660`，`clips[-1].tl_out_f=660`，9 条帧区间首尾相接
* overlays：`stage=1920x1080`，`safe_area=0.06/0.06/0.06/0.08`，`duration=22.0`，
  `skin=tech-hud`；槽位窗口通过 overlay.js 同构校验

样例已复制到 `examples/`：

```text
examples/timeline.example.json
examples/openfilm_timeline.example.json
examples/overlays.example.json
examples/acceptance.example.json
```

## 7. 未验证 / 边界

* **未调用 OpenFilm 渲染器**，未生成/验收最终 MP4；本轮只验证“可消费输入”契约。
* **未使用真实 4K/T7 素材**：T7 未挂载，openfilm-ep1/assets 为断链软链；真实
  旋转元数据、10-bit、长素材吞吐未压测。
* **未做浏览器截图验收**：overlays 只按 overlay.js 规则做窗口/文本/重叠校验，
  没有实际打开 overlay.html 看视觉。
* **node 未使用**：本链路纯 Python + ffmpeg。
* 全程离线：未连接任何外部算力或数据目录、未 push、未对外发信。

## 8. BPM 倍频/半频修复复测（2026-12-01，分支 `fix/beatsync-bpm-20261201`）

本轮改动：`detect_beats(..., start_bpm=None)` 透传 librosa 先验；对落在
60–125 BPM 之外的检测结果，用 onset 自相关 + 独立 onset 对齐率 + 相邻 onset
间隔做倍频/半频折叠；analysis JSON 增加 `tempo_confidence`、
`tempo_diagnostics`、`beat_drift`；CLI `analyze/build/run` 增加 `--start-bpm`。

测试：

```bash
python3 -m pytest -v
```

真实输出：

```text
collected 52 items
...
============================== 52 passed in 2.34s ==============================
pytest_exit=0
```

端到端干跑：

```bash
python3 -m beatsync_openfilm demo --out-dir /tmp/beatsync-fix-demo --target-sec 22
```

```text
[beatsync] demo ok: /tmp/beatsync-fix-demo/acceptance.json
  bpm=117.454 shots=9 sections=3 total=22.000s on_beat=8/9 stage=1920x1080
demo_exit=0
```

两首真实曲只读复测（未修改、未移动源文件）：

| 曲目 | 修复前 BPM（已知基线） | 修复后 BPM | 折叠 | 置信度 | onset 对齐 |
|---|---|---|---|---|---|
| Yesterday Once More - Carpenters_01.wav | 161.499 | **80.750** | 0.5× | 0.435 | 0.320 |
| Attention.flac | 117.454 | **117.454** | 1.0×（已在区间内） | 0.722 | 0.744 |

```bash
python3 -m beatsync_openfilm analyze \
  --bgm "<你的 BGM>.wav" \
  --out /tmp/beatsync-yesterday-after.json
# exit 0

python3 -m beatsync_openfilm analyze \
  --bgm "<你的 BGM>.flac" \
  --out /tmp/beatsync-attention-after.json
# exit 0
```

未验证项：真实曲只做了 `analyze`，没有在它们上面跑 `build/run` 或 OpenFilm
渲染；`Attention.flac` 本身已在 60–125 BPM 区间内，折叠逻辑不会改它的 BPM。
