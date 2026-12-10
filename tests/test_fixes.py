"""Offline tests for ten fixes in dispatch.py (ported from the old test_fixes.py). Does not call real dsh or the network."""
import io
import json
import os
import random
import sqlite3
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase


class FixesBase(DispatchTestCase):
    def setUp(self):
        super().setUp()
        self.ledger.write_text("| 日期 | 任务 |\n|---|---|\n| 旧 | 行 |\n", encoding="utf-8")


class ScanEncodingTest(DispatchTestCase):
    """Fix 1: the secret scan catches UTF-16 / GBK and does not falsely block binary."""

    def setUp(self):
        super().setUp()
        self.ws = self.tmp

    def scan(self):
        return d.scan(self.ws, secret_values=["real-secret-value"], words=["敏感名字"])

    def rules(self):
        return sorted(r for _, r in self.scan())

    def test_utf8_sensitive_word(self):
        (self.ws / "u.txt").write_bytes("这里有敏感名字".encode("utf-8"))
        self.assertEqual(self.rules(), ["敏感词"])

    def test_utf16_le_with_bom_sensitive_word(self):
        (self.ws / "b.txt").write_bytes("这是敏感名字的内容".encode("utf-16"))
        self.assertEqual(self.rules(), ["敏感词"])

    def test_utf16_le_without_bom_sensitive_word(self):
        (self.ws / "n.txt").write_bytes("这是敏感名字的内容".encode("utf-16-le"))
        self.assertEqual(self.rules(), ["敏感词"])

    def test_gbk_sensitive_word(self):
        (self.ws / "g.txt").write_bytes("这里有敏感名字".encode("gbk"))
        self.assertEqual(self.rules(), ["敏感词"])

    def test_utf16_ascii_secret_pattern(self):
        (self.ws / "k.txt").write_bytes(("key = sk-" + "a" * 32).encode("utf-16"))
        self.assertEqual(self.rules(), ["密钥"])

    def test_secret_value_in_utf16(self):
        (self.ws / "v.txt").write_bytes("real-secret-value".encode("utf-16-le"))
        self.assertEqual(self.rules(), ["密钥"])

    def test_png_header_plus_random_not_blocked(self):
        (self.ws / "img.png").write_bytes(b"\x89PNG\r\n\x1a\n" + random.Random(1).randbytes(512))
        self.assertEqual(self.rules(), [])

    def test_sqlite_not_blocked(self):
        path = self.ws / "db.sqlite"
        con = sqlite3.connect(str(path))
        con.execute("create table t(x)")
        con.execute("insert into t values ('hello')")
        con.commit()
        con.close()
        self.assertEqual(self.rules(), [])

    def test_random_bytes_not_blocked(self):
        (self.ws / "r.bin").write_bytes(random.Random(12345).randbytes(1024))
        self.assertEqual(self.rules(), [])


