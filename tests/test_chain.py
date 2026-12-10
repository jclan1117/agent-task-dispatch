"""After one task finishes, start the next queued one."""
import io
import unittest
from contextlib import redirect_stdout
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase


class ChainTest(DispatchTestCase):
    def run_one(self, name, dsh):
        args = d.build_parser().parse_args(["run", name])
        with mock.patch.object(d, "run_check", return_value=True), mock.patch.object(d, "git"), \
             mock.patch.object(d, "run_agent", **dsh), \
             mock.patch.object(d.get_adapter("deepseek"), "minutes_to_peak", return_value=600), \
             mock.patch.object(d.subprocess, "Popen") as popen, redirect_stdout(io.StringIO()):
            try:
                args.func(args)
            except (SystemExit, RuntimeError):
                pass
        return [c.args[0] for c in popen.call_args_list]

    def test_finished_starts_next(self):
        self.mk_task("now", "new")
        self.mk_task("next", "queued", queued_at="2026-11-11 19:59:30")
        cmds = self.run_one("now", {"return_value": {"why": "finished", "cny": 0.1, "sec": 1}})
        self.assertTrue(any(c[-1] == "next" for c in cmds), cmds)

    def test_stopped_and_error_also_start_next(self):
        self.mk_task("a", "new")
        self.mk_task("q1", "queued", queued_at="2026-11-11 19:00:00")
        cmds = self.run_one("a", {"return_value": {"why": "cost", "cny": 5.1, "sec": 1}})
        self.assertTrue(any(c[-1] == "q1" for c in cmds))
        self.mk_task("b", "new")
        cmds = self.run_one("b", {"side_effect": RuntimeError("boom")})
        self.assertTrue(any(c[-1] == "q1" for c in cmds))

    def test_peak_does_not_start(self):
        self.mk_task("now", "new")
        self.mk_task("next", "queued", queued_at="2026-11-11 19:59:30")
        with mock.patch.object(d.get_adapter("deepseek"), "minutes_to_peak", return_value=10):
            args = d.build_parser().parse_args(["run", "now"])
            with mock.patch.object(d, "run_check", return_value=True), mock.patch.object(d, "git"), \
                 mock.patch.object(d, "run_agent", return_value={"why": "finished", "cny": 0, "sec": 1}), \
                 mock.patch.object(d.subprocess, "Popen") as popen, redirect_stdout(io.StringIO()):
                args.func(args)
        self.assertEqual(popen.call_count, 0)


if __name__ == "__main__":
    unittest.main()
