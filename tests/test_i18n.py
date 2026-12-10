"""English-mode coverage, reading old Chinese workspaces, and empty-template checks for both languages."""
import io
import json
import re
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase

CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")


def has_cjk(text):
    return bool(CJK_RE.search(text))


class EnglishTestCase(DispatchTestCase):
    """Runs with language "en" and an English writing-standard fixture."""

    def setUp(self):
        super().setUp()
        d.LANG = "en"
        self.writing_file.write_text("## Writing standard\nWrite plainly.\n", encoding="utf-8")

    def assert_no_cjk(self, text, where="output"):
        self.assertFalse(has_cjk(text), f"CJK found in {where}: {text[:300]!r}")

    def fill(self, name):
        (self.harness / name / "TASK.md").write_text(
            "# Task:\n\n## 1. Purpose\nA real purpose, not the empty template.\n", encoding="utf-8")

    def finished(self, **kw):
        result = {"why": "finished", "model": "flash", "cost": 0.1, "sec": 1,
                  "tokens": 0, "searches": 0, "tools": {}, "rc": 0,
                  "at": d.now_local("%Y-%m-%d %H:%M")}
        result.update(kw)
        return result

    def run_mocked(self, argv, result=None):
        with mock.patch.object(d, "run_check", return_value=True), \
             mock.patch.object(d, "git"), \
             mock.patch.object(d, "run_agent", return_value=(result or self.finished())), \
             mock.patch.object(d, "_start_next_queued"):
            return self.cli(argv)


class EnglishHelpTest(EnglishTestCase):
    def test_help_has_no_cjk(self):
        subcommands = list(d.build_parser()._subparsers._group_actions[0].choices)
        for name in subcommands:
            out = io.StringIO()
            with redirect_stdout(out):
                try:
                    d.build_parser().parse_args([name, "--help"])
                except SystemExit:
                    pass
            self.assert_no_cjk(out.getvalue(), f"{name} --help")
        top = io.StringIO()
        with redirect_stdout(top):
            try:
                d.build_parser().parse_args(["--help"])
            except SystemExit:
                pass
        self.assert_no_cjk(top.getvalue(), "top-level --help")


