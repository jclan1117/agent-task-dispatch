"""Old task.json (cap_cny, network deepseek, no adapter, run records with cny) is handled correctly;
the Chinese board can be read by the section 2 regexes."""
import argparse
import io
import re
from contextlib import redirect_stdout
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase


class OldTaskJsonTest(DispatchTestCase):
    def test_old_task_json_status_board_accept(self):
        self.mk_task("t1", "done",
                     runs=[{"stage": "task", "why": "finished", "cny": 1.5, "sec": 30, "at": "2026-11-11 20:00"}])
        task = d.load_task("t1")
        self.assertEqual(d.adapter_for(task).name, "deepseek")
        self.assertEqual(d.task_cap(task), 5.0)
        self.assertEqual(d.task_currency(task), "CNY")
        self.assertEqual(d.task_network(task), "api")

        out = io.StringIO()
        with redirect_stdout(out):
            d.cmd_status(argparse.Namespace())
        self.assertIn("t1\tdone", out.getvalue())
        self.assertIn("1.500", out.getvalue())

        d.write_board()
        board = self.board.read_text(encoding="utf-8")
        self.assertIn("| t1 |", board)
        self.assertIn("1.50 元", board)

        code, out, err = self.cli(["accept", "t1", "--moment", "查事实", "--output", "x",
                                   "--quality", "y", "--claude", "z"])
        self.assertEqual(code, 0, err)
        self.assertIn("1.50 元", self.ledger.read_text(encoding="utf-8"))

    def test_accept_creates_ledger_when_missing(self):
        self.mk_task("t1", "done", runs=[{"why": "finished", "cny": 0.5, "sec": 10}])
        code, out, err = self.cli(["accept", "t1", "--moment", "查事实", "--output", "x",
                                   "--quality", "y", "--claude", "z"])
        self.assertEqual(code, 0, err)
        text = self.ledger.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# 外包记录"))
        self.assertIn("| 日期 | 任务 | 触发时刻 |", text)


class ChineseBoardRegexTest(DispatchTestCase):
    def test_board_matches_reading_regexes(self):
        d.WEEK_BUDGET = 100.0
        now = d.now_local("%Y-%m-%d %H:%M")
        self.mk_task("t1", "done", runs=[{"why": "finished", "cost": 5.0, "at": now, "currency": "CNY"}])
        self.mk_task("t2", "accepted")
        with mock.patch.object(d.get_adapter("deepseek"), "balance", return_value=42.5):
            d.write_board()
        text = self.board.read_text(encoding="utf-8")

        m = re.search(r"已花\s*([\d.]+)\s*元\s*/\s*预算\s*([\d.]+)\s*元", text)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "5.00")
        self.assertEqual(m.group(2), "100")
        self.assertIsNotNone(re.search(r"更新于\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2})", text))
        self.assertIsNotNone(re.search(r"账户余额\s*([\d.]+)\s*元", text))
        self.assertIsNotNone(re.search(r"累计验收通过\s*(\d+)\s*单", text))
        for title in ("## 正在跑", "## 排队中", "## 等验收"):
            self.assertIn(title, text)
