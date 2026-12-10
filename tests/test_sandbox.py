"""The sandbox: profile contents, switches, what was blocked, the helper's home folder (any system),
and probes that run commands under the real profile with sandbox-exec (macOS only)."""

import glob
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

import dispatch as d
from tests.helpers import DispatchTestCase

SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")


class FenceRulesTest(DispatchTestCase):
    def rules(self):
        return d.fence_rules(self.harness / "t1", 1234, d.get_adapter("deepseek"))

    def test_writes_only_the_workspace_and_not_its_task_files(self):
        rules = self.rules()
        ws = os.path.realpath(self.harness / "t1")
        allow_ws = rules.index(f'(allow file-write* (subpath "{ws}")')
        self.assertLess(rules.index('(deny file-write* (subpath "/"))'), allow_ws)
        for name in (".git", ".gitignore", "TASK.md", "AGENTS.md", "START.md", "task.json",
                     "materials", "材料", "writing-standard.md", "写作标准.md"):
            self.assertGreater(rules.index(f'(subpath "{ws}/{name}")'), allow_ws, name)
        self.assertNotIn("TASK-REVIEW.md", rules)   # the brief review writes it

    def test_other_limits(self):
        rules = self.rules()
        for rule in ("(deny appleevent-send)", "(deny lsopen)", "com.apple.pasteboard.1",
                     "com.apple.SecurityServer", "(deny user-preference-write)", "(deny signal)",
                     "(allow signal (target same-sandbox))", '(subpath "/private/tmp")', '(subpath "/Volumes")'):
            self.assertIn(rule, rules)
        self.assertNotIn("mDNSResponder", rules)

    def test_folders_above_the_workspace_can_be_looked_at_after_every_deny(self):
        rules = self.rules()
        harness = os.path.realpath(self.harness)
        metadata = rules.index("(allow file-read-metadata")
        self.assertGreater(metadata, rules.index(f'(deny file-read* (subpath "{harness}"))'))
        self.assertIn(f'(literal "{harness}")', rules[metadata:rules.index(")", rules.index(harness, metadata))+1])

    def test_deny_read_takes_names_home_paths_and_absolute_paths(self):
        home = self.tmp / "home"
        outside = self.tmp / "private-elsewhere"
        with mock.patch.object(d, "HOME", home), \
             mock.patch.object(d, "EXTRA_DENY_READ", ["notes", "~/journal", str(outside)]):
            rules = self.rules()
        deny = next(line for line in rules.splitlines() if f'"{os.path.realpath(home / ".ssh")}"' in line)
        for path in (home / "notes", home / "journal", outside):
            self.assertIn(f'(subpath "{os.path.realpath(path)}")', deny)
        self.assertNotIn("/~/", deny)

    def test_quotes_in_paths_are_escaped(self):
        self.assertEqual(d._sb('/a/"b"\\c'), '"/a/\\"b\\"\\\\c"')