class EnglishCommandTest(EnglishTestCase):
    def test_new(self):
        code, out, err = self.cli(["new", "t1"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)
        ws = self.harness / "t1"
        for name in ("TASK.md", "AGENTS.md", "START.md", "writing-standard.md"):
            self.assertTrue((ws / name).exists(), name)
            self.assert_no_cjk((ws / name).read_text(encoding="utf-8"), name)
        self.assertFalse((ws / "写作标准.md").exists())

    def test_check(self):
        self.new_task("t1")
        code, out, err = self.cli(["check", "t1"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)
        self.assertIn("scan passed", out)

    def test_run(self):
        self.new_task("t1")
        self.fill("t1")
        code, out, err = self.run_mocked(["run", "t1"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)
        self.assert_no_cjk(err)

    def test_run_brief_review(self):
        self.new_task("t1")
        self.fill("t1")
        code, out, err = self.run_mocked(["run", "t1", "--brief-review"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)
        self.assert_no_cjk(err)

    def test_run_continue(self):
        self.new_task("t1")
        self.fill("t1")
        self.set_task("t1", runs=[{"stage": "task", "session": "s-1", "cost": 1.0}])
        code, out, err = self.run_mocked(["run", "t1", "--continue", "keep going"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)
        self.assert_no_cjk(err)

    def test_run_manual(self):
        self.new_task("t1")
        self.fill("t1")
        (self.harness / "t1" / "materials").mkdir()
        (self.harness / "t1" / "materials" / "a.md").write_text("material A\n", encoding="utf-8")
        code, out, err = self.cli(["run", "t1", "--manual"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)
        self.assert_no_cjk(err)
        paste = Path(d.load_task("t1")["run_dir"]) / "paste.md"
        self.assert_no_cjk(paste.read_text(encoding="utf-8"), "paste.md")
        self.assertIn("===== materials/a.md =====", paste.read_text(encoding="utf-8"))

    def test_submit(self):
        self.new_task("t1")
        self.fill("t1")
        self.cli(["run", "t1", "--manual"])
        result = self.tmp / "result.txt"
        result.write_text("===== out.md =====\ndeliverable\n", encoding="utf-8")
        code, out, err = self.cli(["submit", "t1", str(result)])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)
        self.assert_no_cjk(err)
        self.assertEqual((self.harness / "t1" / "out.md").read_text(encoding="utf-8"), "deliverable\n")

    def test_verify(self):
        self.new_task("t1")
        self.fill("t1")
        ws = self.harness / "t1"
        (ws / "materials").mkdir()
        (ws / "materials" / "a.md").write_text("status: not started yet.\n", encoding="utf-8")
        (ws / "report.md").write_text("| # | Quote | Problem |\n|---|---|---|\n| 1 | status: not started yet | vague |\n", encoding="utf-8")
        code, out, err = self.cli(["verify", "t1"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)

    def test_pack(self):
        self.new_task("t1")
        src = self.pack_root / "proj"
        src.mkdir(parents=True)
        (src / "a.md").write_text("content\n", encoding="utf-8")
        self.packs_dir.mkdir()
        (self.packs_dir / "proj.json").write_text(json.dumps(
            {"source": "proj", "dest": "Proj", "exclude": [], "samples": {},
             "transforms": [], "change_list": "changed x.", "screened": "2026-11-11",
             "known": ["a.md"]}), encoding="utf-8")
        code, out, err = self.cli(["pack", "t1", "proj"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)
        self.assertTrue((self.harness / "t1" / "materials" / "Proj" / "a.md").exists())

    def test_queue(self):
        self.new_task("t1")
        self.fill_task("t1")
        code, out, err = self.cli(["queue", "t1"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)

    def test_run_due(self):
        self.new_task("t1")
        self.set_task("t1", status="queued", queued_at="2026-11-06 10:00:00")
        with mock.patch.object(d.get_adapter("deepseek"), "minutes_to_peak", return_value=600), \
             mock.patch.object(d.subprocess, "Popen") as popen:
            code, out, err = self.cli(["run-due"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)
        popen.assert_called_once()

    def test_status(self):
        self.new_task("t1")
        code, out, err = self.cli(["status"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)

    def test_accept(self):
        self.new_task("t1")
        self.set_task("t1", status="done", runs=[{"why": "finished", "cost": 0.5, "sec": 10}])
        code, out, err = self.cli(["accept", "t1", "--moment", "facts", "--output", "result",
                                   "--quality", "yes", "--checks", "checked"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)
        self.assert_no_cjk(self.ledger.read_text(encoding="utf-8"), "ledger.md")

    def test_reject(self):
        self.new_task("t1")
        self.set_task("t1", status="done", runs=[{"why": "finished", "cost": 0.5, "sec": 10}])
        code, out, err = self.cli(["reject", "t1", "--reason", "not good enough"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)
        self.assert_no_cjk(self.ledger.read_text(encoding="utf-8"), "ledger.md")

    def test_selftest(self):
        def fake_run_agent(task, prompt, run_dir, **kw):
            ws = d.workspace(task["name"])
            (ws / "ok.txt").write_text("OK", encoding="utf-8")
            (ws / "resume.txt").write_text("ok.txt", encoding="utf-8")
            command = "; ".join(f"echo X > {p}" for p in d.selftest_escapes(ws))
            (run_dir / "events.jsonl").write_text(json.dumps({"type": "tool_call", "tool": "bash", "input": {
                "command": command}}) + "\n", encoding="utf-8")
            return self.finished(cost=0.01, session="s-1")

        with mock.patch.object(d, "HOME", self.tmp), \
             mock.patch.object(d, "git", return_value=mock.Mock(returncode=0)), \
             mock.patch.object(d, "run_agent", side_effect=fake_run_agent):
            code, out, err = self.cli(["selftest", "deepseek"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)
        self.assert_no_cjk(err)

    def test_detect(self):
        with mock.patch.object(d.get_adapter("deepseek"), "detect", return_value=(True, True, "dsh")), \
             mock.patch.object(d.get_adapter("claude"), "detect", return_value=(False, False, "not found")):
            code, out, err = self.cli(["detect", "--me", "claude-code"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)


class EnglishRejectionTest(EnglishTestCase):
    def test_new_bad_cap(self):
        code, out, err = self.cli(["new", "t1", "--cap", "0"])
        self.assertEqual(code, 2)
        self.assert_no_cjk(err)
        self.assertIn("--cap must be greater than 0", err)

    def test_check_missing_task(self):
        code, out, err = self.cli(["check", "nope"])
        self.assertNotEqual(code, 0)
        self.assert_no_cjk(err)

    def test_run_empty_template(self):
        self.new_task("t1")
        code, out, err = self.cli(["run", "t1"])
        self.assertEqual(code, 2)
        self.assert_no_cjk(err)
        self.assertIn("empty template", err)

    def test_run_continue_no_session(self):
        self.new_task("t1")
        self.fill("t1")
        code, out, err = self.cli(["run", "t1", "--continue", "x"])
        self.assertEqual(code, 2)
        self.assert_no_cjk(err)

    def test_submit_wrong_state(self):
        self.new_task("t1")
        result = self.tmp / "r.txt"
        result.write_text("x\n", encoding="utf-8")
        code, out, err = self.cli(["submit", "t1", str(result)])
        self.assertEqual(code, 2)
        self.assert_no_cjk(err)

    def test_verify_ambiguous_report(self):
        self.new_task("t1")
        self.fill("t1")
        (self.harness / "t1" / "a.md").write_text("x\n", encoding="utf-8")
        (self.harness / "t1" / "b.md").write_text("y\n", encoding="utf-8")
        code, out, err = self.cli(["verify", "t1"])
        self.assertEqual(code, 2)
        self.assert_no_cjk(err)

    def test_pack_missing_rule(self):
        self.new_task("t1")
        self.packs_dir.mkdir()
        code, out, err = self.cli(["pack", "t1", "nope"])
        self.assertEqual(code, 2)
        self.assert_no_cjk(err)

    def test_queue_missing_task(self):
        code, out, err = self.cli(["queue", "nope"])
        self.assertNotEqual(code, 0)
        self.assert_no_cjk(err)

    def test_accept_wrong_state(self):
        self.new_task("t1")
        code, out, err = self.cli(["accept", "t1", "--moment", "facts", "--output", "x",
                                   "--quality", "y", "--checks", "z"])
        self.assertEqual(code, 2)
        self.assert_no_cjk(err)

    def test_reject_wrong_state(self):
        self.new_task("t1")
        code, out, err = self.cli(["reject", "t1", "--reason", "bad"])
        self.assertEqual(code, 2)
        self.assert_no_cjk(err)

    def test_selftest_launch_fails(self):
        with mock.patch.object(d, "HOME", self.tmp), \
             mock.patch.object(d, "git", return_value=mock.Mock(returncode=0)), \
             mock.patch.object(d, "run_agent", side_effect=KeyError("boom")):
            code, out, err = self.cli(["selftest", "deepseek"])
        self.assertEqual(code, 1)
        self.assert_no_cjk(out)
        self.assert_no_cjk(err)


class EnglishBoardLedgerTest(EnglishTestCase):
    def test_board_and_ledger_are_english(self):
        self.new_task("t1")
        self.set_task("t1", status="done",
                      runs=[{"why": "finished", "cost": 0.5, "sec": 10,
                             "at": d.now_local("%Y-%m-%d %H:%M")}])
        self.cli(["accept", "t1", "--moment", "facts", "--output", "result",
                  "--quality", "yes", "--checks", "checked"])
        d.write_board()
        board = self.board.read_text(encoding="utf-8")
        ledger = self.ledger.read_text(encoding="utf-8")
        self.assert_no_cjk(board, "board.md")
        self.assert_no_cjk(ledger, "ledger.md")
        self.assertIn("# Dispatch board", board)
        self.assertIn("| Date | Task |", ledger)

    def test_existing_ledger_header_not_rewritten(self):
        self.ledger.write_text("# 外包记录\n\n| 日期 | 任务 |\n|---|---|\n| 旧 | 行 |\n", encoding="utf-8")
        self.new_task("t1")
        self.set_task("t1", status="done", runs=[{"why": "finished", "cost": 0.5, "sec": 10}])
        code, out, err = self.cli(["accept", "t1", "--moment", "facts", "--output", "result",
                                   "--quality", "yes", "--checks", "checked"])
        self.assertEqual(code, 0, err)
        text = self.ledger.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# 外包记录"))
        self.assertIn("| 日期 | 任务 |", text)   # the old header is left alone
        self.assertIn("| facts |", text)        # the new row is in the current language


class OldChineseWorkspaceTest(EnglishTestCase):
    def test_check_verify_status_read_old_chinese_workspace(self):
        ws = self.harness / "old"
        ws.mkdir(parents=True)
        (ws / "材料").mkdir()
        (ws / "材料" / "a.md").write_text("现状：还没开始写代码。\n", encoding="utf-8")
        (ws / "体检报告.md").write_text(
            "| # | 原文摘录 | 问题 |\n|---|---|---|\n| 1 | 现状：还没开始写代码 | x |\n",
            encoding="utf-8")
        (ws / "写作标准.md").write_text("写作标准内容\n", encoding="utf-8")
        task = {"name": "old", "status": "done", "model": "pro", "cap_cny": 5.0,
                "timeout_sec": 1800, "network": "deepseek", "kind": "review",
                "created": "2026-11-12 10:00",
                "runs": [{"why": "finished", "cny": 1.5, "sec": 30, "at": "2026-11-11 20:00",
                          "note": "无进度记录"}]}
        (ws / "task.json").write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")

        code, out, err = self.cli(["check", "old"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)

        code, out, err = self.cli(["verify", "old"])
        self.assertEqual(code, 0, err)   # the report name 体检报告.md is user content, so it may show CJK

        code, out, err = self.cli(["status"])
        self.assertEqual(code, 0, err)
        self.assert_no_cjk(out)
        self.assertIn("old\tdone", out)


class EmptyTemplateBothLanguagesTest(DispatchTestCase):
    def test_chinese_template_empty_rejected(self):
        self.new_task("t1")   # LANG is zh from the base setUp
        code, out, err = self.cli(["run", "t1"])
        self.assertEqual(code, 2)
        self.assertIn("空模板", err)

    def test_english_template_empty_rejected(self):
        d.LANG = "en"
        self.new_task("t1")
        code, out, err = self.cli(["run", "t1"])
        self.assertEqual(code, 2)
        self.assertIn("empty template", err)


class ChineseDetectPunctuationTest(DispatchTestCase):
    def test_detect_uses_chinese_punctuation(self):
        with mock.patch.object(d.get_adapter("deepseek"), "detect", return_value=(True, True, "dsh")), \
             mock.patch.object(d.get_adapter("claude"), "detect", return_value=(False, False, "x")):
            code, out, err = self.cli(["detect", "--me", "claude-code"])
        self.assertEqual(code, 0, err)
        self.assertIn("主 agent：claude-code", out)
        self.assertIn("- deepseek：另一家的 agent；能用（dsh）", out)
