"""A run's limits and records: the spending cap, the timeout, leaving early, interrupted runs, the queue."""
import json
from datetime import datetime
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase


class StepMeter(d.adapters.Meter):
    """Each event adds 2 to the cost; a "session" field sets the session; "final" finishes."""

    def feed(self, event, peak):
        self.cost = (self.cost or 0) + 2
        if event.get("session"):
            self.session = event["session"]
        if event.get("type") == "final":
            self.finished = True


class FakeProc:
    pid = 999999

    def __init__(self, lines, fail_after=None):
        self.stdin = mock.MagicMock()
        self.stderr = iter([])
        self.returncode = None
        self._lines = lines
        self._fail_after = fail_after

    @property
    def stdout(self):
        for i, line in enumerate(self._lines):
            if self._fail_after is not None and i == self._fail_after:
                raise RuntimeError("the reader broke")
            yield json.dumps(line) + "\n"

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = 0
        return 0


class RunAgentLimitsTest(DispatchTestCase):
    def setUp(self):
        super().setUp()
        self.mk_task("t", "running", cap=5.0)
        self.run_dir = self.runs_dir / "t-1"
        self.run_dir.mkdir(parents=True)
        self.adapter = d.get_adapter("deepseek")
        self.proxy = mock.MagicMock()

    def run_with(self, proc, timer_fires=False, stage="task"):
        def fake_popen(cmd, *a, **k):
            for name in ("stdout", "stderr"):
                f = k.get(name)
                if f is not None and hasattr(f, "close"):
                    f.close()
            return proc if cmd[0] == "/usr/bin/sandbox-exec" else self.proxy

        class FakeTimer:
            def __init__(self, sec, fn):
                self.fn = fn

            def start(self):
                if timer_fires:
                    self.fn()

            def cancel(self):
                pass

        launch = d.adapters.Launch(argv=["helper"], env={}, stdin=None)
        task = d.load_task("t")
        with mock.patch.object(self.adapter, "prepare", return_value=launch), \
             mock.patch.object(self.adapter, "meter", side_effect=lambda model: StepMeter(model)), \
             mock.patch.object(d.subprocess, "Popen", side_effect=fake_popen), \
             mock.patch.object(d.threading, "Timer", FakeTimer), \
             mock.patch.object(d.time, "sleep"), \
             mock.patch.object(d, "_sandboxed_here", return_value=[]), \
             mock.patch.object(d, "kill_group") as kill:
            try:
                result = d.run_agent(task, "go", self.run_dir, stage=stage)
            except RuntimeError as exc:
                result = exc
        return result, kill

    def progress(self):
        return json.loads((self.run_dir / "progress.json").read_text(encoding="utf-8"))

    def test_spending_cap_stops_the_helper(self):
        proc = FakeProc([{"type": "step"}] * 5)
        result, kill = self.run_with(proc)
        self.assertEqual(result["why"], "cost")
        self.assertEqual(result["cost"], 6)   # the third event passed the cap of 5
        kill.assert_any_call(proc.pid)

    def test_timeout_stops_the_helper(self):
        proc = FakeProc([{"type": "step"}, {"type": "final"}])
        result, kill = self.run_with(proc, timer_fires=True)
        self.assertEqual(result["why"], "time")
        kill.assert_any_call(proc.pid)

    def test_leaving_early_stops_the_helper_and_the_proxy(self):
        proc = FakeProc([{"type": "step"}] * 3, fail_after=1)
        result, kill = self.run_with(proc)
        self.assertIsInstance(result, RuntimeError)
        kill.assert_called_once_with(proc.pid)
        self.proxy.terminate.assert_called_once()

    def test_progress_records_the_session_and_stage(self):
        proc = FakeProc([{"type": "step", "session": "s-new"}, {"type": "final"}])
        result, _kill = self.run_with(proc, stage="continue")
        self.assertEqual(result["why"], "finished")
        self.assertEqual(self.progress()["session"], "s-new")
        self.assertEqual(self.progress()["stage"], "continue")