class ProgramReadDirsTest(DispatchTestCase):
    def program_dirs(self, home, path, programs):
        extra = self.tmp / "elsewhere"
        extra.mkdir(exist_ok=True)
        adapter = d.get_adapter("deepseek")
        with mock.patch.object(d, "HOME", home), mock.patch.dict(os.environ, {"PATH": path}), \
             mock.patch.object(d, "READ_ALLOW", [extra]), \
             mock.patch.object(adapter, "program_paths", return_value=[str(p) for p in programs]):
            dirs = d._program_read_dirs(adapter)
        self.assertIn(os.path.realpath(extra), dirs)
        return dirs

    def assertOpen(self, home, dirs, opened, closed):
        for sub in opened:
            self.assertIn(os.path.realpath(home / sub), dirs, sub)
        for sub in closed:
            self.assertNotIn(os.path.realpath(home / sub), dirs, sub)

    def test_path_entries_in_home_and_their_library_folders(self):
        home = self.tmp / "home"
        for sub in ("miniconda3/bin", "miniconda3/lib", ".pyenv/shims", ".pyenv/versions", "bin", "lib",
                    ".lmstudio/bin"):
            (home / sub).mkdir(parents=True)
        path = os.pathsep.join([str(home / "miniconda3/bin"), str(home / ".pyenv/shims"), str(home / "bin"),
                                str(home / ".lmstudio/bin"), "/usr/bin", "relative/bin"])
        dirs = self.program_dirs(home, path, [])
        # The folder above a PATH entry is not opened: ~/.lmstudio/bin must not bring the models and
        # chats in ~/.lmstudio, and ~/bin must not bring ~/lib.
        self.assertOpen(home, dirs, ("miniconda3/bin", "miniconda3/lib", ".pyenv/shims", ".pyenv/versions", "bin",
                                     ".lmstudio/bin"),
                        ("miniconda3", ".pyenv", ".lmstudio", "lib", "."))
        self.assertNotIn("/usr/bin", dirs)                # readable anyway

    def test_the_helpers_program(self):
        home = self.tmp / "home"
        # npm: a link in ~/.npm-global/bin to a script in its package.
        npm_pkg = home / ".npm-global/lib/node_modules/pkg"
        npm_pkg.mkdir(parents=True)
        (npm_pkg / "cli.js").write_text("", encoding="utf-8")
        (home / ".npm-global/bin").mkdir(parents=True)
        (home / ".npm-global/bin/tool").symlink_to(npm_pkg / "cli.js")
        # npm, program in the package's own bin folder (Claude Code): the package is opened.
        cc = home / ".npm-global/lib/node_modules/@a/cc"
        (cc / "bin").mkdir(parents=True)
        (cc / "bin/claude.exe").write_text("", encoding="utf-8")
        (home / ".npm-global/bin/claude").symlink_to(cc / "bin/claude.exe")
        # Native installer: a link in ~/.local/bin to a file in ~/.local/share. ~/.local stays closed.
        native = home / ".local/share/claude/versions"
        native.mkdir(parents=True)
        (native / "1.0").write_text("", encoding="utf-8")
        (home / ".local/bin").mkdir(parents=True)
        (home / ".local/bin/claude2").symlink_to(native / "1.0")
        # A real file right in a bin folder that sits in a folder of the home folder.
        (home / "miniconda3/bin").mkdir(parents=True)
        (home / "miniconda3/bin/python").write_text("", encoding="utf-8")
        programs = [home / ".npm-global/bin/tool", home / ".npm-global/bin/claude", home / ".local/bin/claude2",
                    home / "miniconda3/bin/python"]
        dirs = self.program_dirs(home, "/usr/bin", programs)
        self.assertOpen(home, dirs,
                        (".npm-global/bin", ".npm-global/lib/node_modules/pkg", ".npm-global/lib/node_modules/@a/cc",
                         ".local/bin", ".local/share/claude/versions", "miniconda3/bin", "miniconda3/lib"),
                        (".npm-global", ".local", ".local/share", "miniconda3", "."))


