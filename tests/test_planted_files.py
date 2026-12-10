"""What a helper leaves in its workspace must not reach past the sandbox once dispatch or the main agent,
which run outside it, read or act on the workspace: links, repositories inside the workspace, names that
differ from a protected one only in case."""
import os
import shutil
import unittest
from pathlib import Path
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase


class TaskRecordLinkTest(DispatchTestCase):
    def link_record(self, target):
        ws = self.mk_task("t1", "new")
        (ws / "task.json").unlink()
        (ws / "task.json").symlink_to(target)
        return ws

    def test_a_linked_record_is_not_read(self):
        forged = self.tmp / "forged.json"
        forged.write_text('{"name": "t1", "status": "done", "runs": []}', encoding="utf-8")
        self.link_record(forged)
        with self.assertRaises(SystemExit):
            d.load_task("t1")
        self.assertEqual(d.all_tasks(), [])

    def test_saving_replaces_the_link_and_leaves_its_target_alone(self):
        task = d.load_task(self.mk_task("t1", "new").name)
        target = self.tmp / "target.txt"
        target.write_text("keep", encoding="utf-8")
        ws = self.harness / "t1"
        (ws / "task.json").unlink()
        (ws / "task.json").symlink_to(target)
        task["status"] = "done"
        d.save_task(task)
        self.assertEqual(target.read_text(encoding="utf-8"), "keep")
        self.assertFalse((ws / "task.json").is_symlink())
        self.assertEqual(d.load_task("t1")["status"], "done")
        self.assertEqual([p.name for p in ws.iterdir() if p.name.startswith(".task.json")], [])


