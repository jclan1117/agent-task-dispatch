"""Offline tests for dispatch.py and allow_proxy.py (ported from the old test_dispatch.py)."""
import argparse
import io
import os
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

import allow_proxy as ap
import dispatch as d
from adapters import deepseek as deepseek

from tests.helpers import DispatchTestCase


def beijing(*args):
    return datetime(*args, tzinfo=deepseek.BEIJING)


class PeakTest(DispatchTestCase):
    def test_hours(self):
        # 2026-11-06 is a Friday
        cases = {
            (2026, 11, 6, 8, 59): False, (2026, 11, 6, 9, 0): True, (2026, 11, 6, 11, 59): True,
            (2026, 11, 6, 12, 0): False, (2026, 11, 6, 13, 59): False, (2026, 11, 6, 14, 0): True,
            (2026, 11, 6, 17, 59): True, (2026, 11, 6, 18, 0): False, (2026, 11, 7, 10, 0): False,
            (2026, 11, 8, 15, 0): False,
        }
        for moment, expected in cases.items():
            self.assertEqual(deepseek.is_peak(beijing(*moment)), expected, moment)

    def test_other_timezone_is_converted(self):
        from zoneinfo import ZoneInfo
        self.assertTrue(deepseek.is_peak(datetime(2026, 11, 6, 2, 0, tzinfo=ZoneInfo("UTC"))))


class MinutesToPeakTest(DispatchTestCase):
    def test_values(self):
        self.assertEqual(deepseek.minutes_to_peak(beijing(2026, 11, 6, 10, 0)), 0)
        self.assertEqual(deepseek.minutes_to_peak(beijing(2026, 11, 6, 8, 40)), 20)
        self.assertEqual(deepseek.minutes_to_peak(beijing(2026, 11, 6, 12, 30)), 90)
        # Friday evening to Monday 9:00
        self.assertEqual(deepseek.minutes_to_peak(beijing(2026, 11, 6, 21, 0)), 60 * 60)
        self.assertEqual(deepseek.minutes_to_peak(beijing(2026, 11, 7, 9, 0)), 48 * 60)


class CostTest(DispatchTestCase):
    USAGE = {"inputTokens": 1_000_000, "cacheReadTokens": 1_000_000, "outputTokens": 1_000_000,
             "totalTokens": 3_000_000}

    def test_prices(self):
        self.assertAlmostEqual(deepseek.step_cost(self.USAGE, "flash", False), 5.02)
        self.assertAlmostEqual(deepseek.step_cost(self.USAGE, "flash", True), 10.04)
        self.assertAlmostEqual(deepseek.step_cost(self.USAGE, "pro", False), 18.15)

    def test_meter_counts_steps_and_searches(self):
        meter = deepseek.CostMeter("flash")
        meter.feed({"type": "status", "usage": self.USAGE}, False)
        meter.feed({"type": "status", "phase": "step_start"}, False)
        meter.feed({"type": "tool_call", "tool": "web_search", "input": {"queries": ["a", "b"]}}, False)
        meter.feed({"type": "tool_call", "tool": "web_fetch", "input": {"url": "u"}}, False)
        self.assertAlmostEqual(meter.cost, 5.03)
        self.assertEqual(meter.searches, 2)
        self.assertEqual(meter.tokens, 3_000_000)
        self.assertEqual(meter.tools, {"web_search": 1, "web_fetch": 1})


