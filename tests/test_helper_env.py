"""The helper's environment is built from an allowlist, so secrets in the parent's environment never reach it."""
import os
import unittest
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase


class HelperEnvTest(DispatchTestCase):
    def test_drops_everything_not_on_the_allowlist(self):
        planted = {"SMTP_PASS": "x", "GITHUB_TOKEN": "x", "CLAUDE_CODE_SESSION": "x", "AWS_SECRET_ACCESS_KEY": "x",
                   "PATH": "/usr/bin", "HOME": "/tmp/h", "LC_ALL": "C"}
        with mock.patch.dict(os.environ, planted, clear=True):
            env = d.helper_env(HTTPS_PROXY="http://127.0.0.1:1")
        self.assertEqual(env, {"PATH": "/usr/bin", "HOME": "/tmp/h", "LC_ALL": "C",
                               "HTTPS_PROXY": "http://127.0.0.1:1"})

    def test_extra_values_override_inherited_ones(self):
        with mock.patch.dict(os.environ, {"HOME": "/real/home"}, clear=True):
            self.assertEqual(d.helper_env(HOME="/run/home")["HOME"], "/run/home")


if __name__ == "__main__":
    unittest.main()