class ScanPlantedTest(DispatchTestCase):
    def test_repositories_inside_the_workspace_and_a_linked_record_are_reported(self):
        ws = self.tmp / "ws"
        (ws / ".git").mkdir(parents=True)                     # the workspace's own repository: fine
        (ws / "sub" / ".git").mkdir(parents=True)
        (ws / "sub" / ".git" / "config").write_text("[core]\n", encoding="utf-8")
        (ws / "deep" / "x").mkdir(parents=True)
        (ws / "deep" / "x" / ".GIT").write_text("gitdir: /elsewhere\n", encoding="utf-8")
        (ws / "keep").mkdir()
        (ws / "keep" / ".gitkeep").write_text("", encoding="utf-8")
        (ws / "record.json").write_text("{}", encoding="utf-8")
        (ws / "task.json").symlink_to(ws / "record.json")
        hits = d.scan(ws, secret_values=[], words=[])
        repo = d.tr("git repository inside the workspace")
        self.assertEqual(sorted(hits), sorted([("sub/.git", repo), ("deep/x/.GIT", repo),
                                               ("task.json", d.tr("the task record is a link"))]))

    def test_skipped_folders_are_still_checked_for_links(self):
        # The helper's home is not read, but a link out of the workspace in it is still found.
        ws = self.tmp / "ws"
        (ws / d.AGENT_HOME / "x" / ".git").mkdir(parents=True)
        (ws / d.AGENT_HOME / "notes.txt").write_text("sk-" + "a" * 40, encoding="utf-8")
        (ws / d.AGENT_HOME / "x" / ".git" / "leak").symlink_to(self.tmp / "outside.txt")
        hits = d.scan(ws, secret_values=[], words=[], skip=(d.AGENT_HOME,))
        self.assertEqual(hits, [(f"{d.AGENT_HOME}/x/.git/leak", d.tr("link out of the workspace"))])

    def test_a_folder_that_cannot_be_read_is_reported(self):
        ws = self.tmp / "ws"
        (ws / "locked").mkdir(parents=True)
        os.chmod(ws / "locked", 0)
        self.addCleanup(os.chmod, ws / "locked", 0o755)
        self.assertEqual(d.scan(ws, secret_values=[], words=[]), [("locked", d.tr("folder that cannot be read"))])

    def test_compressed_files_are_found_by_content(self):
        import bz2, gzip, io, lzma, tarfile, zipfile
        ws = self.tmp / "ws"
        ws.mkdir()
        key = "sk-" + "a" * 40
        with zipfile.ZipFile(ws / "report.docx", "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("word/document.xml", "pad " * 50 + key)
        (ws / "data.bin").write_bytes(gzip.compress(key.encode()))
        (ws / "b.dat").write_bytes(bz2.compress(key.encode()))
        (ws / "x.dat").write_bytes(lzma.compress(key.encode()))
        with tarfile.open(ws / "plain.dat", "w") as t:
            info = tarfile.TarInfo("k.txt")
            info.size = len(key)
            t.addfile(info, io.BytesIO(key.encode()))
        (ws / "notes.txt").write_text("PK and BZh in plain text", encoding="utf-8")
        archive = d.tr("archive (contents cannot be scanned)")
        self.assertEqual(sorted(d.scan(ws, secret_values=[], words=[])),
                         [("b.dat", archive), ("data.bin", archive), ("plain.dat", archive),
                          ("report.docx", archive), ("x.dat", archive)])

    def test_sensitive_paths_in_another_case(self):
        ws = self.tmp / "ws"
        (ws / "CREDENTIALS").mkdir(parents=True)
        (ws / "CREDENTIALS" / "a.txt").write_text("x", encoding="utf-8")
        (ws / ".ENV").write_text("x", encoding="utf-8")
        path = d.tr("sensitive path")
        self.assertEqual(sorted(d.scan(ws, secret_values=[], words=[])), [(".ENV", path), ("CREDENTIALS/a.txt", path)])


class SubmitLookAlikeTest(DispatchTestCase):
    def setUp(self):
        super().setUp()
        self.ws = self.mk_task("t1", "new")
        (self.ws / "材料").mkdir()
        (self.ws / "材料" / "a.md").write_text("材料 A\n", encoding="utf-8")
        code, _out, err = self.cli(["run", "t1", "--manual"])
        self.assertEqual(code, 0, err)

    def submit(self, marker):
        result = self.tmp / "result.txt"
        result.write_text(f"===== {marker} =====\nx\n", encoding="utf-8")
        return self.cli(["submit", "t1", str(result)])[0]

    def test_case_variants_and_repositories_at_any_depth_are_refused(self):
        for marker in ("Task.MD", "task.JSON", "AGENTS.MD", ".GIT/hooks/post-commit", ".gitIgnore",
                       "sub/.git/config", "sub/.Git/HEAD", "MATERIALS/x.md"):
            self.assertEqual(self.submit(marker), 2, marker)
        self.assertFalse((self.ws / "sub").exists())
        self.assertEqual(d.load_task("t1")["status"], "manual")

    def test_names_that_only_start_like_git_are_fine(self):
        self.assertEqual(self.submit("keep/.gitkeep"), 0)
        self.assertTrue((self.ws / "keep" / ".gitkeep").exists())

    def test_names_compare_as_the_disk_does(self):
        self.assertEqual(d._fold("Café.md"), d._fold("CAFÉ.md"))


class ManualPasteTest(DispatchTestCase):
    def test_links_and_the_helper_home_stay_out_of_the_paste_file(self):
        ws = self.mk_task("t1", "new")
        (ws / "材料").mkdir()
        (ws / "材料" / "a.md").write_text("材料 A\n", encoding="utf-8")
        (ws / "alias.md").symlink_to(ws / "材料" / "a.md")
        (ws / "same").symlink_to(ws / "材料")
        (ws / d.AGENT_HOME).mkdir()
        (ws / d.AGENT_HOME / "state.md").write_text("HELPER-STATE\n", encoding="utf-8")
        code, _out, err = self.cli(["run", "t1", "--manual"])
        self.assertEqual(code, 0, err)
        paste = (self.runs_dir.glob("t1-*/paste.md").__next__()).read_text(encoding="utf-8")
        self.assertIn("===== 材料/a.md =====", paste)
        for absent in ("alias.md", "same/a.md", "HELPER-STATE"):
            self.assertNotIn(absent, paste)


@unittest.skipUnless(shutil.which("git"), "needs git")
class VerifyPlantedTest(DispatchTestCase):
    def setUp(self):
        super().setUp()
        self.ws = self.mk_task("t")
        (self.ws / "notes.txt").write_text("the first sentence.\n", encoding="utf-8")
        self.assertEqual(d.git(self.ws, "init", "-q").returncode, 0)
        self.commit("dispatch baseline 1")

    def commit(self, message):
        d.git(self.ws, "add", "-A")
        self.assertEqual(d.git(self.ws, "commit", "-qm", message, "--allow-empty").returncode, 0)

    def test_without_materials_the_text_from_before_the_first_run_counts(self):
        # The helper wrote a sentence in round 1; round 2's baseline holds it. It still cannot vouch for itself.
        (self.ws / "notes.txt").write_text("the first sentence.\na sentence the helper wrote.\n", encoding="utf-8")
        self.commit("dispatch baseline 2")
        (self.ws / "报告.md").write_text("Source (notes.txt): a sentence the helper wrote.\n", encoding="utf-8")
        code, out, _err = self.cli(["verify", "t", "报告.md"])
        self.assertEqual(code, 1, out)
        (self.ws / "报告.md").write_text("Source (notes.txt): the first sentence.\n", encoding="utf-8")
        self.assertEqual(self.cli(["verify", "t", "报告.md"])[0], 0)

    def test_a_linked_report_is_not_read(self):
        outside = self.tmp / "outside.md"
        outside.write_text("Source (notes.txt): the first sentence.\n", encoding="utf-8")
        (self.ws / "报告.md").symlink_to(outside)
        code, _out, err = self.cli(["verify", "t", "报告.md"])
        self.assertEqual(code, 2, err)

    def test_the_writing_standard_is_not_taken_for_the_report(self):
        (self.ws / "写作标准.md").write_text("### 写作与文档质量\n", encoding="utf-8")
        (self.ws / "结论.md").write_text("Source (notes.txt): the first sentence.\n", encoding="utf-8")
        code, out, err = self.cli(["verify", "t"])
        self.assertEqual(code, 0, out + err)
        self.assertIn("结论.md", out)


class ClosedLinkCleanupTest(DispatchTestCase):
    def test_only_links_into_closed_folders_go(self):
        ws = self.harness / "t1"
        (ws / "sub").mkdir(parents=True)
        (ws / ".git").mkdir()
        (ws / "own.md").write_text("own", encoding="utf-8")
        secret = self.tmp / "secret.txt"                      # the temp folder: closed to the helper
        secret.write_text("secret", encoding="utf-8")
        (ws / "deliverable.md").symlink_to(secret)
        (ws / "sub" / "folder").symlink_to(self.tmp)
        (ws / "inside.md").symlink_to(ws / "own.md")
        (ws / "hosts").symlink_to("/etc/hosts")                # readable inside the sandbox too
        (ws / ".git" / "x").symlink_to(secret)                 # dispatch's own repository is not walked
        (ws / "tty").symlink_to("/dev/zero")                   # reading it would never end
        private = Path("/opt") / "agent-task-dispatch-test-private"   # need not exist: the path is enough
        (ws / "notes.md").symlink_to(private / "notes.md")
        with mock.patch.object(d, "EXTRA_DENY_READ", [str(private)]):
            removed, kept = d._remove_closed_links(ws, d.get_adapter("deepseek"))
        self.assertEqual(removed, ["deliverable.md", "notes.md", os.path.join("sub", "folder"), "tty"])
        self.assertEqual(kept, [["hosts", os.path.realpath("/etc/hosts")]])   # out of the workspace, readable
        self.assertTrue(secret.exists())
        for name in ("inside.md", "hosts", ".git/x"):
            self.assertTrue((ws / name).is_symlink(), name)

    def test_a_link_to_a_program_folder_in_home_is_kept(self):
        # A virtual environment made with a Python installed in the home folder (pyenv) links to it.
        home = self.tmp / "home"
        python = home / ".pyenv" / "versions" / "3.12" / "bin" / "python3"
        python.parent.mkdir(parents=True)
        python.write_text("", encoding="utf-8")
        (home / ".pyenv" / "shims").mkdir()
        (home / ".ssh").mkdir()
        ws = self.harness / "t1"
        (ws / ".venv" / "bin").mkdir(parents=True)
        (ws / ".venv" / "bin" / "python3").symlink_to(python)
        (ws / "key").symlink_to(home / ".ssh" / "id")
        with mock.patch.object(d, "HOME", home), \
                mock.patch.dict(os.environ, {"PATH": f"{home}/.pyenv/shims:/usr/bin:/bin"}):
            removed, kept = d._remove_closed_links(ws, d.get_adapter("deepseek"))
        self.assertEqual(removed, ["key"])
        self.assertEqual(kept, [[os.path.join(".venv", "bin", "python3"), os.path.realpath(python)]])

    def test_a_closed_place_in_another_spelling_is_still_closed(self):
        # The Mac's disk ignores case: these lead to the home folder, /Users and a folder the config closes.
        home = self.tmp / "home"
        ws = self.harness / "t1"
        ws.mkdir(parents=True)
        (ws / "key").symlink_to(self.tmp / "HOME" / ".ssh" / "id")
        (ws / "notes.md").symlink_to("/USERS/someone/notes.md")
        (ws / "private.md").symlink_to("/opt/AGENT-task-dispatch-test-private/notes.md")
        with mock.patch.object(d, "HOME", home), mock.patch.object(d, "_user_temp_dirs", lambda: []), \
                mock.patch.object(d, "EXTRA_DENY_READ", ["/opt/agent-task-dispatch-test-private"]):
            removed, kept = d._remove_closed_links(ws, d.get_adapter("deepseek"))
        self.assertEqual(removed, ["key", "notes.md", "private.md"])
        self.assertEqual(kept, [])

    def test_folders_the_helper_locked_do_not_stop_the_cleanup(self):
        # Read-only, unreadable, or locked with chflags: the cleanup takes each folder back and goes on.
        ws = self.harness / "t1"
        secret = self.tmp / "secret.txt"
        for folder in (d.AGENT_HOME, "readonly", "unreadable", "flagged"):
            (ws / folder).mkdir(parents=True)
            (ws / folder / "leak").symlink_to(secret)
        os.chmod(ws / d.AGENT_HOME, 0o555)
        os.chmod(ws / "readonly", 0o555)
        os.chmod(ws / "unreadable", 0)
        locked = hasattr(os, "chflags") and hasattr(os, "lchflags")
        if locked:
            import stat
            os.lchflags(ws / "flagged" / "leak", stat.UF_IMMUTABLE)
            os.chflags(ws / "flagged", stat.UF_IMMUTABLE)
        (ws / "top").symlink_to(secret)
        os.chmod(ws, 0o555)                                     # the workspace itself, too
        removed, kept = d._remove_closed_links(ws, d.get_adapter("deepseek"))
        self.assertEqual(removed, sorted([os.path.join(f, "leak") for f in
                                          (d.AGENT_HOME, "readonly", "unreadable", "flagged")] + ["top"]))
        self.assertEqual(kept, [])


class OwnLinksScanTest(DispatchTestCase):
    """The pre-run scan refuses links out of the workspace, except those the helper made in the latest run."""

    def test_only_the_helpers_own_links_pass(self):
        self.new_task("t1")
        self.fill_task("t1")
        ws = self.harness / "t1"
        (ws / "py").symlink_to("/etc/hosts")
        self.assertFalse(d.run_check("t1"))                              # the main agent did not vet it
        own = [["py", os.path.realpath("/etc/hosts")]]
        self.set_task("t1", runs=[{"why": "finished", "cost": 0.1, "own_links": own}])
        self.assertTrue(d.run_check("t1"))                               # the helper made it last run
        (ws / "py").unlink()
        (ws / "py").symlink_to("/etc/passwd")                            # same name, another target
        self.assertFalse(d.run_check("t1"))
        (ws / "py").unlink()
        (ws / "py").symlink_to("/etc/hosts")
        (ws / "other").symlink_to("/etc/hosts")                          # added after the run
        self.assertFalse(d.run_check("t1"))
        self.set_task("t1", runs=[{"why": "finished", "cost": 0.1, "own_links": own}, {"why": "finished"}])
        (ws / "other").unlink()
        self.assertFalse(d.run_check("t1"))                              # only the latest run counts

    def test_a_linked_folder_of_the_helpers_own_passes(self):
        self.new_task("t1")
        self.fill_task("t1")
        (self.harness / "t1" / "lib").symlink_to("/usr/lib")
        self.assertFalse(d.run_check("t1"))
        self.set_task("t1", runs=[{"why": "finished", "own_links": [["lib", os.path.realpath("/usr/lib")]]}])
        self.assertTrue(d.run_check("t1"))


class BlockedWordingTest(DispatchTestCase):
    def test_status_shows_every_blocked_line(self):
        self.new_task("t1")
        blocked = {"sites": ["pypi.org"], "files": ["/x/a"], "links": ["deliverable.md"]}
        self.set_task("t1", status="done", runs=[{"why": "finished", "cost": 0.1, "blocked": blocked}])
        _code, out, _err = self.cli(["status"])
        for line in d.blocked_lines(blocked):
            self.assertIn(line, out)

    def test_no_switch_advice_when_no_switch_would_help(self):
        lines = d.blocked_lines({"never": ["example.com"]})
        self.assertEqual(len(lines), 1)
        self.assertIn("example.com", lines[0])
        lines = d.blocked_lines({"sites": ["10.0.0.1"]}, "public")      # public is on already
        self.assertEqual(len(lines), 1)

    def test_file_list_is_marked_as_the_helpers_word_and_links_are_listed(self):
        lines = d.blocked_lines({"files": ["/x/a"], "links": ["deliverable.md"]})
        self.assertEqual(len(lines), 2)                         # no switch advice without a refused site
        self.assertIn("/x/a", lines[0])
        self.assertIn("deliverable.md", lines[1])
        d.configure({**d.CFG, "language": "en"})
        lines = d.blocked_lines({"files": ["/x/a"], "links": ["deliverable.md"], "sites": ["pypi.org"]})
        self.assertIn("pypi.org", lines[0])
        self.assertIn("the helper writes that output", lines[1])
        self.assertIn("removed after the run", lines[2])
        self.assertIn("--deps", lines[3])


if __name__ == "__main__":
    unittest.main()
