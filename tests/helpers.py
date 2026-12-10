"""Base class for all test cases; isolates every path setting to a temp directory."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import dispatch as d


class DispatchTestCase(unittest.TestCase):
    """setUp builds a temp directory and points every path into it via d.configure(); tearDown restores."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.tmp = root
        self.harness = root / "h"
        self.control = self.harness / "_control"
        self.runs_dir = self.control / "runs"
        self.ledger = root / "ledger.md"
        self.board = root / "board.md"
        self.packs_dir = root / "packs"
        self.pack_root = root / "vault"
        self.sensitive_file = root / "sensitive.txt"
        self.writing_file = root / "writing-standard.md"

        # Two files must exist: an (empty) sensitive-words file and a (minimal) writing standard.
        self.sensitive_file.write_text("", encoding="utf-8")
        self.writing_file.write_text("### 写作与文档质量\n按这些要求写。\n", encoding="utf-8")

        self._saved = self._snapshot()
        d.configure({
            "language": "zh",
            "timezone": "Asia/Shanghai",
            "workspace_root": str(self.harness),
            "default_adapter": "deepseek",
            "ledger": str(self.ledger),
            "board": str(self.board),
            "packs_dir": str(self.packs_dir),
            "pack_source_root": str(self.pack_root),
            "sensitive_words": str(self.sensitive_file),
            "writing_standard": {"file": str(self.writing_file)},
            # Point adapter key files at non-existent temp paths to avoid reading the home directory.
            "adapters": {
                "deepseek": {"api_key_file": str(root / "no-deepseek-key"), "dsh": "dsh"},
                "claude": {"token_file": str(root / "no-claude-token"), "bin": "claude"},
            },
        })

        # Completion standard 4: these module variables must all be under the temp directory.
        for name in ("HARNESS", "BOARD", "LEDGER", "CONTROL", "PACKS_DIR", "SENSITIVE_WORDS_FILE"):
            value = Path(getattr(d, name))
            self.assertTrue(value.is_relative_to(root), f"{name}={value} is not under the temp directory {root}")

        # Pin peak, balance and minutes-to-peak so results do not depend on the time of day;
        # tests that exercise these behaviors override them with mocks inside their own bodies.
        adapter = d.get_adapter("deepseek")
        for method, value in (("is_peak", False), ("minutes_to_peak", 0), ("balance", None)):
            p = mock.patch.object(adapter, method, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self._restore(self._saved)

    def _snapshot(self):
        names = ("CFG", "LANG", "TZ", "HARNESS", "CONTROL", "RUNS_DIR", "LEDGER", "LEDGER_LINK",
                 "BOARD", "PACKS_DIR", "PACK_ROOT", "SENSITIVE_WORDS_FILE", "SECRET_FILES",
                 "SECRET_JSON_FILES", "SENSITIVE_PATH_PARTS", "EXTRA_DENY_READ",
                 "WRITING_STANDARD_FILE", "WRITING_STANDARD_HEADING", "DEFAULT_ADAPTER",
                 "ADAPTER_SETTINGS", "WEEK_BUDGET", "WEEK_BUDGET_OVERRIDE", "BUDGET_CURRENCY",
                 "READ_ALLOW", "ALWAYS_DEPS", "ALWAYS_PUBLIC")
        return {n: getattr(d, n, None) for n in names}

    def _restore(self, saved):
        for name, value in saved.items():
            setattr(d, name, value)
        d._ADAPTER_CACHE.clear()

    # ── Common helpers ────────────────────────────────────────────────────────

    def mk_task(self, name, status="done", runs=(), **kw):
        """Build a minimal task workspace. Defaults to old fields (cap_cny, network deepseek,
        no adapter), so it also tests the compatible read of old task.json."""
        ws = self.harness / name
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "TASK.md").write_text("# 任务：写好了\n", encoding="utf-8")
        task = {"name": name, "status": status, "model": "pro", "cap_cny": 5.0,
                "timeout_sec": 1800, "network": "deepseek", "kind": "review",
                "created": "2026-11-12 10:00", "runs": list(runs), **kw}
        (ws / "task.json").write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
        return ws

    def new_task(self, name="t1", extra=None):
        """Create a real new-format task via cmd_new (git is mocked, no real repo)."""
        argv = ["new", name] + (extra or [])
        args = d.build_parser().parse_args(argv)
        with mock.patch.object(d, "git", return_value=mock.Mock(returncode=0)), \
             redirect_stdout(io.StringIO()):
            args.func(args)
        return d.load_task(name)

    def set_task(self, name, **fields):
        task = d.load_task(name)
        task.update(fields)
        d.save_task(task)
        return task

    def fill_task(self, name):
        (self.harness / name / "TASK.md").write_text(
            "# 任务：\n\n## 1. 目的\n已经写好的目的，不是空模板。\n", encoding="utf-8")

    def cli(self, argv):
        args = d.build_parser().parse_args(argv)
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with redirect_stdout(out), redirect_stderr(err):
            try:
                args.func(args)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def run_cmd(self, argv):
        args = d.build_parser().parse_args(argv)
        try:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                args.func(args)
            return 0
        except SystemExit as e:
            return e.code

    def health_text(self):
        path = self.control / "health.log"
        return path.read_text(encoding="utf-8") if path.exists() else ""
