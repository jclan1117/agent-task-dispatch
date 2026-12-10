"""The board: groups, this week's spending, and errors not breaking dispatch."""
import unittest
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase


class BoardTest(DispatchTestCase):
    def test_groups_and_week_spend(self):
        now = d.now_local("%Y-%m-%d %H:%M")
        self.mk_task("a-run", "running", started_at=now)
        self.mk_task("b-q2", "queued", queued_at="2026-11-11 19:59:30")
        self.mk_task("c-q1", "queued", queued_at="2026-11-11 19:55:40")
        self.mk_task("d-stop", "stopped", runs=[{"stage": "task", "why": "cost", "cny": 5.0, "at": now}])
        self.mk_task("e-old", "accepted", runs=[{"cny": 9.0, "at": "2000-01-01 00:00"}])
        d.write_board()
        text = self.board.read_text(encoding="utf-8")
        self.assertIn("已花 5.00 元", text)              # this week only; accepted old tasks do not count
        self.assertLess(text.index("c-q1"), text.index("b-q2"))   # queued in order
        self.assertIn("正式运行：碰到花费上限", text)
        self.assertNotIn("e-old", text)

    def test_origin_shown(self):
        self.mk_task("f-wait", "done", runs=[{"stage": "task", "why": "finished", "cny": 1.0, "at": "2026-11-11 20:43"}],
                     origin="投资本周主对话")
        self.mk_task("g-wait", "done", runs=[{"stage": "task", "why": "finished", "cny": 1.0, "at": "2026-11-11 20:43"}])
        d.write_board()
        text = self.board.read_text(encoding="utf-8")
        self.assertIn("| f-wait | 投资本周主对话 |", text)
        self.assertIn("| g-wait | 未记 |", text)
        row = [l for l in text.splitlines() if l.startswith("| f-wait")][0]
        head = [l for l in text.splitlines() if l.startswith("| 任务 | 归谁验收 | 最近一次")][0]
        self.assertEqual(row.count("|"), head.count("|"))

    def test_running_row_separates_spent_and_cap(self):
        run_dir = self.runs_dir / "r-1"
        run_dir.mkdir(parents=True)
        (run_dir / "progress.json").write_text('{"cost": 0.3}', encoding="utf-8")
        self.mk_task("r", "running", cap=7.0, run_dir=str(run_dir), started_at="2026-11-12 10:00:00",
                     runs=[{"stage": "brief", "cny": 9.5, "at": "2026-11-12 09:00"}])
        d.write_board()
        text = self.board.read_text(encoding="utf-8")
        row = [l for l in text.splitlines() if l.startswith("| r |")][0]
        head = [l for l in text.splitlines() if l.startswith("| 任务 | 归谁验收 | 模型 | 开始")][0]
        self.assertIn("| 9.80 元 | 7 元 |", row)   # earlier runs plus the run under way; cap is per run
        self.assertEqual(row.count("|"), head.count("|"))

    def test_blocked_reason_shown(self):
        self.mk_task("b", "blocked", blocked_reason="任务书还是空模板：还有 5 行占位说明没改")
        d.write_board()
        self.assertIn("| b | blocked：任务书还是空模板", self.board.read_text(encoding="utf-8"))

    def test_board_error_does_not_raise(self):
        import io
        from contextlib import redirect_stderr
        with mock.patch.object(d, "all_tasks", side_effect=OSError("boom")), \
             redirect_stderr(io.StringIO()):
            d.write_board()   # does not raise
        self.assertFalse(self.board.exists())


if __name__ == "__main__":
    unittest.main()
