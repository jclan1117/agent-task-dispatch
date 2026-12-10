"""Config defaults, configure(), money(), and the old progress.json cny field."""
import json
from pathlib import Path
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase


class ConfigDefaultsTest(DispatchTestCase):
    def test_empty_config_defaults(self):
        d.configure({})
        self.assertEqual(d.LANG, "en")
        self.assertIsNone(d.DEFAULT_ADAPTER)  # no default helper until the user picks one
        home = Path.home()
        self.assertEqual(d.HARNESS, home / "agent-task-dispatch")
        self.assertEqual(d.CONTROL, home / "agent-task-dispatch" / "_control")
        self.assertEqual(d.RUNS_DIR, home / "agent-task-dispatch" / "_control" / "runs")
        self.assertEqual(d.LEDGER, home / "agent-task-dispatch" / "_control" / "ledger.md")
        self.assertEqual(d.BOARD, home / "agent-task-dispatch" / "board.md")
        self.assertEqual(d.PACKS_DIR, home / "agent-task-dispatch" / "_control" / "packs")
        self.assertEqual(d.PACK_ROOT, home)
        self.assertEqual(d.SENSITIVE_WORDS_FILE, home / ".config" / "agent-task-dispatch" / "sensitive.txt")
        self.assertEqual(d.WRITING_STANDARD_FILE, d.BUNDLED_WRITING_STANDARD)
        self.assertEqual(d.WEEK_BUDGET, 0.0)
        self.assertEqual(d.BUDGET_CURRENCY, "USD")  # no default helper to take a currency from

    def test_configure_sets_language_timezone_and_adapter_settings(self):
        from zoneinfo import ZoneInfo
        d.configure({"language": "zh", "timezone": "UTC",
                     "adapters": {"deepseek": {"api_key_file": "/x", "api_key_field": "token"}}})
        self.assertEqual(d.LANG, "zh")
        self.assertEqual(d.TZ, ZoneInfo("UTC"))
        self.assertEqual(d.ADAPTER_SETTINGS["deepseek"]["api_key_file"], "/x")
        self.assertEqual(d.ADAPTER_SETTINGS["deepseek"]["api_key_field"], "token")


class MoneyTest(DispatchTestCase):
    def test_money_zh(self):
        d.LANG = "zh"
        self.assertEqual(d.money(5.0, "CNY"), "5.00 元")
        self.assertEqual(d.money(5.0, "USD"), "5.00 美元")
        self.assertEqual(d.money(None, "CNY"), "? 元")
        self.assertEqual(d.money(None, "USD"), "? 美元")

    def test_money_en(self):
        d.LANG = "en"
        self.assertEqual(d.money(5.0, "CNY"), "5.00 CNY")
        self.assertEqual(d.money(5.0, "USD"), "5.00 USD")
        self.assertEqual(d.money(None, "CNY"), "? CNY")
        self.assertEqual(d.money(None, "USD"), "? USD")


class ProgressCnyTest(DispatchTestCase):
    def test_read_progress_cost_old_cny(self):
        run_dir = self.runs_dir / "r1"
        run_dir.mkdir(parents=True)
        (run_dir / "progress.json").write_text(json.dumps({"cny": 2.5}), encoding="utf-8")
        task = {"name": "t", "run_dir": str(run_dir)}
        self.assertEqual(d._read_progress_cost(task), 2.5)
        (run_dir / "progress.json").write_text(json.dumps({"cost": 3.5}), encoding="utf-8")
        self.assertEqual(d._read_progress_cost(task), 3.5)
        (run_dir / "progress.json").write_text(json.dumps({"cost": None}), encoding="utf-8")
        self.assertIsNone(d._read_progress_cost(task))
