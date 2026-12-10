"""schedule writes, loads and removes a launchd job that calls run-due; launchctl is mocked."""
import plistlib
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase


class ScheduleTest(DispatchTestCase):
    def setUp(self):
        super().setUp()
        self.agents = self.tmp / "LaunchAgents"
        for name, value in (("LAUNCH_AGENTS", self.agents), ("CONFIG_FOUND", True)):
            p = mock.patch.object(d, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(d.sys, "platform", "darwin")
        p.start()
        self.addCleanup(p.stop)
        self.plist = self.agents / f"{d.LAUNCH_LABEL}.plist"

    def launchctl(self, code=0, err=""):
        return mock.patch.object(d, "_launchctl", return_value=mock.Mock(returncode=code, stderr=err))

    def test_install_writes_plist_that_calls_run_due(self):
        with self.launchctl() as lc:
            code, out, _ = self.cli(["schedule", "install"])
        self.assertEqual(code, 0)
        job = plistlib.loads(self.plist.read_bytes())
        self.assertEqual(job["Label"], d.LAUNCH_LABEL)
        self.assertEqual(job["ProgramArguments"][1:], [str(d.Path(d.__file__).resolve()), "run-due"])
        self.assertEqual(job["StartInterval"], d.SCHEDULE_INTERVAL_SEC)
        self.assertEqual(job["StandardOutPath"], str(self.control / "run-due.log"))
        self.assertIn("PATH", job["EnvironmentVariables"])
        self.assertEqual([c.args[0] for c in lc.call_args_list], ["bootout", "bootstrap"])
        self.assertIn("run-due", out)

    def test_install_passes_custom_config_path(self):
        with mock.patch.dict(d.os.environ, {"AGENT_TASK_DISPATCH_CONFIG": "/x/config.toml"}), \
             mock.patch.object(d, "CONFIG_PATH", d.Path("/x/config.toml")), self.launchctl():
            self.cli(["schedule", "install"])
        env = plistlib.loads(self.plist.read_bytes())["EnvironmentVariables"]
        self.assertEqual(env["AGENT_TASK_DISPATCH_CONFIG"], "/x/config.toml")

    def test_install_without_config_refuses(self):
        with mock.patch.object(d, "CONFIG_FOUND", False), self.launchctl() as lc:
            code, _, err = self.cli(["schedule", "install"])
        self.assertNotEqual(code, 0)
        self.assertFalse(self.plist.exists())
        lc.assert_not_called()

    def test_install_reports_launchctl_failure(self):
        with self.launchctl(code=5, err="Bootstrap failed"):
            code, _, err = self.cli(["schedule", "install"])
        self.assertNotEqual(code, 0)
        self.assertIn("Bootstrap failed", err)

    def test_status_not_installed(self):
        with self.launchctl() as lc:
            code, out, _ = self.cli(["schedule"])
        self.assertEqual(code, 0)
        self.assertIn("schedule install", out)
        lc.assert_not_called()

    def test_status_loaded_and_stale_script(self):
        with self.launchctl():
            self.cli(["schedule", "install"])
        job = plistlib.loads(self.plist.read_bytes())
        job["ProgramArguments"][1] = "/old/dispatch.py"
        self.plist.write_bytes(plistlib.dumps(job))
        with self.launchctl(code=0):
            _, out, _ = self.cli(["schedule", "status"])
        self.assertIn(str(self.plist), out)
        self.assertIn("/old/dispatch.py", out)

    def test_status_installed_not_loaded(self):
        with self.launchctl():
            self.cli(["schedule", "install"])
        with self.launchctl(code=113):
            _, out, _ = self.cli(["schedule", "status"])
        self.assertNotIn("/old", out)
        self.assertIn("schedule install", out)

    def test_remove(self):
        with self.launchctl():
            self.cli(["schedule", "install"])
        with self.launchctl() as lc:
            code, out, _ = self.cli(["schedule", "remove"])
        self.assertEqual(code, 0)
        self.assertFalse(self.plist.exists())
        self.assertEqual(lc.call_args.args[0], "bootout")

    def test_outside_macos_nothing_to_schedule(self):
        with mock.patch.object(d.sys, "platform", "linux"), self.launchctl() as lc:
            code, out, _ = self.cli(["schedule", "install"])
        self.assertEqual(code, 0)
        self.assertIn("沙箱", out)
        self.assertFalse(self.plist.exists())
        lc.assert_not_called()

    def test_english_output_has_no_cjk(self):
        with mock.patch.object(d, "LANG", "en"), self.launchctl():
            _, out1, _ = self.cli(["schedule", "install"])
            _, out2, _ = self.cli(["schedule", "status"])
            _, out3, _ = self.cli(["schedule", "remove"])
        for out in (out1, out2, out3):
            self.assertFalse(any("一" <= ch <= "鿿" for ch in out), out)
