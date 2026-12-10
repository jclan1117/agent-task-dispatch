"""Changes made for the public release: no default helper, detect, user adapters,
English moment ids and verify markers, --checks, optional sensitive-words file, status notes."""
import argparse
import io
from contextlib import redirect_stdout
from unittest import mock

import adapters
import dispatch as d

from tests.helpers import DispatchTestCase


class NoDefaultHelperTest(DispatchTestCase):
    def test_new_without_adapter_and_no_default_refuses(self):
        d.DEFAULT_ADAPTER = None
        code, out, err = self.cli(["new", "t1"])
        self.assertEqual(code, 2)
        self.assertIn("detect", err)
        self.assertFalse((self.harness / "t1").exists())

    def test_new_with_explicit_adapter_still_works(self):
        d.DEFAULT_ADAPTER = None
        code, out, err = self.cli(["new", "t1", "--adapter", "deepseek"])
        self.assertEqual(code, 0, err)


class MomentIdTest(DispatchTestCase):
    def accept(self, moment):
        self.mk_task("t1", "done", runs=[{"why": "finished", "cny": 0.5, "sec": 10}])
        return self.cli(["accept", "t1", "--moment", moment, "--output", "x",
                         "--quality", "y", "--checks", "z"])

    def test_english_id_written_as_chinese_label_in_zh(self):
        code, out, err = self.accept("final")
        self.assertEqual(code, 0, err)
        self.assertIn("| 定稿前 |", self.ledger.read_text(encoding="utf-8"))

    def test_chinese_label_written_as_id_in_en(self):
        d.LANG = "en"
        code, out, err = self.accept("查事实")
        self.assertEqual(code, 0, err)
        self.assertIn("| facts |", self.ledger.read_text(encoding="utf-8"))

    def test_unknown_moment_refused(self):
        code, out, err = self.accept("whenever")
        self.assertEqual(code, 2)
        self.assertEqual(d.load_task("t1")["status"], "done")

    def test_claude_is_still_accepted_as_old_name_of_checks(self):
        args = d.build_parser().parse_args(["accept", "t1", "--moment", "plan", "--output", "x",
                                            "--quality", "y", "--claude", "z"])
        self.assertEqual(args.claude, "z")


class VerifyEnglishMarkersTest(DispatchTestCase):
    def test_quote_column_and_source_line(self):
        report = ("| # | Quote | Problem |\n|---|---|---|\n| 1 | the helper never works | vague |\n\n"
                  "- Source (SKILL.md): stays in charge\n")
        self.assertEqual(d.extract_quotes(report), ["the helper never works", "stays in charge"])


