import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from legacy_stage import stage
sys.path.pop(0)


class Transfer(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.owners = {"cell", "flight"}
        registry, files = [], {}
        for folder in ("ENERGY/cell", "AEROSPACE/flight"):
            project = self.root / folder
            project.mkdir(parents=True)
            data = folder.encode()
            (project / "input").write_bytes(data)
            registry.append(dict(id=project.name, path=folder, category="research", evidence=["input"]))
            files[project.name + "/input"] = hashlib.sha256(data).hexdigest()
        self.receipt = {"files_sha256": files}
        (self.root / "research-workspace.json").write_text(json.dumps({
            "schema_version": 2, "repositories": registry
        }))

    def test_isolated_copies_and_cleanup(self):
        with stage(self.root, self.receipt, self.owners) as outside:
            for owner in self.owners:
                path = outside / owner / "input"
                self.assertEqual(path.read_text().split("/")[-1], owner)
                self.assertFalse(path.samefile(self.root / path.read_text() / "input"))
            self.assertFalse(any(outside.rglob(".git")))
        self.assertFalse(outside.exists())

    def test_changed_input(self):
        (self.root / "ENERGY/cell/input").write_text("different")
        with self.assertRaisesRegex(ValueError, "input changed"):
            with stage(self.root, self.receipt, self.owners):
                self.fail()

    def test_wrong_owner(self):
        with self.assertRaisesRegex(ValueError, "unapproved"):
            with stage(self.root, self.receipt, {"cell"}):
                self.fail()

    def test_missing_input(self):
        del self.receipt["files_sha256"]["flight/input"]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            with stage(self.root, self.receipt, self.owners):
                self.fail()

    def test_link_and_traversal_refused(self):
        (self.root / "ENERGY/cell/link").symlink_to("input")
        for path in ["cell/link", "cell/../cell/input", "cell/.git/config"]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                with stage(self.root, {"files_sha256": {path: "0" * 64}}, {"cell"}):
                    self.fail()
