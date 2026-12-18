"""Boundary checks for the sibling coordinator, using disposable Git fixtures."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import field


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.here = root / "coord"
        self.here.mkdir()
        self.sibling = root / "study"
        subprocess.run(["git", "init", "-q", self.sibling], check=True)
        self.file = self.sibling / "check.py"
        self.file.write_text("print(1)\n")
        subprocess.run(["git", "add", "check.py"], cwd=self.sibling, check=True)
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false", "commit", "-qm", "test"], cwd=self.sibling, check=True)
        self.project = dict(repository="study", commit="0" * 40,
                            artifacts={"check.py": field.digest(self.file)},
                            checks=[dict(script="check.py", args=[])])
        self.enterContext(patch.object(field, "HERE", self.here))

    def invoke(self, *args, evaluation=None):
        (self.here / "research-workspace.json").write_text(json.dumps({
            "projects": [self.project], "evaluation": evaluation or []
        }))
        with patch.object(sys, "argv", ["field.py", *args]), patch("builtins.print"):
            return field.main()

    def test_verify_checks_all_evaluation_files_without_running_code(self):
        script = self.here / "evaluate.py"
        script.write_text("raise RuntimeError('must not run')\n")
        result = self.here / "result.json"
        result.write_text("{}")
        artifacts = {p.name: field.digest(p) for p in (script, result)}
        checks = [dict(script=script.name, args=[], artifacts=artifacts)]
        with patch.object(field, "replay") as run:
            self.assertEqual(self.invoke("verify", evaluation=checks), 0)
            result.write_text("[]")
            self.assertEqual(self.invoke("verify", evaluation=checks), 1)
            result.unlink()
            self.assertEqual(self.invoke("verify", evaluation=checks), 1)
            self.assertEqual(self.invoke("verify", "study", evaluation=checks), 0)
            result.write_text("{}")
            del artifacts[script.name]
            self.assertEqual(self.invoke("verify", evaluation=checks), 1)
            run.assert_not_called()

    def test_exact_head_is_optional_but_content_is_required(self):
        self.assertEqual(self.invoke("replay"), 0)
        self.assertEqual(self.invoke("verify", "--strict"), 1)
        self.project["commit"] = field.inspect(self.project)[1]["head"]
        self.assertEqual(self.invoke("verify", "--strict"), 0)
        self.file.write_text("raise RuntimeError('tamper')\n")
        with patch.object(field, "replay") as run:
            self.assertEqual(self.invoke("replay"), 1)
            run.assert_not_called()

    def test_symlink_traversal_and_empty_artifacts(self):
        (self.sibling / "alias").symlink_to(self.file)
        for key in ["alias", "../study/check.py", "/absolute", ".git/config", ""]:
            with self.subTest(key=key):
                self.project["artifacts"] = {key: field.digest(self.file)}
                self.assertEqual(self.invoke("verify"), 1)
        self.project["artifacts"] = {}
        self.assertEqual(self.invoke("verify"), 1)

    def test_unbound_script_and_unsafe_flags(self):
        self.project["checks"][0]["script"] = "other.py"
        self.assertEqual(self.invoke("replay"), 1)
        self.project["checks"][0] = dict(script="check.py", args=["--capture"])
        self.assertEqual(self.invoke("replay"), 1)


if __name__ == "__main__":
    unittest.main()
