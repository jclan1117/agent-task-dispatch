"""run --manual plus submit end to end: splitting files, refusing names that escape the workspace, copying a whole unmarked file."""
from pathlib import Path

import dispatch as d

from tests.helpers import DispatchTestCase


class ManualModeTest(DispatchTestCase):
    def make_task(self):
        ws = self.mk_task("t1", "new")
        (ws / "材料").mkdir()
        (ws / "材料" / "a.md").write_text("材料 A\n", encoding="utf-8")
        return ws

    def test_manual_then_submit_multiple_files(self):
        ws = self.make_task()
        code, out, err = self.cli(["run", "t1", "--manual"])
        self.assertEqual(code, 0, err)
        task = d.load_task("t1")
        self.assertEqual(task["status"], "manual")
        paste = Path(task["run_dir"]).joinpath("paste.md").read_text(encoding="utf-8")
        self.assertIn("===== TASK.md =====", paste)
        self.assertIn("===== 材料/a.md =====", paste)

        result = self.tmp / "result.txt"
        result.write_text("===== out.md =====\n交付内容\n\n===== notes/b.md =====\nB\n", encoding="utf-8")
        code, out, err = self.cli(["submit", "t1", str(result)])
        self.assertEqual(code, 0, err)
        self.assertEqual(d.load_task("t1")["status"], "done")
        self.assertEqual((ws / "out.md").read_text(encoding="utf-8"), "交付内容\n")
        self.assertEqual((ws / "notes" / "b.md").read_text(encoding="utf-8"), "B\n")
        run = d.load_task("t1")["runs"][-1]
        self.assertTrue(run["manual"])
        self.assertIsNone(run["cost"])

    def test_submit_rejects_escaping_name(self):
        ws = self.make_task()
        self.cli(["run", "t1", "--manual"])

        def submit_and_expect_reject(marker):
            result = self.tmp / "result.txt"
            result.write_text(f"===== {marker} =====\nx\n===== good.md =====\ny\n", encoding="utf-8")
            code, out, err = self.cli(["submit", "t1", str(result)])
            self.assertEqual(code, 2, err)
            self.assertFalse((ws / "good.md").exists())
            self.assertEqual(d.load_task("t1")["status"], "manual")

        submit_and_expect_reject("../evil.md")
        submit_and_expect_reject("/绝对/evil.md")
        # a symlink pointing outside the workspace is also refused
        (ws / "link.md").symlink_to(self.tmp / "outside.txt")
        submit_and_expect_reject("link.md")
        # the workspace's own files: git runs outside the sandbox, and the rest is what verify checks
        (ws / ".git" / "hooks").mkdir(parents=True, exist_ok=True)
        for own in (".git/hooks/post-commit", "task.json", "TASK.md", "材料/a.md"):
            submit_and_expect_reject(own)
        self.assertFalse((ws / ".git" / "hooks" / "post-commit").exists())

    def test_submit_without_marker_copies_whole_file(self):
        ws = self.make_task()
        self.cli(["run", "t1", "--manual"])
        result = self.tmp / "报告.md"
        result.write_text("整份报告\n", encoding="utf-8")
        code, out, err = self.cli(["submit", "t1", str(result)])
        self.assertEqual(code, 0, err)
        self.assertEqual((ws / "报告.md").read_text(encoding="utf-8"), "整份报告\n")


class ManualAdapterTest(DispatchTestCase):
    """default_adapter = "manual": for users with no helper agent, only a web chat."""

    def setUp(self):
        super().setUp()
        self.new_task("w1", ["--adapter", "manual"])
        self.fill_task("w1")

    def test_new_records_manual_and_plain_run_builds_paste_file(self):
        task = d.load_task("w1")
        self.assertEqual((task["adapter"], task["model"]), ("manual", "chat"))
        code, out, err = self.cli(["run", "w1"])
        self.assertEqual(code, 0, err)
        task = d.load_task("w1")
        self.assertEqual(task["status"], "manual")
        self.assertTrue(Path(task["run_dir"], "paste.md").exists())

    def test_queue_and_selftest_refuse(self):
        code, _, _ = self.cli(["queue", "w1"])
        self.assertNotEqual(code, 0)
        self.assertNotEqual(d.load_task("w1")["status"], "queued")
        code, _, _ = self.cli(["selftest", "manual"])
        self.assertNotEqual(code, 0)

    def test_detect_leaves_it_out(self):
        _, out, _ = self.cli(["detect", "--me", "codex"])
        self.assertNotIn("- manual", out)


class NoSandboxTest(DispatchTestCase):
    def test_run_outside_macos_points_to_manual(self):
        from unittest import mock
        self.new_task("l1")
        self.fill_task("l1")
        with mock.patch.object(d.sys, "platform", "linux"):
            code, _, err = self.cli(["run", "l1"])
            self.assertNotEqual(code, 0)
            self.assertIn("run --manual", err)
            code, _, err = self.cli(["run", "l1", "--manual"])
            self.assertEqual(code, 0, err)


class ManualCostTextTest(DispatchTestCase):
    def test_all_runs_without_cost_say_unknown_not_zero(self):
        self.mk_task("m", "done", runs=[{"why": "finished", "cost": None, "sec": 5}])
        task = d.load_task("m")
        d.LANG = "en"
        self.assertEqual(d._spent_text(task), "cost unknown")
        self.assertIn("cost unknown", d.spent_note(task))
        self.assertNotIn("0.00", d.spent_note(task))
