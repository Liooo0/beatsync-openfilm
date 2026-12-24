# examples

这些 JSON 是 2026-11-30 本机真实验收的输出副本，不是手写示意：

| 文件 | 来源 |
|---|---|
| `timeline.example.json` | `work/acceptance/cli/timeline/timeline.json` |
| `openfilm_timeline.example.json` | `work/acceptance/cli/openfilm/openfilm_timeline.json` |
| `overlays.example.json` | `work/acceptance/cli/openfilm/overlays.json` |
| `acceptance.example.json` | `work/acceptance/e2e/acceptance.json` |

它们对应：24s 合成 BGM（标称 120 BPM，检出 117.454）、4 条 6s 320×180 合成
H.264 素材、22s 成片、30fps、16:9、tech-hud 模板。重新生成：

```bash
cd beatsync-openfilm
python3 -m beatsync_openfilm demo --out-dir work/demo
```

媒体文件没有放进 examples（二进制、可再生成）；字段和数值可直接与
`work/demo/` 下的新产物对比。真实参考模板路径记录在 `README.md` 与
`acceptance.example.json` 的 `inputs.overlay_template` 中。
