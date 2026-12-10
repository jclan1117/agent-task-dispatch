"""Private folder names are not built in: they come from sensitive_path_parts in the config."""
from unittest import mock

import dispatch as d

from tests.helpers import DispatchTestCase


class SensitivePathTest(DispatchTestCase):
    def _journal_file(self):
        ws = self.tmp / "ws"
        (ws / "notes" / "Journal").mkdir(parents=True)
        (ws / "notes" / "Journal" / "a.md").write_text("text", encoding="utf-8")
        return ws

    def test_not_blocked_by_default(self):
        ws = self._journal_file()
        self.assertEqual(d.scan(ws, secret_values=["real-secret-value"], words=[]), [])

    def test_blocked_when_configured(self):
        ws = self._journal_file()
        parts = d.GENERIC_SENSITIVE_PATH_PARTS + ["Journal"]
        with mock.patch.object(d, "SENSITIVE_PATH_PARTS", parts):
            hits = d.scan(ws, secret_values=["real-secret-value"], words=[])
        self.assertEqual([h[0] for h in hits], ["notes/Journal/a.md"])

    def test_generic_parts_always_blocked(self):
        ws = self.tmp / "ws"
        ws.mkdir()
        (ws / ".env").write_text("A=1", encoding="utf-8")
        hits = d.scan(ws, secret_values=["real-secret-value"], words=[])
        self.assertEqual([h[0] for h in hits], [".env"])