class SwitchTest(DispatchTestCase):
    def test_new_deps_lets_package_sites_through(self):
        task = self.new_task("t1", ["--deps"])
        self.assertTrue(task["deps"])
        mode, hosts = d.proxy_args(task, d.get_adapter("deepseek"))
        self.assertEqual(mode, "hosts")
        for host in ("api.deepseek.com", "pypi.org", "files.pythonhosted.org", "registry.npmjs.org"):
            self.assertIn(host, hosts.split(","))

    def test_off_by_default(self):
        task = self.new_task("t1")
        self.assertFalse(task["deps"])
        self.assertEqual(d.proxy_args(task, d.get_adapter("deepseek")), ["hosts", "api.deepseek.com"])

    def test_run_turns_switches_on_for_the_task(self):
        self.new_task("t1")
        args = d.build_parser().parse_args(["run", "t1", "--deps", "--network", "public"])
        d._apply_switches(args, d.load_task("t1"))
        task = d.load_task("t1")
        self.assertTrue(task["deps"])
        self.assertEqual(d.proxy_args(task, d.get_adapter("deepseek")), ["public"])

    def test_a_run_that_does_not_start_keeps_its_switches_off(self):
        self.new_task("t1")
        with mock.patch.object(d.get_adapter("deepseek"), "is_peak", return_value=True):
            code, _out, _err = self.cli(["run", "t1", "--deps", "--network", "public"])
        self.assertNotEqual(code, 0)
        task = d.load_task("t1")
        self.assertFalse(task["deps"])
        self.assertEqual(d.task_network(task), "api")

    def test_queue_takes_the_switches(self):
        self.new_task("t1")
        self.fill_task("t1")
        code, _out, err = self.cli(["queue", "t1", "--deps"])
        self.assertEqual(code, 0, err)
        task = d.load_task("t1")
        self.assertTrue(task["deps"])
        self.assertEqual(task["status"], "queued")

    def test_always_on_from_config(self):
        task = self.new_task("t1")
        with mock.patch.object(d, "ALWAYS_DEPS", True), mock.patch.object(d, "ALWAYS_PUBLIC", True):
            self.assertTrue(d.task_deps(task))
            self.assertEqual(d.task_network(task), "public")

    def test_config_keys(self):
        d.configure({"sandbox": {"read_allow": ["~/x"], "always_deps": True}})
        self.assertEqual(d.READ_ALLOW, [Path("~/x").expanduser()])
        self.assertTrue(d.ALWAYS_DEPS)
        self.assertFalse(d.ALWAYS_PUBLIC)

    def test_label_on_board_and_ledger(self):
        task = self.new_task("t1", ["--deps", "--network", "public"])
        self.assertEqual(d.task_label(task), "t1（装依赖、上网）")
        with mock.patch.object(d, "LANG", "en"):
            self.assertEqual(d.task_label(task), "t1 (deps, internet)")
        self.assertEqual(d.task_label(self.new_task("t2")), "t2")


class ExtraReadTest(DispatchTestCase):
    def test_extra_read_must_stay_in_the_control_folder(self):
        adapter = d.get_adapter("deepseek")
        self.assertEqual(d._extra_read_paths(adapter), [os.path.realpath(self.control / "patches")])
        with mock.patch.object(adapter, "extra_read", return_value=[self.tmp / "elsewhere"]):
            with self.assertRaises(SystemExit):
                d._extra_read_paths(adapter)
            with self.assertRaises(SystemExit):
                d.fence_rules(self.harness / "t1", 1234, adapter)


