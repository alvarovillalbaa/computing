import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


WORKSPACE = Path(__file__).resolve().parents[2]
LAUNCHER = WORKSPACE / "scripts/verify_archived_study.py"
DRIVER = """
import json
from pathlib import Path
import runpy
import sys

launcher, root, project = sys.argv[1:]
verify = runpy.run_path(launcher)["verify"]
print(json.dumps(verify(Path(root), project)))
"""

THERMAL = """
def verify():
    return {"verified_rows": 1}
"""

DEMAND = """
from pathlib import Path

def write_json(path, value):
    path.write_text(str(value))

def check():
    path = Path(__file__).resolve().parents[1] / "docs/results/2026/11-04/verification.json"
    write_json(path, {"scheduled": 1})
    print("legacy receipt")
"""


class ArchivedVerificationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.owner = self.root / "owner"
        self.entry = self.owner / "scripts/verify.py"
        self.archive = self.owner / "docs/results/2026/11-04/verification.json"
        self.entry.parent.mkdir(parents=True)
        self.archive.parent.mkdir(parents=True)
        self.archive.write_text('{"saved": true}\n')
        (self.owner / "src").mkdir()

    def bind(self, project, key, legacy):
        self.entry.write_text(legacy)
        sha = hashlib.sha256(self.entry.read_bytes()).hexdigest()
        self.archive.with_name("source-export.json").write_text(json.dumps({key: {"scripts/verify.py": sha}}))
        registry = {"schema_version": 1, "repositories": [
            {"id": project, "path": "owner", "category": "research",
             "evidence": ["docs/results/2026/11-04/verification.json"]},
        ]}
        (self.root / "research-workspace.json").write_text(json.dumps(registry))

    def replay(self, project):
        return subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", DRIVER, str(LAUNCHER), str(self.root), project],
            capture_output=True, text=True, timeout=30,
        )

    def assert_archive_retained(self):
        self.assertEqual(self.archive.read_bytes(), b'{"saved": true}\n')

    def test_returned_and_captured_receipts_preserve_archive(self):
        for project, key, source, expected in (
            ("EN-04", "tracked_source_hashes", THERMAL, {"verified_rows": 1}),
            ("EN-05", "source_file_sha256", DEMAND, {"scheduled": 1}),
        ):
            with self.subTest(project=project):
                self.bind(project, key, source)
                got = self.replay(project)
                self.assertEqual(got.returncode, 0, got.stderr)
                self.assertEqual(json.loads(got.stdout)["verification"], expected)
                self.assert_archive_retained()

    def test_writes_outside_the_legacy_receipt_adapter_are_refused(self):
        self.bind("EN-05", "source_file_sha256", DEMAND.replace(
            "    write_json(path,", "    path.write_text('should not be saved')\n    write_json(path,",
        ))
        got = self.replay("EN-05")
        self.assertNotEqual(got.returncode, 0)
        self.assertIn("refused writable open", got.stderr)
        self.assert_archive_retained()

    def test_changed_legacy_entry_is_refused_before_execution(self):
        self.bind("EN-04", "tracked_source_hashes", THERMAL)
        self.entry.write_text("raise RuntimeError('should not execute')\n")
        got = self.replay("EN-04")
        self.assertNotEqual(got.returncode, 0)
        self.assertIn("legacy verifier differs", got.stderr)
        self.assertNotIn("should not execute", got.stderr)
        self.assert_archive_retained()

    def test_verifier_cannot_open_socket_or_spawn_process(self):
        for action, error in (
            ("import socket; socket.socket()", "socket.__new__"),
            ("import subprocess; subprocess.run(['/usr/bin/true'])", "subprocess.Popen"),
        ):
            with self.subTest(action=action):
                source = f"def verify():\n    {action}\n    return {{}}\n"
                self.bind("EN-04", "tracked_source_hashes", source)
                got = self.replay("EN-04")
                self.assertNotEqual(got.returncode, 0)
                self.assertIn(f"archived verification refused {error}", got.stderr)
                self.assert_archive_retained()
