"""一键演示脚本的测试。

``examples/quickstart_demo.py`` 是对外门面：陌生人 clone 下来照着跑，看到的第一
个东西就是它。所以它不能只是「文档里说能跑」——这里真的执行它，断言它产出的
结构正确、契约通过、切点踩拍。

脚本本身不是包的一部分（不在 ``beatsync_openfilm/`` 里），用 importlib 从文件
路径加载。
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
DEMO_PATH = REPO_ROOT / "examples" / "quickstart_demo.py"


@pytest.fixture(scope="module")
def demo_module():
    assert DEMO_PATH.is_file(), "examples/quickstart_demo.py 必须存在"
    spec = importlib.util.spec_from_file_location("quickstart_demo", DEMO_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def demo_run(demo_module, tmp_path_factory: pytest.TempPathFactory):
    """跑一次完整的 demo，整个模块共用（合成 + 分析约 3 秒）。"""
    out = tmp_path_factory.mktemp("quickstart")
    return demo_module.run(out_root=out), out


class TestDemoOutput:
    def test_returns_summary_with_expected_keys(self, demo_run):
        summary, _ = demo_run
        for key in ("shots", "total_frames", "fps", "on_beat", "bpm", "beats",
                    "openfilm_ok", "overlays_ok", "paths"):
            assert key in summary, key

    def test_detects_the_synthesized_tempo(self, demo_run):
        """演示用的是 120 BPM 合成 BGM，检出值必须对得上。"""
        summary, _ = demo_run
        assert summary["bpm"] == pytest.approx(120.0, abs=0.5), summary["bpm"]
        assert summary["beats"] > 20

    def test_produces_a_usable_shot_plan(self, demo_run):
        summary, _ = demo_run
        assert summary["shots"] >= 2
        assert summary["total_frames"] > 0
        assert summary["fps"] == 30

    def test_most_cuts_land_on_beats(self, demo_run):
        """演示的卖点就是「切点踩在拍上」，不能只是能跑。

        3/4 是实测值；留一点余量到 2/4，避免不同 librosa 版本的帧级差异让 CI
        抖动，但低于这个数就说明规划器真的坏了。
        """
        summary, _ = demo_run
        assert summary["on_beat"] >= max(2, summary["shots"] // 2), summary

    def test_both_contracts_validate(self, demo_run):
        summary, _ = demo_run
        assert summary["openfilm_ok"] is True
        assert summary["overlays_ok"] is True

    def test_writes_both_contract_files(self, demo_run):
        summary, out = demo_run
        of = Path(summary["paths"]["openfilm_timeline"])
        ov = Path(summary["paths"]["overlays"])
        assert of.is_file() and ov.is_file(), (of, ov)
        assert of.parent == out / "output", (of.parent, out)

        of_doc = json.loads(of.read_text(encoding="utf-8"))
        ov_doc = json.loads(ov.read_text(encoding="utf-8"))
        assert of_doc["version"] == 1
        assert set(of_doc) >= {"version", "project", "bgm", "clips", "packaging", "render"}
        assert ov_doc["version"] == 1
        assert set(ov_doc) >= {"version", "aspect", "skin", "stage", "duration",
                               "safe_area", "slots"}

    def test_total_duration_matches_the_target(self, demo_run):
        summary, _ = demo_run
        expected = int(round(12.0 * summary["fps"]))
        assert summary["total_frames"] == expected, summary["total_frames"]


class TestDemoCli:
    def test_main_returns_zero_on_success(self, demo_module, tmp_path, capsys):
        rc = demo_module.main(["--out", str(tmp_path / "cli")])
        out = capsys.readouterr().out
        assert rc == 0, out
        assert "一键演示" in out
        assert "✅ 通过" in out

    def test_prints_human_readable_cut_table(self, demo_module, tmp_path, capsys):
        demo_module.main(["--out", str(tmp_path / "table")])
        out = capsys.readouterr().out
        assert "切点（秒 → 帧）" in out
        assert "踩在拍上" in out
        assert "成片时长" in out

    def test_output_dir_is_reused_not_duplicated(self, demo_module, tmp_path):
        out = tmp_path / "reuse"
        demo_module.run(out_root=out)
        demo_module.run(out_root=out)
        produced = sorted(p.name for p in (out / "output").iterdir())
        assert produced == ["openfilm_timeline.json", "overlays.json"], produced

    def test_does_not_write_into_the_repo(self, demo_module, tmp_path, monkeypatch):
        """默认不传 --out 时必须落在临时目录，跑完清理，仓库里不许多出文件。"""
        before = {p.name for p in REPO_ROOT.iterdir()}
        summary = demo_module.run()
        after = {p.name for p in REPO_ROOT.iterdir()}
        assert before == after, "演示不该往仓库根目录写东西"
        assert not Path(summary["root"]).exists(), "临时目录应当已被清理"
