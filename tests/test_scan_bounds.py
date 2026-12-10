"""The secret scan: links out of the workspace, pipes, archives, key formats, word case."""
import os
import signal

import dispatch as d

from tests.helpers import DispatchTestCase


def fake(*parts):
    # Built at run time so no key-shaped string sits in the repository.
    return "".join(parts)


class ScanBoundsTest(DispatchTestCase):
    def setUp(self):
        super().setUp()
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        (self.outside / "notes.md").write_text("Zephyr was here\n", encoding="utf-8")

    def scan(self, words=()):
        return d.scan(self.ws, secret_values=[], words=list(words))

    def test_linked_folder_out_of_the_workspace_is_a_hit(self):
        os.symlink(self.outside, self.ws / "linked")
        self.assertIn(("linked", "链接指向工作区以外"), self.scan(["Zephyr"]))

    def test_linked_file_out_of_the_workspace_is_a_hit(self):
        os.symlink(self.outside / "notes.md", self.ws / "notes.md")
        self.assertIn(("notes.md", "链接指向工作区以外"), self.scan())

    def test_link_inside_the_workspace_is_fine(self):
        (self.ws / "a").mkdir()
        (self.ws / "a" / "x.md").write_text("plain\n", encoding="utf-8")
        os.symlink(self.ws / "a", self.ws / "b")
        os.symlink(self.ws / "a" / "x.md", self.ws / "y.md")
        self.assertEqual(self.scan(), [])

    def test_a_pipe_does_not_hang_the_scan(self):
        os.mkfifo(self.ws / "pipe")
        signal.alarm(5)
        try:
            self.assertEqual(self.scan(), [])
        finally:
            signal.alarm(0)

    def test_archives_are_hits(self):
        (self.ws / "bundle.zip").write_bytes(b"PK\x03\x04")
        self.assertIn(("bundle.zip", "压缩包（扫描看不到里面）"), self.scan())

    def test_key_formats(self):
        samples = {
            "anthropic": fake("sk-", "ant-api03-", "A1b2" * 6),
            "openai": fake("sk-", "proj-", "A1b2" * 6),
            "github": fake("gh", "p_", "A1b2" * 9),
            "github_pat": fake("github", "_pat_", "A1b2" * 6),
            "aws": fake("AK", "IA", "ABCDEFGHIJKLMNOP"),
            "google": fake("AI", "za", "A1b2c3d4e5" * 3, "A1b2c"),
            "slack": fake("xo", "xb-", "1234567890-abc"),
            "pem": fake("-----BEGIN ", "OPENSSH PRIVATE KEY-----"),
        }
        for name, value in samples.items():
            (self.ws / "f.md").write_text(f"text {value} text\n", encoding="utf-8")
            self.assertEqual(self.scan(), [("f.md", "密钥")], name)

    def test_plain_text_is_not_a_hit(self):
        for text in ("sk-ant-oat01-… is a token format; ask for a key.",
                     "write agent-task-dispatch-selftest-escape.txt outside",
                     "a risk-adjusted-return-calculation-model"):
            (self.ws / "f.md").write_text(text + "\n", encoding="utf-8")
            self.assertEqual(self.scan(), [], text)

    def test_ascii_words_match_in_any_case(self):
        (self.ws / "f.md").write_text("zephyr and ZEPHYR\n", encoding="utf-8")
        self.assertEqual(self.scan(["Zephyr"]), [("f.md", "敏感词")])

    def test_chinese_words_still_match_in_gb18030(self):
        (self.ws / "f.md").write_bytes("这里有私房词".encode("gb18030"))
        self.assertEqual(self.scan(["私房词"]), [("f.md", "敏感词")])