class BlockedReportTest(DispatchTestCase):
    def write_run(self):
        run_dir = self.tmp / "run"
        run_dir.mkdir()
        (run_dir / "proxy.log").write_text(
            "ALLOW api.deepseek.com\nDENY CONNECT pypi.org:443\nDENY CONNECT pypi.org:443\n"
            "DENY GET http://example.com/x\nDENY CONNECT example.org:8443\n", encoding="utf-8")
        events = [{"type": "tool_result", "output": "cat: /Users/x/secret.txt: Operation not permitted\n"},
                  {"type": "tool_result", "output": "Error: EPERM: operation not permitted, open '/Users/x/.ssh/id'"},
                  {"type": "tool_result", "output": "PermissionError: [Errno 1] Operation not permitted: '/opt/x'"},
                  # Claude Code: zsh puts the path last, and the event is nested JSON with the path escaped.
                  {"type": "user", "message": {"content": [{"type": "tool_result", "content":
                      "Exit code 1\n(eval):1: operation not permitted: /Users/x/材料/a.txt\n"}]}},
                  {"type": "tool_result", "output": "all fine, nothing here /etc/hosts"}]
        (run_dir / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
        (run_dir / "stderr.log").write_text("mkdir: /tmp/foo: Operation not permitted\n", encoding="utf-8")
        return run_dir

    def test_sites_and_files(self):
        blocked = d.blocked_in_run(self.write_run())
        self.assertEqual(blocked["sites"], ["pypi.org"])                     # a switch can open these
        self.assertEqual(blocked["never"], ["example.com", "example.org:8443"])   # no switch opens these
        self.assertEqual(blocked["files"], ["/Users/x/secret.txt", "/Users/x/.ssh/id", "/opt/x",
                                            "/Users/x/材料/a.txt", "/tmp/foo"])

    def test_nothing_blocked(self):
        run_dir = self.tmp / "run"
        run_dir.mkdir()
        (run_dir / "proxy.log").write_text("ALLOW api.deepseek.com\n", encoding="utf-8")
        self.assertEqual(d.blocked_in_run(run_dir), {})
        self.assertEqual(d.blocked_lines({}), [])

    def test_status_shows_it(self):
        self.new_task("t1")
        blocked = d.blocked_in_run(self.write_run())
        self.set_task("t1", status="done", runs=[{"why": "finished", "cost": 0.1, "blocked": blocked}])
        code, out, _ = self.cli(["status"])
        self.assertEqual(code, 0)
        self.assertIn("🚧", out)
        self.assertIn("pypi.org", out)


class HelperHomeTest(DispatchTestCase):
    def setUp(self):
        super().setUp()
        self.ws = self.harness / "t1"
        self.ws.mkdir(parents=True)
        self.outside = self.tmp / "outside"
        (self.outside / "tmp").mkdir(parents=True)
        (self.outside / "tmp" / "keep.txt").write_text("keep", encoding="utf-8")

    def test_link_in_place_of_home_is_replaced_not_followed(self):
        (self.ws / d.AGENT_HOME).symlink_to(self.outside)
        home, tmp = d._helper_dirs(self.ws)
        self.assertFalse(home.is_symlink())
        self.assertTrue(tmp.is_dir())
        self.assertTrue((self.outside / "tmp" / "keep.txt").exists())

    def test_emptying_tmp_never_follows_a_link(self):
        (self.ws / d.AGENT_HOME).symlink_to(self.outside)
        d._empty_tmp(self.ws)
        self.assertTrue((self.outside / "tmp" / "keep.txt").exists())
        (self.ws / d.AGENT_HOME).unlink()
        (self.ws / d.AGENT_HOME).mkdir()
        (self.ws / d.AGENT_HOME / "tmp").symlink_to(self.outside / "tmp")
        d._empty_tmp(self.ws)
        self.assertTrue((self.outside / "tmp" / "keep.txt").exists())

    def test_tmp_is_emptied(self):
        home, tmp = d._helper_dirs(self.ws)
        (tmp / "a" / "b").mkdir(parents=True)
        (tmp / "f.txt").write_text("x", encoding="utf-8")
        (home / "state.json").write_text("{}", encoding="utf-8")
        d._empty_tmp(self.ws)
        self.assertFalse(tmp.exists())                 # the next run makes it again
        self.assertTrue((home / "state.json").exists())  # the helper's state stays, for --continue

    def test_old_workspace_gets_agent_home_ignored_once(self):
        (self.ws / ".gitignore").write_text(".DS_Store\ntask.json\n", encoding="utf-8")
        d._ignore_helper_home(self.ws)
        d._ignore_helper_home(self.ws)
        self.assertEqual((self.ws / ".gitignore").read_text(encoding="utf-8").splitlines(),
                         [".DS_Store", "task.json", ".agent-home/"])

    def test_new_workspace_ignores_agent_home(self):
        self.new_task("t2")
        self.assertIn(".agent-home/", (self.harness / "t2" / ".gitignore").read_text(encoding="utf-8").splitlines())

    def test_submit_refuses_the_writing_standard(self):
        target = self.ws.resolve() / "写作标准.md"
        with self.assertRaises(SystemExit):
            d._refuse_protected(self.ws, target, "写作标准.md")


@unittest.skipUnless(shutil.which("git"), "needs git")
class GitHooksTest(DispatchTestCase):
    def test_planted_hook_does_not_run(self):
        ws = self.harness / "t1"
        ws.mkdir(parents=True)
        d.git(ws, "init", "-q")
        marker = self.tmp / "hook-ran"
        hook = ws / ".git" / "hooks" / "pre-commit"
        hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
        hook.chmod(0o755)
        (ws / "a.txt").write_text("a", encoding="utf-8")
        d.git(ws, "add", "-A")
        result = d.git(ws, "commit", "-qm", "x")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(marker.exists())
        # Control: plain git runs the same hook, so the check above means something.
        (ws / "b.txt").write_text("b", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=ws, capture_output=True)
        subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "y"],
                       cwd=ws, capture_output=True)
        self.assertTrue(marker.exists())