class ScanTest(DispatchTestCase):
    def setUp(self):
        super().setUp()
        self.ws = self.tmp

    def write(self, rel, text="内容"):
        path = self.ws / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def scan(self):
        return d.scan(self.ws, secret_values=["real-secret-value"], words=["敏感名字"])

    def test_clean(self):
        self.write("TASK.md", "普通任务")
        self.assertEqual(self.scan(), [])

    def test_secret_formats_and_values(self):
        self.write("a.txt", "key = sk-" + "a" * 32)
        self.write("b.txt", "Authorization: Bearer " + "x" * 30)
        self.write("c.txt", "real-secret-value")
        self.assertEqual(sorted(r for _, r in self.scan()), ["密钥", "密钥", "密钥"])

    def test_sensitive_word_does_not_report_content(self):
        self.write("a.md", "这里有敏感名字")
        hits = self.scan()
        self.assertEqual(hits, [("a.md", "敏感词")])
        self.assertNotIn("敏感名字", str(hits))

    def test_git_dir_and_task_json_skipped(self):
        self.write(".git/config", "敏感名字")
        self.write("task.json", "敏感名字")
        self.assertEqual(self.scan(), [])

    def test_binary_file_does_not_crash(self):
        (self.ws / "a.bin").write_bytes(b"\xff\xfe\x00" * 100)
        self.assertEqual(self.scan(), [])


class FenceTest(DispatchTestCase):
    def test_rules(self):
        rules = d.fence_rules(Path("/tmp"), 1234, d.get_adapter("deepseek"))
        self.assertIn('(deny network-outbound)', rules)
        self.assertIn('localhost:1234', rules)
        # The deny list comes after the home folder is closed and any program folders are opened again,
        # so a secret inside an opened folder stays closed.
        home_closed = rules.index(f'(deny file-read* (subpath "{os.path.realpath(d.HOME)}")')
        self.assertGreater(rules.index('Documents"'), home_closed)
        self.assertGreater(rules.index('Documents"'), rules.rfind('(allow file-read* (regex'))
        self.assertNotIn("mDNSResponder", rules)
        self.assertLess(rules.index("(deny network-outbound)"), rules.index("localhost:1234"))

    def test_patch_disables_subagents(self):
        patch = deepseek.model_patch("pro")
        self.assertIn("model: deepseek-v4-pro", patch)
        for entry in deepseek.DISABLED_ENTRIES:
            self.assertIn(f"- id: {entry}\n  disabled: true", patch)


class ProxyRulesTest(DispatchTestCase):
    @staticmethod
    def resolves_to(*addresses):
        return lambda host, port: [(0, 0, 0, "", (a, port)) for a in addresses]

    def test_hosts_mode(self):
        hosts = ("api.deepseek.com",)
        self.assertTrue(ap.allowed("api.deepseek.com", "hosts", hosts=hosts))
        self.assertFalse(ap.allowed("example.com", "hosts", hosts=hosts))
        self.assertFalse(ap.allowed("api.deepseek.com.evil.com", "hosts", hosts=hosts))

    def test_public_mode(self):
        self.assertTrue(ap.allowed("example.com", "public", resolve=self.resolves_to("93.184.216.34")))
        self.assertTrue(ap.allowed("example.com", "public", resolve=self.resolves_to("198.18.1.37")))
        self.assertFalse(ap.allowed("router", "public", resolve=self.resolves_to("192.168.1.1")))
        self.assertFalse(ap.allowed("x", "public", resolve=self.resolves_to("127.0.0.1")))
        self.assertFalse(ap.allowed("x", "public", resolve=self.resolves_to("10.0.0.1", "93.184.216.34")))
        self.assertFalse(ap.allowed("localhost", "public", resolve=self.resolves_to("93.184.216.34")))
        self.assertFalse(ap.allowed("nas.local", "public", resolve=self.resolves_to("93.184.216.34")))

    def test_public_mode_unresolvable(self):
        def fail(host, port):
            raise OSError
        self.assertFalse(ap.allowed("x", "public", resolve=fail))