class RunErrorAndProgressTest(FixesBase):
    """Fix 2: a run_agent exception lands in stopped and keeps a run record; progress.json is written on a schedule."""

    def test_run_error_recovers_status_and_records_run(self):
        self.new_task("t1")
        self.fill_task("t1")
        with mock.patch.object(d, "run_check", return_value=True), \
             mock.patch.object(d, "git", return_value=mock.Mock(returncode=0)), \
             mock.patch.object(d, "run_agent", side_effect=KeyError("DEEPSEEK_API_KEY")):
            args = d.build_parser().parse_args(["run", "t1"])
            with self.assertRaises(KeyError):
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    args.func(args)
        task = d.load_task("t1")
        self.assertEqual(task["status"], "stopped")
        self.assertNotIn("pid", task)
        self.assertEqual(len(task["runs"]), 1)
        self.assertTrue(task["runs"][0]["why"].startswith("error: KeyError:"))
        self.assertEqual(task["runs"][0]["note"], "无进度记录")
        self.assertIsNone(task["runs"][0]["cost"])

    def test_progress_writer_fields_and_throttle(self):
        run_dir = self.runs_dir / "t1-20261111-000000"
        run_dir.mkdir(parents=True)
        pw = d.ProgressWriter(run_dir)
        self.assertTrue(pw.maybe_write(0.0, force=True))
        first = json.loads((run_dir / "progress.json").read_text(encoding="utf-8"))
        self.assertEqual(first["cost"], 0.0)
        self.assertEqual(first["steps"], 0)
        self.assertRegex(first["updated_at"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

        pw.steps = 3
        self.assertFalse(pw.maybe_write(0.04))
        self.assertEqual(json.loads((run_dir / "progress.json").read_text(encoding="utf-8"))["cost"], 0.0)

        self.assertTrue(pw.maybe_write(0.06))
        data = json.loads((run_dir / "progress.json").read_text(encoding="utf-8"))
        self.assertEqual(data["cost"], 0.06)
        self.assertEqual(data["steps"], 3)

    def test_progress_writer_writes_after_60_seconds(self):
        run_dir = self.runs_dir / "t1-20261111-000001"
        run_dir.mkdir(parents=True)
        clock = [1000.0]
        with mock.patch.object(d.time, "monotonic", side_effect=lambda: clock[0]):
            pw = d.ProgressWriter(run_dir)
            pw.maybe_write(0.0, force=True)
            self.assertFalse(pw.maybe_write(0.01))
            clock[0] = 1061.0
            self.assertTrue(pw.maybe_write(0.01))


class AcceptRejectStatusTest(FixesBase):
    """Fix 3: only done/stopped/interrupted with non-empty runs can be accepted or rejected."""

    def accept_argv(self, name):
        return ["accept", name, "--moment", "查事实", "--output", "x", "--quality", "y", "--claude", "z"]

    def reject_argv(self, name):
        return ["reject", name, "--reason", "不行"]

    def test_accept_rejects_new(self):
        self.new_task("t1")
        self.assertEqual(self.run_cmd(self.accept_argv("t1")), 2)
        self.assertEqual(d.load_task("t1")["status"], "new")
        self.assertNotIn("t1", self.ledger.read_text(encoding="utf-8"))

    def test_accept_rejects_blocked_queued_accepted_rejected(self):
        for status in ("blocked", "queued", "accepted", "rejected"):
            with self.subTest(status=status):
                name = f"t{status}"
                self.new_task(name)
                runs = [{"why": "finished", "cny": 0.1, "sec": 1}] if status in ("accepted", "rejected") else []
                self.set_task(name, status=status, runs=runs)
                self.assertEqual(self.run_cmd(self.accept_argv(name)), 2)
                self.assertEqual(d.load_task(name)["status"], status)

    def test_accept_rejects_done_without_runs(self):
        self.new_task("t1")
        self.set_task("t1", status="done", runs=[])
        self.assertEqual(self.run_cmd(self.accept_argv("t1")), 2)
        self.assertEqual(d.load_task("t1")["status"], "done")

    def test_accept_rejects_running_alive(self):
        self.new_task("t1")
        now = datetime.now(d.TZ)
        self.set_task("t1", status="running", pid=os.getpid(),
                      started_at=now.strftime("%Y-%m-%d %H:%M:%S"), runs=[])
        with mock.patch.object(d, "_ps_start_time", return_value=now):
            self.assertEqual(self.run_cmd(self.accept_argv("t1")), 2)
        self.assertEqual(d.load_task("t1")["status"], "running")

    def test_reject_rejects_new(self):
        self.new_task("t1")
        self.assertEqual(self.run_cmd(self.reject_argv("t1")), 2)
        self.assertEqual(d.load_task("t1")["status"], "new")

    def test_accept_allows_done_with_runs(self):
        self.new_task("t1")
        self.set_task("t1", status="done", runs=[{"why": "finished", "cny": 0.12, "sec": 30}])
        self.assertEqual(self.run_cmd(self.accept_argv("t1")), 0)
        self.assertEqual(d.load_task("t1")["status"], "accepted")
        self.assertIn("t1", self.ledger.read_text(encoding="utf-8"))

    def test_accept_treats_dead_running_as_interrupted(self):
        self.new_task("t1")
        self.set_task("t1", status="running", pid=999999, runs=[])
        self.assertEqual(self.run_cmd(self.accept_argv("t1")), 0)
        task = d.load_task("t1")
        self.assertEqual(task["status"], "accepted")
        self.assertTrue(any(r["why"] == "interrupted" for r in task["runs"]))


class ProcessStateTest(FixesBase):
    """Fixes 4/5: pid reuse, running past timeout, interrupted persisted and health.log."""

    def running_task(self, started_at, timeout_sec=100, pid=None, name="t1"):
        self.new_task(name)
        self.set_task(name, status="running", pid=pid if pid is not None else os.getpid(),
                      started_at=started_at, timeout_sec=timeout_sec, runs=[])
        return name

    def test_pid_reuse_marks_interrupted(self):
        now = datetime.now(d.TZ)
        name = self.running_task(now.strftime("%Y-%m-%d %H:%M:%S"), timeout_sec=100)
        with mock.patch.object(d, "_ps_start_time", return_value=now - timedelta(seconds=1000)):
            still, display = d.reconcile_running(d.load_task(name))
        self.assertFalse(still)
        self.assertEqual(display, "interrupted")
        task = d.load_task(name)
        self.assertEqual(task["status"], "interrupted")
        self.assertIn("interrupted_at", task)
        self.assertTrue(any(r["why"] == "interrupted" for r in task["runs"]))
        self.assertIn("interrupted", self.health_text())

    def test_timeout_still_running_not_interrupted(self):
        now = datetime.now(d.TZ)
        start = now - timedelta(seconds=2000)
        name = self.running_task(start.strftime("%Y-%m-%d %H:%M:%S"), timeout_sec=100)
        with mock.patch.object(d, "_ps_start_time", return_value=start):
            still, display = d.reconcile_running(d.load_task(name))
        self.assertTrue(still)
        self.assertIn("running（超时", display)
        task = d.load_task(name)
        self.assertEqual(task["status"], "running")
        self.assertIn("超时仍在运行", self.health_text())

    def test_ps_failure_falls_back_to_alive_and_logs(self):
        now = datetime.now(d.TZ)
        name = self.running_task(now.strftime("%Y-%m-%d %H:%M:%S"), timeout_sec=100000)
        with mock.patch.object(d, "_ps_start_time", return_value=None):
            still, display = d.reconcile_running(d.load_task(name))
        self.assertTrue(still)
        self.assertEqual(display, "running")
        self.assertIn("ps 失败", self.health_text())

    def test_status_persists_interrupted_and_health_log(self):
        self.new_task("t1")
        self.set_task("t1", status="running", pid=999999, runs=[])
        out = io.StringIO()
        with redirect_stdout(out):
            d.cmd_status(mock.Mock())
        task = d.load_task("t1")
        self.assertEqual(task["status"], "interrupted")
        self.assertIn("interrupted_at", task)
        self.assertTrue(any(r["why"] == "interrupted" for r in task["runs"]))
        self.assertIn("interrupted", out.getvalue())
        line = [ln for ln in self.health_text().splitlines() if "interrupted" in ln][0]
        parts = line.split("\t")
        self.assertEqual(len(parts), 4)
        self.assertEqual(parts[1], "t1")
        self.assertEqual(parts[2], "interrupted")

    def test_run_due_persists_interrupted_then_starts_queued(self):
        self.new_task("a")
        self.set_task("a", status="running", pid=999999, runs=[])
        self.new_task("b")
        self.set_task("b", status="queued", queued_at="2026-11-06 10:00:00", queued_brief_review=False)
        with mock.patch.object(d.get_adapter("deepseek"), "minutes_to_peak", return_value=600), \
             mock.patch.object(d.subprocess, "Popen") as popen, \
             redirect_stdout(io.StringIO()):
            d.cmd_run_due(mock.Mock())
        self.assertEqual(d.load_task("a")["status"], "interrupted")
        self.assertEqual(popen.call_count, 1)
        self.assertIn("interrupted", self.health_text())

    def test_timeout_health_log_deduped_within_hour(self):
        now = datetime.now(d.TZ)
        start = now - timedelta(seconds=2000)
        name = self.running_task(start.strftime("%Y-%m-%d %H:%M:%S"), timeout_sec=100)
        with mock.patch.object(d, "_ps_start_time", return_value=start):
            d.reconcile_running(d.load_task(name))
            d.reconcile_running(d.load_task(name))
        self.assertEqual(self.health_text().count("超时仍在运行"), 1)


class SingleRunTest(FixesBase):
    """Fix 6: run refuses when another task is running and its process is alive."""

    def test_run_refuses_when_another_running_alive(self):
        self.new_task("a")
        now = datetime.now(d.TZ)
        self.set_task("a", status="running", pid=os.getpid(),
                      started_at=now.strftime("%Y-%m-%d %H:%M:%S"), runs=[])
        self.new_task("b")
        self.fill_task("b")
        with mock.patch.object(d, "_ps_start_time", return_value=now):
            self.assertEqual(self.run_cmd(["run", "b"]), 2)
        self.assertEqual(d.load_task("b")["status"], "new")

    def test_run_refuses_same_task_running_alive(self):
        self.new_task("t1")
        now = datetime.now(d.TZ)
        self.set_task("t1", status="running", pid=os.getpid(),
                      started_at=now.strftime("%Y-%m-%d %H:%M:%S"), runs=[])
        with mock.patch.object(d, "_ps_start_time", return_value=now):
            self.assertEqual(self.run_cmd(["run", "t1"]), 2)

    def test_run_allows_when_no_running(self):
        self.new_task("t1")
        self.fill_task("t1")
        result = {"why": "finished", "model": "flash", "cny": 0.0, "sec": 1,
                  "tokens": 0, "searches": 0, "tools": {}, "rc": 0,
                  "at": d.now_local("%Y-%m-%d %H:%M")}
        with mock.patch.object(d, "run_check", return_value=True), \
             mock.patch.object(d, "git", return_value=mock.Mock(returncode=0)), \
             mock.patch.object(d, "run_agent", return_value=result), \
             redirect_stdout(io.StringIO()):
            args = d.build_parser().parse_args(["run", "t1"])
            args.func(args)
        self.assertEqual(d.load_task("t1")["status"], "done")


class EmptyTemplateTest(FixesBase):
    """Fix 7: run / --brief-review refuse when TASK.md is still the empty template."""

    def test_brief_review_refuses_empty_template(self):
        self.new_task("t1")
        self.assertEqual(self.run_cmd(["run", "t1", "--brief-review"]), 2)
        self.assertEqual(d.load_task("t1")["status"], "new")

    def test_run_refuses_empty_template(self):
        self.new_task("t1")
        self.assertEqual(self.run_cmd(["run", "t1"]), 2)

    def test_run_allows_filled_template(self):
        self.new_task("t1")
        self.fill_task("t1")
        result = {"why": "finished", "model": "flash", "cny": 0.0, "sec": 1,
                  "tokens": 0, "searches": 0, "tools": {}, "rc": 0,
                  "at": d.now_local("%Y-%m-%d %H:%M")}
        with mock.patch.object(d, "run_check", return_value=True), \
             mock.patch.object(d, "git", return_value=mock.Mock(returncode=0)), \
             mock.patch.object(d, "run_agent", return_value=result), \
             redirect_stdout(io.StringIO()):
            args = d.build_parser().parse_args(["run", "t1"])
            args.func(args)
        self.assertEqual(d.load_task("t1")["status"], "done")


class NewValidationTest(FixesBase):
    """Fix 8: --cap / --timeout must be greater than 0."""

    def test_new_rejects_nonpositive_cap(self):
        for cap in ("0", "-5"):
            with self.subTest(cap=cap):
                self.assertEqual(self.run_cmd(["new", "t", "--cap", cap]), 2)
                self.assertFalse((self.harness / "t").exists())

    def test_new_rejects_nonpositive_timeout(self):
        self.assertEqual(self.run_cmd(["new", "t", "--timeout", "0"]), 2)
        self.assertFalse((self.harness / "t").exists())

    def test_new_allows_positive(self):
        self.new_task("t1", extra=["--cap", "0.5", "--timeout", "60"])
        self.assertEqual(d.load_task("t1")["cap"], 0.5)
        self.assertEqual(d.load_task("t1")["timeout_sec"], 60)


class MomentTest(FixesBase):
    """Fix 9: --moment accepts only the 8 labels; --moment-note joins as 'label: note'."""

    def accept_argv(self, name, moment, note=None):
        argv = ["accept", name, "--moment", moment, "--output", "x", "--quality", "y", "--claude", "z"]
        if note is not None:
            argv += ["--moment-note", note]
        return argv

    def prepare_done(self, name="t1"):
        self.new_task(name)
        self.set_task(name, status="done", runs=[{"why": "finished", "cny": 0.12, "sec": 30}])

    def test_rejects_invalid_moment(self):
        self.prepare_done()
        self.assertEqual(self.run_cmd(self.accept_argv("t1", "④")), 2)
        self.assertEqual(d.load_task("t1")["status"], "done")

    def test_accepts_each_valid_label(self):
        for label in d.MOMENT_LABELS:
            with self.subTest(label=label):
                name = "t" + str(d.MOMENT_LABELS.index(label))
                self.prepare_done(name)
                self.assertEqual(self.run_cmd(self.accept_argv(name, label)), 0)
                self.assertEqual(d.load_task(name)["status"], "accepted")

    def test_moment_note_writes_label_colon_note(self):
        self.prepare_done()
        self.assertEqual(self.run_cmd(self.accept_argv("t1", "查事实", "核对了几处")), 0)
        self.assertIn("查事实：核对了几处", self.ledger.read_text(encoding="utf-8"))

    def test_moment_note_newline_becomes_space(self):
        self.prepare_done()
        self.assertEqual(self.run_cmd(self.accept_argv("t1", "查事实", "第一行\n第二行")), 0)
        self.assertIn("查事实：第一行 第二行", self.ledger.read_text(encoding="utf-8"))

    def test_moment_trimmed(self):
        self.prepare_done()
        self.assertEqual(self.run_cmd(self.accept_argv("t1", "  查事实  ")), 0)
        self.assertEqual(d.load_task("t1")["status"], "accepted")


class BriefReviewFlashTest(FixesBase):
    """Fix 10: --brief-review uses flash; a formal run uses the task's model."""

    def run_and_capture_model(self, argv, model="pro"):
        captured = []

        def fake_run_agent(task, prompt, run_dir, model=None, **kw):
            captured.append(model)
            return {"why": "finished", "model": model, "cny": 0.0, "sec": 1,
                    "tokens": 0, "searches": 0, "tools": {}, "rc": 0,
                    "at": d.now_local("%Y-%m-%d %H:%M")}

        self.new_task("t1")
        self.set_task("t1", model=model)
        self.fill_task("t1")
        with mock.patch.object(d, "run_check", return_value=True), \
             mock.patch.object(d, "git", return_value=mock.Mock(returncode=0)), \
             mock.patch.object(d, "run_agent", side_effect=fake_run_agent), \
             redirect_stdout(io.StringIO()):
            args = d.build_parser().parse_args(argv)
            args.func(args)
        return captured, d.load_task("t1")

    def test_brief_review_uses_flash(self):
        captured, task = self.run_and_capture_model(["run", "t1", "--brief-review"], model="pro")
        self.assertEqual(captured, ["flash"])
        self.assertEqual(task["runs"][0]["model"], "flash")

    def test_formal_run_uses_task_model(self):
        captured, task = self.run_and_capture_model(["run", "t1"], model="pro")
        self.assertEqual(captured, ["pro"])
        self.assertEqual(task["runs"][0]["model"], "pro")


if __name__ == "__main__":
    unittest.main()
