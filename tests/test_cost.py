"""Four changes to lower costs on both sides: the brief-review prompt, run --continue, verify, pack."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase


class PromptTest(DispatchTestCase):
    def test_brief_prompt(self):
        self.assertIn("Order by impact, largest first", d.BRIEF_REVIEW_PROMPT)
        self.assertIn("Write the whole file with a single write", d.BRIEF_REVIEW_PROMPT)
        self.assertLess(d.BRIEF_REVIEW_PROMPT.index("do not edit it again"),
                        d.BRIEF_REVIEW_PROMPT.index("Stop once you have written it"))


class ContinueTest(DispatchTestCase):
    def run_mocked(self, argv):
        with mock.patch.object(d, "run_check", return_value=True), mock.patch.object(d, "git"), \
             mock.patch.object(d, "run_agent",
                               return_value={"why": "finished", "cny": 0.04, "sec": 4, "session": "s-1"}) as rd, \
             mock.patch.object(d, "_start_next_queued"):
            code, out, err = self.cli(argv)
        return code, err, rd

    def test_continue_uses_last_task_session(self):
        self.mk_task("t", runs=[{"stage": "brief", "session": "s-brief", "cny": 0.1},
                                {"stage": "task", "session": "s-1", "cny": 1.0}])
        code, err, rd = self.run_mocked(["run", "t", "--continue", "D3 判对了，重判"])
        self.assertEqual(code, 0, err)
        self.assertEqual(rd.call_args.kwargs["session"], "s-1")
        self.assertEqual(rd.call_args.args[1], "D3 判对了，重判")
        t = json.loads((self.harness / "t" / "task.json").read_text(encoding="utf-8"))
        self.assertEqual(t["runs"][-1]["stage"], "continue")
        self.assertEqual(t["runs"][-1]["continued_from"], "s-1")

    def test_continue_refusals(self):
        self.mk_task("only-brief", runs=[{"stage": "brief", "session": "s-brief", "cny": 0.1}])
        self.assertEqual(self.run_mocked(["run", "only-brief", "--continue", "x"])[0], 2)
        self.mk_task("t2", runs=[{"stage": "task", "session": "s-1", "cny": 1.0}])
        self.assertEqual(self.run_mocked(["run", "t2", "--continue", "x", "--brief-review"])[0], 2)
        self.assertEqual(self.run_mocked(["run", "t2", "--continue", "  "])[0], 2)

    def test_run_agent_passes_session_and_records_it(self):
        self.mk_task("t3", "new", model="flash", cap=5.0)
        run_dir = self.runs_dir / "t3-20261111-000000"
        run_dir.mkdir(parents=True)
        adapter = d.get_adapter("deepseek")
        launch = d.adapters.Launch(argv=["dsh", "--session-id", "s-old", "--json", "-"], env={}, stdin="补充")

        class FakeProc:
            returncode = 0
            pid = 999999

            def __init__(self):
                self.stdin = mock.MagicMock()
                self.stderr = iter(["dsh: a warning\n"])
                self.stdout = iter([json.dumps({"type": "session", "sessionId": "s-new"}) + "\n",
                                    json.dumps({"type": "final", "sessionId": "s-new"}) + "\n"])

            def wait(self, timeout=None):
                return 0

            def poll(self):
                return 0

            def terminate(self):
                pass

        captured = {}

        def fake_popen(cmd, *a, **k):
            # run_agent opens stdout/stderr as real files; close them to avoid a ResourceWarning.
            for name in ("stdout", "stderr"):
                f = k.get(name)
                if f is not None and hasattr(f, "close"):
                    f.close()
            if cmd and cmd[0] == "/usr/bin/sandbox-exec":
                return FakeProc()
            return mock.MagicMock()

        def fake_prepare(ctx):
            captured["session"] = ctx.session
            return launch

        task = d.load_task("t3")
        with mock.patch.object(adapter, "prepare", side_effect=fake_prepare), \
             mock.patch.object(d.subprocess, "Popen", side_effect=fake_popen), \
             mock.patch.object(d, "_sandboxed_here", return_value=[]), \
             mock.patch.object(d.time, "sleep"):
            result = d.run_agent(task, "补充", run_dir, session="s-old")
        self.assertEqual(captured["session"], "s-old")
        self.assertEqual(result["session"], "s-new")
        self.assertEqual((run_dir / "stderr.log").read_text(encoding="utf-8"), "dsh: a warning\n")


REPORT = """# 体检报告

## 一、文档问题