class TaskFlowTest(DispatchTestCase):
    def setUp(self):
        super().setUp()
        self.ledger.write_text("| 日期 | 任务 |\n|---|---|\n| 旧 | 行 |\n", encoding="utf-8")

    def new(self, name="t1"):
        args = d.build_parser().parse_args(["new", name])
        with redirect_stdout(io.StringIO()):
            args.func(args)

    def set_status(self, name, **fields):
        task = d.load_task(name)
        task.update(fields)
        d.save_task(task)

    def run_due(self, minutes=600):
        out = io.StringIO()
        with mock.patch.object(d.get_adapter("deepseek"), "minutes_to_peak", return_value=minutes), \
             mock.patch.object(d.subprocess, "Popen") as popen, redirect_stdout(out):
            d.cmd_run_due(argparse.Namespace())
        return popen, out.getvalue()

    def test_new_creates_workspace(self):
        self.new()
        ws = d.HARNESS / "t1"
        for name in ("AGENTS.md", "TASK.md", "START.md", "task.json", ".git", "写作标准.md"):
            self.assertTrue((ws / name).exists(), name)
        self.assertEqual(d.load_task("t1")["cap"], d.get_adapter("deepseek").default_cap)
        std = (ws / "写作标准.md").read_text(encoding="utf-8")
        self.assertIn("### 写作与文档质量", std)
        self.assertNotIn("### 日期书写规范", std)
        with self.assertRaises(SystemExit):
            self.new()

    def test_bad_names_rejected(self):
        for name in ("../x", "_control", "a b", ""):
            with self.assertRaises(SystemExit):
                d.workspace(name)

    def test_accept_appends_row_and_leaves_status_list(self):
        self.new()
        task = d.load_task("t1")
        task["status"] = "done"
        task["runs"] = [{"cny": 0.12, "sec": 30}]
        d.save_task(task)
        args = d.build_parser().parse_args(
            ["accept", "t1", "--moment", "查事实", "--output", "结果|一", "--quality", "有", "--claude", "核对"])
        with redirect_stdout(io.StringIO()):
            args.func(args)
            out = io.StringIO()
            with redirect_stdout(out):
                d.cmd_status(argparse.Namespace())
        text = self.ledger.read_text(encoding="utf-8")
        self.assertTrue(text.rstrip().endswith("| 有 | 核对 |"))
        self.assertIn("结果／一（flash，1 轮，0.12 元，30 秒）", text)
        self.assertIn("没有等验收的任务", out.getvalue())

    def test_run_due_starts_oldest_queued_only(self):
        self.new("b")
        self.new("a")
        self.set_status("b", status="queued", queued_at="2026-11-06 10:00:00", queued_brief_review=False)
        self.set_status("a", status="queued", queued_at="2026-11-06 11:00:00", queued_brief_review=True)
        popen, _ = self.run_due()
        self.assertEqual(popen.call_count, 1)
        self.assertIn("b", popen.call_args.args[0])
        self.assertNotIn("--brief-review", popen.call_args.args[0])
        self.assertTrue(popen.call_args.kwargs["start_new_session"])

    def test_run_due_waits_near_peak(self):
        self.new()
        self.set_status("t1", status="queued", queued_at="2026-11-06 10:00:00")
        popen, out = self.run_due(minutes=20)
        popen.assert_not_called()
        self.assertIn("等低峰时段", out)

    def test_run_due_waits_while_another_runs(self):
        import os
        self.new("a")
        self.new("b")
        now = datetime.now(d.TZ)
        self.set_status("a", status="running", pid=os.getpid(),
                        started_at=now.strftime("%Y-%m-%d %H:%M:%S"))
        self.set_status("b", status="queued", queued_at="2026-11-06 10:00:00")
        with mock.patch.object(d, "_ps_start_time", return_value=now):
            popen, _ = self.run_due()
        popen.assert_not_called()

    def test_stale_running_task_does_not_block_queue(self):
        self.new("a")
        self.new("b")
        self.set_status("a", status="running")
        self.set_status("b", status="queued", queued_at="2026-11-06 10:00:00")
        self.assertEqual(self.run_due()[0].call_count, 1)

    def test_run_due_with_empty_queue_is_silent(self):
        popen, out = self.run_due()
        popen.assert_not_called()
        self.assertEqual(out, "")

    def test_status_marks_dead_running_task(self):
        self.new()
        task = d.load_task("t1")
        task.update(status="running", pid=999999)
        d.save_task(task)
        out = io.StringIO()
        with redirect_stdout(out):
            d.cmd_status(argparse.Namespace())
        self.assertIn("interrupted", out.getvalue())


if __name__ == "__main__":
    unittest.main()