class UserAdapterTest(DispatchTestCase):
    def test_adapter_from_config_folder_is_listed_and_loaded(self):
        user_dir = self.tmp / "adapters"
        user_dir.mkdir()
        (user_dir / "codex.py").write_text(
            "from adapters import Adapter\n\n"
            "class Codex(Adapter):\n    name = 'codex'\n    agent_names = ('codex',)\n\n"
            "ADAPTER = Codex\n", encoding="utf-8")
        (user_dir / "_helpers.py").write_text("", encoding="utf-8")
        with mock.patch.object(d, "USER_ADAPTERS", user_dir):
            d._ADAPTER_CACHE.clear()
            self.assertEqual(adapters.available(user_dir), ("deepseek", "claude", "manual", "codex"))
            self.assertEqual(d.get_adapter("codex").name, "codex")

    def test_unknown_adapter_refused(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr", new=io.StringIO()):
            d.get_adapter("nope")


class DetectTest(DispatchTestCase):
    def detect(self, me, results):
        patches = [mock.patch.object(d.get_adapter(n), "detect", return_value=r) for n, r in results.items()]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        out = io.StringIO()
        with redirect_stdout(out):
            d.cmd_detect(argparse.Namespace(me=me))
        return out.getvalue()

    def test_same_agent_is_isolated_instance_and_different_agent_preferred(self):
        out = self.detect("claude-code", {"deepseek": (True, True, "dsh"), "claude": (True, True, "claude")})
        self.assertIn("- claude: isolated instance of the main agent; ready", out)
        self.assertIn("- deepseek: different agent; ready", out)
        self.assertIn("Recommended: deepseek (different agent)", out)

    def test_falls_back_to_isolated_instance(self):
        out = self.detect("claude-code", {"deepseek": (False, False, "dsh not found"),
                                          "claude": (True, True, "claude")})
        self.assertIn("Recommended: claude (isolated instance of the main agent)", out)

    def test_installed_different_agent_recommended_with_missing_step(self):
        out = self.detect("claude-code", {"deepseek": (True, False, "no key"), "claude": (True, True, "claude")})
        self.assertIn("installed, not ready", out)
        self.assertIn("Recommended: deepseek (different agent); still needed: no key", out)

    def test_nothing_installed(self):
        out = self.detect("codex", {"deepseek": (False, False, "-"), "claude": (False, False, "-")})
        self.assertIn("Recommended: no helper is installed", out)

    def test_without_me_every_helper_is_a_different_agent(self):
        out = self.detect("", {"deepseek": (False, False, "-"), "claude": (True, True, "claude")})
        self.assertIn("Main agent: not given", out)
        self.assertIn("- claude: different agent", out)

    def setUp(self):
        super().setUp()
        d.LANG = "en"


class StatusNotesTest(DispatchTestCase):
    def status(self):
        out = io.StringIO()
        with redirect_stdout(out):
            d.cmd_status(argparse.Namespace())
        return out.getvalue()

    def test_missing_config_is_reported(self):
        d.LANG = "en"
        d.CONFIG_FOUND = False
        self.assertIn("INSTALL.md", self.status())

    def test_ask_setting_shown(self):
        d.LANG = "en"
        self.assertIn("Ask before each task: yes", self.status())
        d.ASK_BEFORE_DISPATCH, d.NO_ASK_BELOW, d.BUDGET_CURRENCY = False, 2.0, "CNY"
        self.assertIn("go without asking", self.status())


class SensitiveWordsOptionalTest(DispatchTestCase):
    def test_check_runs_without_the_file(self):
        self.mk_task("t1", "done")
        self.sensitive_file.unlink()
        self.assertTrue(d.run_check("t1"))


class BoardWithoutDefaultHelperTest(DispatchTestCase):
    def test_board_written_without_default_helper(self):
        d.DEFAULT_ADAPTER = None
        err = io.StringIO()
        from contextlib import redirect_stderr
        with redirect_stderr(err):
            d.write_board()
        self.assertEqual(err.getvalue(), "")
        self.assertTrue(self.board.exists())


class DeepSeekFindsDshTest(DispatchTestCase):
    def test_falls_back_to_path_then_reports_how_to_install(self):
        from adapters.deepseek import DeepSeek
        a = DeepSeek({"dsh": "/nonexistent/dsh"})
        with mock.patch("adapters.deepseek.shutil.which", side_effect=lambda n: "/usr/local/bin/dsh" if n == "dsh" else None):
            self.assertEqual(a._dsh(), "/usr/local/bin/dsh")
        with mock.patch("adapters.deepseek.shutil.which", return_value=None):
            installed, ready, note = a.detect()
        self.assertFalse(installed)
        self.assertIn("@deepseek-ai/dsh", note[0])


class StatusWithoutConfigTest(DispatchTestCase):
    def test_no_ask_line_before_configuration(self):
        out = io.StringIO()
        with mock.patch.object(d, "CONFIG_FOUND", False), mock.patch.object(d, "LANG", "en"), redirect_stdout(out):
            d.cmd_status(argparse.Namespace())
        self.assertIn("No configuration", out.getvalue())
        self.assertNotIn("Ask before each task", out.getvalue())