class InterruptedRunTest(DispatchTestCase):
    def interrupted_task(self, name="t"):
        run_dir = self.runs_dir / f"{name}-1"
        run_dir.mkdir(parents=True)
        (run_dir / "progress.json").write_text(json.dumps(
            {"cost": 3.2, "stage": "task", "session": "s-cut"}), encoding="utf-8")
        self.mk_task(name, "running", runs=[{"stage": "task", "session": "s-old", "cny": 1.0}],
                     run_dir=str(run_dir), pid=999999, started_at="2026-11-12 10:00:00")

    def test_interrupted_record_keeps_cost_and_session(self):
        self.interrupted_task()
        with mock.patch.object(d, "process_alive", return_value=False):
            still, _ = d.reconcile_running(d.load_task("t"))
        self.assertFalse(still)
        last = d.load_task("t")["runs"][-1]
        self.assertEqual((last["why"], last["cost"], last["session"]), ("interrupted", 3.2, "s-cut"))
        self.assertEqual(d._last_session(d.load_task("t")), "s-cut")

    def test_run_keeps_the_interrupted_record_it_finds(self):
        self.interrupted_task()
        with mock.patch.object(d, "process_alive", return_value=False), \
             mock.patch.object(d, "run_check", return_value=True), mock.patch.object(d, "git"), \
             mock.patch.object(d, "run_agent", return_value={"why": "finished", "cost": 0.5}) as rd, \
             mock.patch.object(d, "_start_next_queued"):
            code, _out, err = self.cli(["run", "t", "--continue", "go on"])
        self.assertEqual(code, 0, err)
        self.assertEqual(rd.call_args.kwargs["session"], "s-cut")
        runs = d.load_task("t")["runs"]
        self.assertEqual([r.get("why") for r in runs], [None, "interrupted", "finished"])
        self.assertEqual(runs[1]["cost"], 3.2)

    def test_started_at_is_the_process_start(self):
        self.mk_task("t", "new")
        with mock.patch.object(d, "run_check", return_value=True), mock.patch.object(d, "git"), \
             mock.patch.object(d, "run_agent", return_value={"why": "finished", "cost": 0.5}), \
             mock.patch.object(d, "_start_next_queued"):
            self.assertEqual(self.cli(["run", "t"])[0], 0)
        expected = datetime.fromtimestamp(d._PROCESS_T0, d.TZ).strftime("%Y-%m-%d %H:%M:%S")
        self.assertEqual(d.load_task("t")["started_at"], expected)


class QueueChecksTest(DispatchTestCase):
    def test_queue_refuses_running_and_accepted_tasks(self):
        for status in ("running", "queued", "accepted", "rejected"):
            self.mk_task(f"t-{status}", status)
            code, _out, _err = self.cli(["queue", f"t-{status}"])
            self.assertEqual(code, 2, status)
            self.assertEqual(d.load_task(f"t-{status}")["status"], status)

    def test_queue_refuses_an_empty_brief(self):
        self.new_task("t1")
        code, _out, err = self.cli(["queue", "t1"])
        self.assertEqual(code, 2)
        self.assertIn("空模板", err)
        self.assertEqual(d.load_task("t1")["status"], "new")

    def test_queued_task_that_cannot_start_is_blocked(self):
        self.new_task("t1")
        self.set_task("t1", status="queued", queued_at="2026-11-12 10:00:00")
        code, _out, _err = self.cli(["run", "t1"])
        self.assertEqual(code, 2)
        task = d.load_task("t1")
        self.assertEqual(task["status"], "blocked")
        self.assertIn("空模板", task["blocked_reason"])

    def test_queued_task_stays_queued_while_another_runs(self):
        self.mk_task("t1", "queued", queued_at="2026-11-12 10:00:00")
        self.mk_task("t2", "running", pid=999999)
        with mock.patch.object(d, "reconcile_running", return_value=(True, "running")):
            code, _out, _err = self.cli(["run", "t1"])
        self.assertEqual(code, 2)
        self.assertEqual(d.load_task("t1")["status"], "queued")

    def test_run_due_skips_a_task_whose_helper_is_near_peak(self):
        # setUp pins DeepSeek's minutes_to_peak at 0; the Claude helper has no peak hours.
        self.mk_task("t1", "queued", queued_at="2026-11-12 10:00:00")
        self.mk_task("t2", "queued", queued_at="2026-11-12 11:00:00", adapter="claude")
        with mock.patch.object(d.subprocess, "Popen") as popen:
            code, _out, err = self.cli(["run-due"])
        self.assertEqual(code, 0, err)
        self.assertIn("t2", popen.call_args.args[0])
