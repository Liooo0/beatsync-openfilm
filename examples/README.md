# examples

## 30 秒跑起来

```bash
pip install -e .
python examples/quickstart_demo.py
```

不需要下载任何素材：BGM 用 numpy 合成（120 BPM 点击轨），素材用 ffmpeg 的
`testsrc2` 现场生成。全部产物落在临时目录，跑完自动清理。

它走的是完整链路——合成 → 分析 → 规划 → 生成契约 → 校验，最后打印一份能肉眼
对照的摘要：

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
```

想保留产物自己看：`python examples/quickstart_demo.py --out ./out --keep`。

需要 `ffmpeg` 在 PATH 里（合成测试视频用）。macOS `brew install ffmpeg`，
Debian/Ubuntu `sudo apt install ffmpeg`。

这个脚本同时被 `tests/test_quickstart_demo.py` 执行并断言，所以它是活的——
每次 CI 都会跑一遍，不会像纯文档那样悄悄过期。

## 静态参考产物

下面这几个 JSON 是从当前代码真实跑出来的输出副本，不是手写示意：

| 文件 | 来源 |
|---|---|
| `timeline.example.json` | `work/acceptance/cli/timeline/timeline.json` |
| `openfilm_timeline.example.json` | `work/acceptance/cli/openfilm/openfilm_timeline.json` |
| `overlays.example.json` | `work/acceptance/cli/openfilm/overlays.json` |
| `acceptance.example.json` | `work/acceptance/e2e/acceptance.json` |

它们对应：24s 合成 BGM（120 BPM）、4 条 6s 320×180 合成 H.264 素材、22s 成片、
30fps、16:9、tech-hud 模板。`bgm.bpm` 是 119.991——librosa 原始报值是 117.454，
经 tempo 精化后回到真实值（见 README 的 "Why not just use librosa's BPM?"）。

重新生成（在仓库根目录跑，产物路径保持相对）：

```bash
python scripts/e2e_dryrun.py --out-dir work/acceptance/e2e --target-sec 22
cp work/acceptance/e2e/stage/timeline.json          examples/timeline.example.json
cp work/acceptance/e2e/openfilm/openfilm_timeline.json examples/openfilm_timeline.example.json
cp work/acceptance/e2e/openfilm/overlays.json       examples/overlays.example.json
cp work/acceptance/e2e/acceptance.json              examples/acceptance.example.json
```

媒体文件没有放进 examples（二进制、可再生成）；字段和数值可直接与
`work/demo/` 下的新产物对比。
