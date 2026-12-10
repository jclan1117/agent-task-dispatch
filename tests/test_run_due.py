"""run-due checks peak hours with each queued task's own adapter (Claude has no peak)."""
import argparse
import io
from contextlib import redirect_stdout
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase


class RunDueAdapterPeakTest(DispatchTestCase):
    def test_run_due_claude_has_no_peak(self):
        self.mk_task("c", "queued", adapter="claude", currency="USD", cap=5.0,
                     queued_at="2026-11-06 10:00:00", queued_brief_review=False)
        with mock.patch.object(d.subprocess, "Popen") as popen, redirect_stdout(io.StringIO()):
            d.cmd_run_due(argparse.Namespace())
        popen.assert_called_once()
        self.assertTrue(popen.call_args.args[0][-1] == "c")

    def test_run_due_deepseek_waits_near_peak(self):
        self.mk_task("d", "queued", queued_at="2026-11-06 10:00:00", queued_brief_review=False)
        with mock.patch.object(d.get_adapter("deepseek"), "minutes_to_peak", return_value=10), \
             mock.patch.object(d.subprocess, "Popen") as popen, redirect_stdout(io.StringIO()):
            d.cmd_run_due(argparse.Namespace())
        popen.assert_not_called()
