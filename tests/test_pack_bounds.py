"""pack stays inside the pack source and the workspace's materials folder."""
import json
import os

import dispatch as d

from tests.helpers import DispatchTestCase


class PackBoundsTest(DispatchTestCase):
    def setUp(self):
        super().setUp()
        self.mk_task("t1")
        self.ws = self.harness / "t1"
        self.src = self.pack_root / "proj"
        self.src.mkdir(parents=True)
        (self.src / "a.md").write_text("content\n", encoding="utf-8")
        self.packs_dir.mkdir()
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        (self.outside / "keep.txt").write_text("must survive\n", encoding="utf-8")

    def pack(self, **rule):
        base = {"source": "proj", "dest": "Proj", "exclude": [], "samples": {}, "transforms": [],
                "change_list": "none", "screened": "2026-11-11", "known": ["a.md", "link.md"]}
        base.update(rule)
        (self.packs_dir / "proj.json").write_text(json.dumps(base), encoding="utf-8")
        return self.cli(["pack", "t1", "proj"])

    def test_dest_outside_materials_is_refused(self):
        for dest in ("../..", "..", "", str(self.outside), "../../../outside"):
            code, _out, _err = self.pack(dest=dest)
            self.assertEqual(code, 2, dest)
        self.assertTrue((self.outside / "keep.txt").exists())
        self.assertTrue((self.ws / "task.json").exists())

    def test_dest_through_a_linked_materials_folder_is_refused(self):
        os.symlink(self.outside, self.ws / "材料")
        (self.outside / "Proj").mkdir()
        code, _out, _err = self.pack()
        self.assertEqual(code, 2)
        self.assertTrue((self.outside / "Proj").exists())

    def test_source_outside_the_pack_root_is_refused(self):
        code, _out, _err = self.pack(source="../outside")
        self.assertEqual(code, 2)
        self.assertFalse((self.ws / "材料" / "Proj" / "keep.txt").exists())

    def test_transform_outside_dest_is_refused(self):
        with self.assertRaises(ValueError):
            self.pack(transforms=[{"type": "replace", "file": "../../task.json", "old": "t1", "new": "x"}])
        self.assertIn('"t1"', (self.ws / "task.json").read_text(encoding="utf-8"))

    def test_links_out_of_the_source_are_not_copied(self):
        os.symlink(self.outside / "keep.txt", self.src / "link.md")
        code, out, err = self.pack()
        self.assertEqual(code, 0, err)
        self.assertTrue((self.ws / "材料" / "Proj" / "a.md").exists())
        self.assertFalse((self.ws / "材料" / "Proj" / "link.md").exists())
        self.assertIn("link.md", out)


class DropBlockTest(DispatchTestCase):
    def test_start_line_without_a_quote_mark(self):
        root = self.tmp / "dest"
        root.mkdir()
        (root / "a.md").write_text("keep 1\n## Private\n> secret\n> more\nkeep 2\n", encoding="utf-8")
        d._apply_transform(root, {"type": "drop_block", "file": "a.md", "start": "## Private"})
        self.assertEqual((root / "a.md").read_text(encoding="utf-8"), "keep 1\nkeep 2\n")

    def test_start_line_that_is_a_quote(self):
        root = self.tmp / "dest"
        root.mkdir()
        (root / "a.md").write_text("keep 1\n> [!private]\n> secret\n\nkeep 2\n", encoding="utf-8")
        d._apply_transform(root, {"type": "drop_block", "file": "a.md", "start": "> [!private]"})
        self.assertEqual((root / "a.md").read_text(encoding="utf-8"), "keep 1\n\nkeep 2\n")
