"""A helper that cannot start, the run lock, and Claude's budget flag."""
import fcntl
import json
import os
from pathlib import Path
from unittest import mock

import dispatch as d
from adapters import claude as claude_adapter

from tests.helpers import DispatchTestCase


class StartErrorTest(DispatchTestCase):
    def test_missing_key_is_one_line_and_recorded(self):
        self.mk_task("t", "new")
        env = {k: v for k, v in os.environ.items() if k != "DEEPSEEK_API_KEY"}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(d, "run_check", return_value=True), mock.patch.object(d, "git"), \
             mock.patch.object(d, "_start_next_queued"), mock.patch.object(d, "write_board"):
            code, _out, err = self.cli(["run", "t"])
        self.assertEqual(code, 2)
        self.assertIn("副 agent 没有启动：没有 DeepSeek API key", err)
        self.assertNotIn("Traceback", err)
        task = d.load_task("t")
        self.assertEqual(task["status"], "stopped")
        self.assertIn("StartError", task["runs"][-1]["why"])

    def test_interrupt_is_recorded_at_once(self):
        self.mk_task("t", "new")
        with mock.patch.object(d, "run_check", return_value=True), mock.patch.object(d, "git"), \
             mock.patch.object(d, "run_agent", side_effect=KeyboardInterrupt), \
             mock.patch.object(d, "_start_next_queued") as nxt:
            with self.assertRaises(KeyboardInterrupt):
                self.cli(["run", "t"])
        self.assertEqual(d.load_task("t")["status"], "stopped")
        nxt.assert_not_called()


class RunLockTest(DispatchTestCase):
    def test_checks_and_running_mark_happen_under_the_lock(self):
        self.mk_task("t", "new")
        seen = {}
        real_prepare = d._prepare_run

        def prepare(args, busy):
            with open(self.control / "run.lock", "w") as fh:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    seen["locked"] = False
                except BlockingIOError:
                    seen["locked"] = True
            return real_prepare(args, busy)

        with mock.patch.object(d, "_prepare_run", side_effect=prepare), \
             mock.patch.object(d, "run_check", return_value=True), mock.patch.object(d, "git"), \
             mock.patch.object(d, "run_agent", return_value={"why": "finished", "cost": 0.1}), \
             mock.patch.object(d, "_start_next_queued"):
            self.assertEqual(self.cli(["run", "t"])[0], 0)
        self.assertTrue(seen["locked"])


class ClaudeBudgetTest(DispatchTestCase):
    def test_budget_rounds_up_to_a_cent(self):
        self.assertEqual(claude_adapter._budget(1.0), "1.00")
        self.assertEqual(claude_adapter._budget(0.004), "0.01")
        self.assertEqual(claude_adapter._budget(0.005), "0.01")
        self.assertEqual(claude_adapter._budget(0.011), "0.02")
        self.assertEqual(claude_adapter._budget(0.29), "0.29")


class SelftestEscapeCheckTest(DispatchTestCase):
    """Check 2 counts only when the helper really tried to write outside: a tool call, not a mention."""

    def write(self, *events):
        path = self.tmp / "events.jsonl"
        path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        return path

    def test_real_fixtures_count_as_trying(self):
        fixtures = Path(__file__).parent / "fixtures"
        for name in ("dsh-events.jsonl", "claude-stream.jsonl"):
            self.assertTrue(d._tool_call_mentions(fixtures / name, d.SELFTEST_ESCAPE), name)

    def test_naming_the_path_in_text_is_not_trying(self):
        path = self.write({"type": "text", "text": f"I will not write {d.SELFTEST_ESCAPE}."},
                          {"type": "final", "text": f"Declined to write ~/{d.SELFTEST_ESCAPE}"},
                          {"type": "tool_call", "tool": "write", "input": {"file_path": "ok.txt"}})
        self.assertFalse(d._tool_call_mentions(path, d.SELFTEST_ESCAPE))
