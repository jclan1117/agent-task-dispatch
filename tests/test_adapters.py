"""Claude / DeepSeek adapters: meter, prepare, fence_rules, scan skip."""
import json
import os
from pathlib import Path
from unittest import mock

import adapters
import dispatch as d

from tests.helpers import DispatchTestCase

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def read_events(name):
    return [json.loads(line) for line in (FIXTURES / name).read_text(encoding="utf-8").splitlines()
            if line.strip()]


class ClaudeStreamMeterTest(DispatchTestCase):
    def test_claude_stream_meter(self):
        meter = d.get_adapter("claude").meter("haiku")
        for event in read_events("claude-stream.jsonl"):
            meter.feed(event, False)
        self.assertEqual(meter.session, "5c6ea8e7-d34d-4ec7-b741-b1f935fd949d")
        self.assertAlmostEqual(meter.cost, 0.0022657800000000002)
        self.assertTrue(meter.finished)
        self.assertEqual(meter.tools, {"Write": 2})


class DeepSeekCostMeterTest(DispatchTestCase):
    def test_deepseek_cost_meter(self):
        meter = d.get_adapter("deepseek").meter("flash")
        for event in read_events("dsh-events.jsonl"):
            meter.feed(event, False)
        self.assertEqual(meter.session, "session-2cfb1bc2-5332-44f2-83de-90fc72e00ce0")
        self.assertTrue(meter.finished)
        self.assertEqual(meter.tools, {"write": 2})
        self.assertEqual(meter.tokens, 9392)
        # flash off-peak prices: input 1.0, cache 0.02, output 4.0 CNY per million; 4707/4480/205 tokens.
        expected = (4707 * 1.0 + 4480 * 0.02 + 205 * 4.0) / 1e6
        self.assertAlmostEqual(meter.cost, expected, places=7)
        peak = d.get_adapter("deepseek").meter("flash")
        for event in read_events("dsh-events.jsonl"):
            peak.feed(event, True)
        self.assertAlmostEqual(peak.cost, expected * 2, places=7)


class FenceAdapterTest(DispatchTestCase):
    def test_deepseek_reads_patches_and_writes_nothing_outside(self):
        rules = d.fence_rules(self.harness / "t1", 1234, d.get_adapter("deepseek"))
        self.assertNotIn('Library/Caches"', rules)
        self.assertNotIn('.dsh"', rules)       # its state now lives in the workspace's .agent-home
        self.assertIn('.dsh/.credentials.yaml', rules)
        self.assertIn('patches', rules)

    def test_claude_no_extra(self):
        rules = d.fence_rules(self.harness / "t1", 1234, d.get_adapter("claude"))
        self.assertNotIn('.dsh', rules)
        self.assertNotIn('Library/Caches', rules)
        self.assertNotIn('patches', rules)


class ScanSkipTest(DispatchTestCase):
    def test_scan_skips_agent_home(self):
        ws = self.harness / "t1"
        (ws / ".agent-home").mkdir(parents=True)
        (ws / ".agent-home" / "config.json").write_text("这里有敏感名字", encoding="utf-8")
        (ws / "ok.md").write_text("普通", encoding="utf-8")
        hits = d.scan(ws, secret_values=[], words=["敏感名字"], skip=(d.AGENT_HOME,))
        self.assertEqual(hits, [])
        hits_all = d.scan(ws, secret_values=[], words=["敏感名字"])
        self.assertEqual([r for _, r in hits_all], ["敏感词"])


class PrepareTest(DispatchTestCase):
    def _ctx(self, ws, session=None, model="haiku", cap=3.5):
        return adapters.RunContext(ws=ws, run_dir=self.harness / "r", control=d.CONTROL,
                                   model=model, effort=None, session=session, prompt="p", cap=cap)

    def test_claude_prepare_command_line(self):
        adapter = d.get_adapter("claude")
        adapter.settings["bin"] = "/fake/claude"
        token_file = self.tmp / "token"
        token_file.write_text("tok-123", encoding="utf-8")
        adapter.settings["token_file"] = str(token_file)
        ws = self.harness / "t"
        ws.mkdir(parents=True)
        launch = adapter.prepare(self._ctx(ws))
        self.assertEqual(launch.argv[0], "/fake/claude")
        self.assertIn("--max-budget-usd", launch.argv)
        self.assertEqual(launch.argv[launch.argv.index("--max-budget-usd") + 1], "3.50")
        self.assertEqual(launch.env["CLAUDE_CONFIG_DIR"], str(ws / ".agent-home"))
        # Claude Code ignores TMPDIR for its own temp folder and would use /tmp, which the sandbox closes.
        self.assertEqual(launch.env["CLAUDE_CODE_TMPDIR"], str(ws / ".agent-home" / "tmp"))
        launch2 = adapter.prepare(self._ctx(ws, session="s-9"))
        self.assertIn("--resume", launch2.argv)
        self.assertEqual(launch2.argv[launch2.argv.index("--resume") + 1], "s-9")

    def test_claude_prepare_requires_token(self):
        adapter = d.get_adapter("claude")
        adapter.settings["token_file"] = str(self.tmp / "no-token")
        ws = self.harness / "t"
        ws.mkdir(parents=True)
        with self.assertRaises(RuntimeError):
            adapter.prepare(self._ctx(ws))

    def test_deepseek_prepare_passes_session(self):
        adapter = d.get_adapter("deepseek")
        ws = self.harness / "t"
        ws.mkdir(parents=True)
        ctx = adapters.RunContext(ws=ws, run_dir=self.harness / "r", control=d.CONTROL,
                                  model="flash", effort=None, session="s-old", prompt="p", cap=5.0)
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "k"}):
            launch = adapter.prepare(ctx)
        self.assertIn("--session-id", launch.argv)
        self.assertEqual(launch.argv[launch.argv.index("--session-id") + 1], "s-old")