| 编号 | 类型 | 文件和位置 | 原文摘录 | 问题是什么 | 建议怎么改 | 把握 |
|---|---|---|---|---|---|---|
| 1 | 过时 | a.md | 「现状：还没开始写代码」 | x | y | 高 |
| 2 | 冲突或矛盾 | a.md | 「第一处说法 A」……「第二处说法 B」 | x | y | 中 |
| 3 | 缺口 | b.md | （缺口，无原文）锚点：「下一步是上架」 | x | y | 低 |
| 4 | 错误 | b.md | 「这一行有竖线 \\| 在里面」 | x | y | 高 |

## 二、计划问题

1. 计划漏了一步
   原文（b.md）：「下一步是上架」
- 原文（a.md）：「这句话材料里没有」
"""


class VerifyTest(DispatchTestCase):
    def setUp(self):
        super().setUp()
        ws = self.mk_task("v")
        m = ws / "材料"
        m.mkdir()
        (m / "a.md").write_text("现状：还没开始写代码。\n第一处说法 A，后面很多字。第二处说法 B。\n", encoding="utf-8")
        (m / "b.md").write_text("下一步是上架。\n这一行有竖线 | 在里面\n", encoding="utf-8")
        (ws / "体检报告.md").write_text(REPORT, encoding="utf-8")

    def test_table_and_evidence_lines(self):
        quotes = d.extract_quotes(REPORT)
        self.assertIn("这句话材料里没有", quotes)
        code, out, _ = self.cli(["verify", "v"])
        self.assertEqual(code, 1)
        self.assertIn("核对摘录 7 处", out)
        self.assertIn("搜不到 1 处", out)
        self.assertIn("这句话材料里没有", out)

    def test_all_found_exit_zero_and_negative_control(self):
        ws = self.harness / "v"
        (ws / "体检报告.md").write_text(REPORT.replace("- 原文（a.md）：「这句话材料里没有」\n", ""), encoding="utf-8")
        self.assertEqual(self.cli(["verify", "v"])[0], 0)
        (ws / "体检报告.md").write_text(
            REPORT.replace("还没开始", "已经开始").replace("- 原文（a.md）：「这句话材料里没有」\n", ""),
            encoding="utf-8")
        code, out, _ = self.cli(["verify", "v"])
        self.assertEqual(code, 1)
        self.assertIn("已经开始", out)

    def test_report_choice(self):
        ws = self.harness / "v"
        (ws / "体检报告.md").rename(ws / "其他.md")
        (ws / "报告.md").write_text("x", encoding="utf-8")
        self.assertEqual(self.cli(["verify", "v"])[0], 2)          # two candidate reports: one must be named
        self.assertEqual(self.cli(["verify", "v", "其他.md"])[0], 1)

    def test_default_report_names(self):
        ws = self.harness / "v"
        (ws / "notes.md").write_text("x", encoding="utf-8")
        code, out, _ = self.cli(["verify", "v"])                 # an older workspace's report name is still found
        self.assertEqual(code, 1)
        self.assertIn("核对摘录 7 处", out)
        (ws / "体检报告.md").rename(ws / "report.md")
        code, out, _ = self.cli(["verify", "v"])                 # report.md is the default in Chinese too
        self.assertEqual(code, 1)
        self.assertIn("核对摘录 7 处", out)


class PackTest(DispatchTestCase):
    def setUp(self):
        super().setUp()
        src = self.pack_root / "05-Dev" / "Proj"
        for rel, text in (("PROJECT.md", "p"), ("code.py", "c"), ("backtest/cost.csv", "私"),
                          ("data/raw/A.csv", "a"), ("data/raw/B.csv", "b"), ("x/_Archive/old.md", "o"),
                          ("run.log", "l"),
                          ("book.md", "开头\n- 正文中穿插三种提示框：\n\n> [!tip] 与你的关联\n> 介绍\n\n正文\n\n> [!tip] 与你的关联\n> 私人\n> 两行\n\n结尾\n")):
            p = src / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        self.mk_task("t")
        self.packs_dir.mkdir()
        self.rule = {"source": "05-Dev/Proj", "dest": "Proj", "exclude": ["backtest/", "data/raw/", "_Archive/", "*.log"],
                     "samples": {"data/raw/": ["A.csv"]},
                     "transforms": [{"type": "drop_block", "file": "book.md", "start": "> [!tip] 与你的关联"},
                                    {"type": "replace", "file": "book.md", "old": "三种提示框", "new": "两种提示框"}],
                     "change_list": "少给了 backtest/。", "screened": "2026-11-11",
                     "known": ["PROJECT.md", "code.py", "data", "x", "book.md"]}
        self.write_rule()

    def write_rule(self):
        (self.packs_dir / "proj.json").write_text(json.dumps(self.rule, ensure_ascii=False), encoding="utf-8")

    def test_pack_copies_filters_transforms(self):
        code, out, err = self.cli(["pack", "t", "proj"])
        self.assertEqual(code, 0, err)
        dest = self.harness / "t" / "材料" / "Proj"
        got = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())
        self.assertEqual(got, ["PROJECT.md", "book.md", "code.py", "data/raw/A.csv"])
        book = (dest / "book.md").read_text(encoding="utf-8")
        self.assertNotIn("与你的关联", book)
        self.assertNotIn("私人", book)
        self.assertIn("两种提示框", book)
        self.assertIn("正文", book)
        self.assertIn("结尾", book)
        self.assertIn("少给了 backtest/", out)
        # the source file was not changed
        self.assertIn("与你的关联", (self.pack_root / "05-Dev/Proj/book.md").read_text(encoding="utf-8"))

    def test_new_unscreened_item_stops(self):
        (self.pack_root / "05-Dev/Proj/新方案.md").write_text("n", encoding="utf-8")
        code, _, err = self.cli(["pack", "t", "proj"])
        self.assertEqual(code, 2)
        self.assertIn("新方案.md", err)
        self.assertNotIn("backtest", err)
        self.assertNotIn("run.log", err)
        del self.rule["known"]
        self.write_rule()
        code, _, err = self.cli(["pack", "t", "proj"])
        self.assertEqual(code, 2)
        self.assertIn("缺 known", err)

    def test_stale_transform_and_missing_sample_stop(self):
        self.rule["transforms"] = [{"type": "replace", "file": "book.md", "old": "不存在的字", "new": "x"}]
        self.write_rule()
        with self.assertRaises(ValueError):
            self.cli(["pack", "t", "proj"])
        self.rule["transforms"] = []
        self.rule["samples"] = {"data/raw/": ["Z.csv"]}
        self.write_rule()
        self.assertEqual(self.cli(["pack", "t", "proj"])[0], 2)


class CostRound2Test(DispatchTestCase):
    """Second round, 2026-11-23: workspace rules, reasoning effort, peak hours need a reason."""

    def test_agents_template_rules(self):
        for text in ("Spend context carefully", "first save the page body to a file", "a few sentences per item"):
            self.assertIn(text, d.AGENTS_TEMPLATE)

    def test_model_patch_effort(self):
        import adapters.deepseek as deepseek
        self.assertIn("reasoningEffort: low", deepseek.model_patch("flash", "low"))
        self.assertIn("reasoningEffort: high", deepseek.model_patch("pro"))

    def run_mocked(self, argv, peak):
        with mock.patch.object(d.get_adapter("deepseek"), "is_peak", return_value=peak), \
             mock.patch.object(d, "run_check", return_value=True), \
             mock.patch.object(d, "git"), mock.patch.object(d, "_start_next_queued"), \
             mock.patch.object(d, "run_agent", return_value={"why": "finished", "cny": 0.1, "sec": 1}) as rd:
            code, _, err = self.cli(argv)
        return code, err, rd

    def test_peak_needs_urgent_reason(self):
        self.mk_task("t", "new")
        code, err, rd = self.run_mocked(["run", "t"], peak=True)
        self.assertEqual(code, 2)
        self.assertIn("queue", err)
        rd.assert_not_called()
        code, err, rd = self.run_mocked(["run", "t", "--urgent", "用户在等结果"], peak=True)
        self.assertEqual(code, 0, err)
        t = json.loads((self.harness / "t" / "task.json").read_text(encoding="utf-8"))
        self.assertEqual(t["runs"][-1]["urgent"], "用户在等结果")

    def test_peak_brief_and_offpeak_ok_and_effort_passed(self):
        self.mk_task("t", "new")
        self.assertEqual(self.run_mocked(["run", "t", "--brief-review"], peak=True)[0], 0)
        code, err, rd = self.run_mocked(["run", "t", "--effort", "low"], peak=False)
        self.assertEqual(code, 0, err)
        self.assertEqual(rd.call_args.kwargs["effort"], "low")

    def test_brief_defaults_to_low(self):
        self.mk_task("t", "new")
        code, err, rd = self.run_mocked(["run", "t", "--brief-review"], peak=False)
        self.assertEqual(code, 0, err)
        self.assertEqual(rd.call_args.kwargs["effort"], "low")
        code, err, rd = self.run_mocked(["run", "t", "--brief-review", "--effort", "high"], peak=False)
        self.assertEqual(rd.call_args.kwargs["effort"], "high")


if __name__ == "__main__":
    unittest.main()
