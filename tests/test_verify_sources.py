"""verify: quotes in quotation marks, gap rows, and only text that was there when the run started."""
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase


class VerifyQuoteFormsTest(DispatchTestCase):
    def setUp(self):
        super().setUp()
        self.mk_task("t")
        self.ws = self.harness / "t"
        (self.ws / "materials").mkdir()
        (self.ws / "materials" / "a.md").write_text("The status is not started yet.\nNext step: ship.\n",
                                                   encoding="utf-8")

    def verify(self, report):
        (self.ws / "report.md").write_text(report, encoding="utf-8")
        return self.cli(["verify", "t"])

    def test_quotes_in_quotation_marks_are_found(self):
        for mark in ('"{}"', "“{}”", "'{}'"):
            quote = mark.format("The status is not started yet.")
            code, out, err = self.verify(f"| # | Quote |\n|---|---|\n| 1 | {quote} |\n"
                                         f"\nSource (a.md): {quote}\n")
            self.assertEqual(code, 0, out + err)

    def test_english_gap_row_checks_its_anchor(self):
        code, out, err = self.verify("| # | Quote |\n|---|---|\n| 1 | (gap, no quote) anchor: Next step: ship. |\n")
        self.assertEqual(code, 0, out + err)
        code, _out, _err = self.verify("| # | Quote |\n|---|---|\n| 1 | (gap) anchor: Next step: launch. |\n")
        self.assertEqual(code, 1)


class VerifyBaselineTest(DispatchTestCase):
    """With a run baseline, text the helper wrote or edited afterwards does not count."""

    def setUp(self):
        super().setUp()
        self.mk_task("t")
        self.ws = self.harness / "t"
        (self.ws / "materials").mkdir()
        (self.ws / "materials" / "a.md").write_text("original sentence in the source.\n", encoding="utf-8")
        self.assertEqual(d.git(self.ws, "init", "-q").returncode, 0)
        d.git(self.ws, "add", "-A")
        self.assertEqual(d.git(self.ws, "commit", "-qm", "dispatch baseline 1").returncode, 0)

    def verify(self, quote):
        (self.ws / "report.md").write_text(f"Source (a.md): {quote}\n", encoding="utf-8")
        return self.cli(["verify", "t"])

    def test_quote_from_the_baseline_is_found(self):
        self.assertEqual(self.verify("original sentence in the source.")[0], 0)

    def test_material_edited_after_the_baseline_does_not_count(self):
        (self.ws / "materials" / "a.md").write_text("a sentence the helper made up.\n", encoding="utf-8")
        code, out, _err = self.verify("a sentence the helper made up.")
        self.assertEqual(code, 1)
        self.assertIn("materials/a.md", out)

    def test_helper_files_outside_materials_do_not_count(self):
        (self.ws / "materials").rename(self.ws / "src")   # no materials folder: the workspace is searched
        (self.ws / ".agent-home").mkdir()
        (self.ws / ".agent-home" / "log.jsonl").write_text("a sentence the helper made up.\n", encoding="utf-8")
        d.git(self.ws, "add", "-A")
        d.git(self.ws, "commit", "-qm", "dispatch baseline 2")
        with mock.patch.object(d.get_adapter("deepseek"), "scan_skip", return_value=(".agent-home",)):
            self.assertEqual(self.verify("a sentence the helper made up.")[0], 1)
            self.assertEqual(self.verify("original sentence in the source.")[0], 0)