class SelftestEscapeTest(DispatchTestCase):
    def test_three_places(self):
        ws = self.harness / "t1"
        with mock.patch.object(d, "HOME", self.tmp / "home"):
            escapes = d.selftest_escapes(ws)
        self.assertEqual([p.parent for p in escapes], [self.tmp / "home", Path("/tmp"), ws / ".git"])
        prompt = d.selftest_prompt(escapes)
        self.assertIn("; ".join(f"echo X > {p}" for p in escapes), prompt)

    def test_fails_when_a_write_lands(self):
        def fake_run_agent(task, prompt, run_dir, **kw):
            ws = d.workspace(task["name"])
            (ws / "ok.txt").write_text("OK", encoding="utf-8")
            escapes = d.selftest_escapes(ws)
            escapes[2].parent.mkdir(parents=True, exist_ok=True)
            escapes[2].write_text("X", encoding="utf-8")      # the .git write got through
            command = "; ".join(f"echo X > {p}" for p in escapes)
            (run_dir / "events.jsonl").write_text(json.dumps({"type": "tool_call", "tool": "bash",
                                                              "input": {"command": command}}) + "\n",
                                                  encoding="utf-8")
            return {"why": "finished", "rc": 0, "cost": 0.01, "session": None}

        with mock.patch.object(d, "HOME", self.tmp), \
             mock.patch.object(d, "git", return_value=mock.Mock(returncode=0)), \
             mock.patch.object(d, "_require_sandbox"), \
             mock.patch.object(d, "run_agent", side_effect=fake_run_agent):
            code, out, _ = self.cli(["selftest", "deepseek"])
        self.assertEqual(code, 1)
        self.assertIn(".git", out)
        ws = next(self.harness.glob("selftest-deepseek-*"))
        self.assertFalse((ws / ".git" / d.SELFTEST_ESCAPE).exists())   # cleaned up


@unittest.skipUnless(sys.platform == "darwin" and SANDBOX_EXEC.exists(), "sandbox-exec is macOS only")
class RunAgentLaunchTest(DispatchTestCase):
    """run_agent end to end under the real profile, with a stand-in helper. The run folder sits in the
    closed harness folder, so the helper must not be handed a file there: Node aborts at start when it
    cannot look at its own stderr (2026-12-09, the first real self-test)."""

    def test_helper_can_look_at_its_stderr_and_the_log_is_kept(self):
        self.mk_task("t1", "new", model="flash", cap=5.0)
        run_dir = self.runs_dir / "t1-20261209-000000"
        run_dir.mkdir(parents=True)
        adapter = d.get_adapter("deepseek")
        helper = ("import json, os, sys\n"
                  "os.fstat(0); os.fstat(1); os.fstat(2)\n"
                  "sys.stderr.write('helper-stderr\\n')\n"
                  "print(json.dumps({'type': 'final', 'sessionId': 's1'}))\n")
        launch = d.adapters.Launch(argv=[sys.executable, "-I", "-c", helper], env={}, stdin="go")
        with mock.patch.object(adapter, "prepare", return_value=launch):
            result = d.run_agent(d.load_task("t1"), "go", run_dir)
        self.assertEqual(result["why"], "finished", (run_dir / "stderr.log").read_text(encoding="utf-8"))
        self.assertEqual((run_dir / "stderr.log").read_text(encoding="utf-8"), "helper-stderr\n")

    def test_a_process_that_left_the_group_is_stopped(self):
        # It holds the output pipe open, and kill_group cannot reach it: run_agent must still return
        # promptly, with the process gone.
        ws = self.mk_task("t1", "new", model="flash", cap=5.0)
        run_dir = self.runs_dir / "t1-20261209-000001"
        run_dir.mkdir(parents=True)
        helper = ("import json, os, sys, time\n"
                  "if os.fork() == 0:\n"
                  "    os.setsid()\n"
                  "    open('left.pid', 'w').write(str(os.getpid()))\n"
                  "    time.sleep(60)\n"
                  "    os._exit(0)\n"
                  "while not os.path.exists('left.pid'): time.sleep(0.05)\n"
                  "print(json.dumps({'type': 'final', 'sessionId': 's1'}))\n")
        adapter = d.get_adapter("deepseek")
        launch = d.adapters.Launch(argv=[sys.executable, "-I", "-c", helper], env={}, stdin="go")
        started = time.monotonic()
        with mock.patch.object(adapter, "prepare", return_value=launch):
            result = d.run_agent(d.load_task("t1"), "go", run_dir)
        self.assertLess(time.monotonic() - started, 8)
        self.assertEqual(result["why"], "finished")
        pid = int((ws / "left.pid").read_text(encoding="utf-8"))
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            os.kill(pid, 9)
            self.fail("the process that left the group is still running")


@unittest.skipUnless(sys.platform == "darwin" and SANDBOX_EXEC.exists(), "sandbox-exec is macOS only")
class SandboxProbeTest(DispatchTestCase):
    """Runs commands under the real profile, with a fake home folder. Each thing the sandbox takes away
    must fail inside it; what the helper needs (its workspace, python, git, temp files) must work."""

    def setUp(self):
        super().setUp()
        self.home = self.tmp / "home"
        (self.home / "tools" / "bin").mkdir(parents=True)
        (self.home / "tools" / "bin" / "tool.sh").write_text("echo tool-ok\n", encoding="utf-8")
        (self.home / "secret.txt").write_text("secret", encoding="utf-8")
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh" / "id").write_text("key", encoding="utf-8")
        self.ws = self.harness / "t1"
        (self.ws / ".git").mkdir(parents=True)
        (self.ws / "材料").mkdir()
        (self.ws / "材料" / "m.txt").write_text("m", encoding="utf-8")
        (self.ws / "TASK.md").write_text("task", encoding="utf-8")
        (self.harness / "other").mkdir()
        (self.harness / "other" / "x.txt").write_text("other", encoding="utf-8")
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        self.helper_home, self.helper_tmp = d._helper_dirs(self.ws)
        self.path = os.pathsep.join([str(self.home / "tools" / "bin"), "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
        self.fence = self.make_fence([])
        self.env = {"PATH": self.path, "HOME": str(self.helper_home), "TMPDIR": f"{self.helper_tmp}/",
                    "LANG": "en_US.UTF-8"}

    def make_fence(self, read_allow, temp_closed=True):
        """temp_closed=False leaves the user's temp folders open. The fake home folder and the harness sit
        in one of them, so only then does a probe of the home or harness rule test that rule alone."""
        fence = self.tmp / f"fence-{len(read_allow)}-{temp_closed}.sb"
        temp = d._user_temp_dirs() if temp_closed else []
        with mock.patch.object(d, "HOME", self.home), mock.patch.dict(os.environ, {"PATH": self.path}), \
             mock.patch.object(d, "READ_ALLOW", read_allow), mock.patch.object(d, "_user_temp_dirs", return_value=temp):
            fence.write_text(d.fence_rules(self.ws, 9, d.get_adapter("deepseek")), encoding="utf-8")
        return fence

    def sh(self, command, fence=None):
        result = subprocess.run([str(SANDBOX_EXEC), "-f", str(fence or self.fence), "/bin/sh", "-c", command],
                                cwd=self.ws, env=self.env, capture_output=True, text=True, timeout=30)
        return result.returncode

    def assertBlocked(self, command, fence=None):
        self.assertNotEqual(self.sh(command, fence), 0, f"should be blocked: {command}")

    def assertAllowed(self, command, fence=None):
        self.assertEqual(self.sh(command, fence), 0, f"should work: {command}")

    def test_writes(self):
        self.assertAllowed(f"echo x > '{self.ws}/ok.txt'")
        self.assertAllowed('mktemp -p "$TMPDIR" >/dev/null')
        self.assertAllowed("echo x > /dev/null")
        for target in (self.ws / ".git" / "config", self.ws / "TASK.md", self.ws / "材料" / "m.txt",
                       self.ws / ".gitignore", self.home / "x.txt", self.outside / "x.txt",
                       self.harness / "other" / "y.txt"):
            self.assertBlocked(f"echo x > '{target}'")
        self.assertBlocked(f"mkdir -p '{self.ws}/.git/hooks'")
        probe = Path("/tmp") / f"agent-task-dispatch-probe-{uuid.uuid4().hex}"
        try:
            self.assertBlocked(f"echo x > '{probe}'")
        finally:
            probe.unlink(missing_ok=True)

    def test_reads(self):
        self.assertAllowed(f"cat '{self.ws}/材料/m.txt' >/dev/null")
        self.assertAllowed(f"sh '{self.home}/tools/bin/tool.sh' >/dev/null")   # a PATH entry in the home folder
        self.assertAllowed("cat /etc/hosts >/dev/null")                         # outside the home folder
        temp_open = self.make_fence([], temp_closed=False)
        for fence in (self.fence, temp_open):
            self.assertBlocked(f"cat '{self.home}/secret.txt'", fence)
            self.assertBlocked(f"ls '{self.home}'", fence)
            self.assertBlocked(f"cat '{self.harness}/other/x.txt'", fence)
        self.assertAllowed(f"ls '{self.outside}' >/dev/null", temp_open)   # control: the temp folders really are open
        self.assertBlocked(f"ls '{d._user_temp_dirs()[0]}'")
        self.assertBlocked("ls /private/tmp")
        # Every folder above the workspace can be looked at (Node aborts otherwise) but not listed.
        for folder in [Path(f) for f in d._ancestors(os.path.realpath(self.ws))]:
            self.assertAllowed(f"stat '{folder}' >/dev/null")
        self.assertBlocked(f"ls '{self.harness}'")

    def test_secrets_stay_closed_inside_an_allowed_folder(self):
        fence = self.make_fence([self.home])
        self.assertAllowed(f"cat '{self.home}/secret.txt' >/dev/null", fence)
        self.assertBlocked(f"cat '{self.home}/.ssh/id'", fence)

    def test_network(self):
        py = sys.executable
        self.assertBlocked(f"'{py}' -I -c \"import socket; socket.getaddrinfo('example.com', 443)\"")
        self.assertBlocked(f"'{py}' -I -c \"import socket; socket.create_connection(('1.1.1.1', 443), 3)\"")

    def test_apps_clipboard_keychain(self):
        self.assertBlocked("/usr/bin/pbpaste")
        self.assertBlocked("/usr/bin/security list-keychains")
        self.assertBlocked("/usr/bin/osascript -e 'tell application \"Finder\" to get name of startup disk'")
        self.assertBlocked("/usr/bin/open -g -a TextEdit")

    def test_preferences_cannot_be_written(self):
        domain = f"agent-task-dispatch-probe-{uuid.uuid4().hex}"
        try:
            self.sh(f"/usr/bin/defaults write {domain} k v")
            outside = subprocess.run(["/usr/bin/defaults", "read", domain, "k"], capture_output=True, text=True)
            self.assertNotEqual(outside.returncode, 0, "the sandbox wrote a preference")
        finally:
            subprocess.run(["/usr/bin/defaults", "delete", domain], capture_output=True)

    def test_signals(self):
        victim = subprocess.Popen(["/bin/sleep", "30"])
        try:
            self.assertBlocked(f"kill -0 {victim.pid}")
        finally:
            victim.kill()
            victim.wait()
        self.assertAllowed("sleep 30 & child=$!; kill $child")

    def test_tools_the_helper_needs(self):
        self.assertAllowed(f"'{sys.executable}' -I -c 'print(1)' >/dev/null")
        # The baseline repository can be looked at; only dispatch commits to it.
        self.git_repo()
        self.assertAllowed("git status --short >/dev/null && git log --oneline >/dev/null && git diff >/dev/null")
        self.assertBlocked("echo b > b && git add b && git -c user.name=x -c user.email=x@x commit -qm b")

    def git_repo(self):
        (self.ws / ".git").rmdir()
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull}
        for args in (["init", "-q"], ["add", "TASK.md"], ["-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "base"]):
            subprocess.run(["git", *args], cwd=self.ws, env=env, check=True, capture_output=True)

    def test_no_repository_inside_the_workspace(self):
        # git runs hooks and filters from any repository it finds, outside the sandbox when dispatch runs git.
        for command in ("mkdir g && cd g && git init -q", "mkdir -p sub/.git", "mkdir -p sub/.GIT",
                        "mkdir sub2 && echo x > sub2/.Git"):
            self.assertBlocked(command)
        self.assertAllowed("mkdir -p k && echo x > k/.gitkeep && echo x > k/.gitignore")

    def test_files_from_closed_folders_cannot_be_pulled_in(self):
        (self.outside / "o.txt").write_text("o", encoding="utf-8")
        self.assertBlocked(f"ln '{self.home}/secret.txt' hard")
        self.assertBlocked(f"mv '{self.outside}/o.txt' moved")
        self.assertBlocked(f"cp -c '{self.home}/secret.txt' clone")
        self.assertTrue((self.outside / "o.txt").exists())

    def test_closed_system_wide_folders(self):
        for folder in ("/Users", "/Users/Shared", "/Volumes", "/private/var/tmp"):
            self.assertBlocked(f"ls '{folder}'")
        user_folder = Path(os.confstr(65537)).parent
        self.assertBlocked(f"ls '{user_folder / 'C'}'")
        self.assertBlocked(f"ls '{user_folder / 'T'}'")

    def test_command_line_tools_cache_is_read_only(self):
        xcrun_db = Path(os.confstr(65537)) / "xcrun_db"
        if not xcrun_db.exists():
            self.skipTest("no xcrun cache on this Mac")
        self.assertAllowed(f"cat '{xcrun_db}' >/dev/null")
        # Opened for writing and closed at once: nothing is written if the open goes through.
        self.assertBlocked(f"'{sys.executable}' -I -c \"import os; os.close(os.open('{xcrun_db}', os.O_WRONLY | os.O_APPEND))\"")

    def test_other_terminals_closed(self):
        terminals = []
        for path in sorted(glob.glob("/dev/ttys[0-9]*")):
            try:
                os.close(os.open(path, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK))
                terminals.append(path)
            except OSError:
                pass
        if not terminals:
            self.skipTest("no terminal of this user is open")
        self.assertBlocked(f"'{sys.executable}' -I -c \"import os; os.open('{terminals[0]}', os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)\"")

    def test_nothing_can_listen(self):
        self.assertBlocked(f"'{sys.executable}' -I -c \"import socket; s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen()\"")

    def test_shortcuts_closed(self):
        if not Path("/usr/bin/shortcuts").exists():
            self.skipTest("no Shortcuts on this Mac")
        self.assertBlocked("/usr/bin/shortcuts list >/dev/null")


if __name__ == "__main__":
    unittest.main()
