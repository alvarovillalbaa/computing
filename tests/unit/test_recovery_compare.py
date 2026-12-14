"""Exercise the recovery CLI with authored files and disposable Git repositories."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "recovery_compare.py"
ORIGINAL = b"baseline\x00\n\n"
RECOVERED = b"authored recovery fixture\n"


class RecoveryComparisonTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="research-recovery-test-")
        self.addCleanup(temporary.cleanup)
        self.parent = Path(temporary.name).resolve()
        self.workspace = self.parent / "workspace"
        self.recovered = self.parent / "recovered"
        self.reference = self.parent / "reference"
        self.manifest = self.parent / "manifest.json"
        for folder in (self.workspace, self.recovered, self.reference):
            folder.mkdir()
        self.environment = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        self.owners = []

    def git(self, repo, *args, data=None):
        return subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=Recovery fixture", "-c", "user.email=fixture@example.invalid",
             "-c", "commit.gpgsign=false", *args], input=data, env=self.environment,
            capture_output=True, check=True, timeout=10,
        ).stdout

    def owner(self, name, files):
        repo = self.workspace / name
        repo.mkdir()
        self.git(repo, "init", "--initial-branch=main")
        for path in files:
            (repo / path).write_bytes(ORIGINAL)
        self.git(repo, "add", "--", *files)
        self.git(repo, "commit", "-m", "Authored baseline")
        self.owners.append({"id": name, "path": name, "category": "research", "evidence": [files[0]]})
        return repo, self.git(repo, "rev-parse", "HEAD").decode("ascii").strip()

    def entry(self, source, data=RECOVERED, *, owner=None, target=None, base=None):
        path = self.recovered / source
        if data is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return {"recovered_path": source, "recovered_sha256": sha256(data).hexdigest() if data is not None else None,
                "owner_id": owner, "owner_path": target, "base": base}

    def git_base(self, commit, path, data=ORIGINAL):
        return {"kind": "owner_git", "commit": commit, "path": path,
                "sha256": sha256(data).hexdigest() if data is not None else None}

    def run_cli(self, entries=None, *, recovery=None):
        registry = {"schema_version": 1, "repositories": self.owners}
        (self.workspace / "registry.json").write_text(json.dumps(registry), encoding="utf-8")
        if entries is not None:
            manifest = {"schema_version": 1, "acquisition_id": "authored-rehearsal", "entries": entries}
            self.manifest.write_text(json.dumps(manifest), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--root", str(self.workspace), "--registry", "registry.json",
             "--recovered-root", str(recovery or self.recovered), "--manifest", str(self.manifest),
             "--base-root", str(self.reference)], capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(result.stderr, b"")
        self.assertNotIn(os.fsencode(self.parent), result.stdout)
        self.assertNotIn(RECOVERED.rstrip(), result.stdout)
        return result.returncode, json.loads(result.stdout)

    def test_compares_two_owners_with_historical_git_and_reference_bases(self):
        names = ["unchanged.txt", "only recovered.bin", "current.txt", "diverged.txt", "same current.txt",
                 "deleted.txt", "mode.txt"]
        alpha, original_commit = self.owner("alpha", names)
        beta, beta_head = self.owner("beta", ["renamed.txt"])
        (alpha / "current.txt").write_bytes(b"current revision")
        (alpha / "diverged.txt").write_bytes(b"current revision")
        self.git(alpha, "add", "current.txt", "diverged.txt")
        self.git(alpha, "commit", "-m", "Current revisions after base")
        (alpha / "same current.txt").write_bytes(RECOVERED)
        contents = [ORIGINAL, RECOVERED, ORIGINAL, RECOVERED, RECOVERED, None, ORIGINAL]
        entries = [self.entry("before/" + name, data, owner="alpha", target=name,
                              base=self.git_base(original_commit, name)) for name, data in zip(names, contents)]
        (self.recovered / "before/mode.txt").chmod(0o755)
        (self.reference / "original-name.txt").write_bytes(ORIGINAL)
        entries.append(self.entry("original-name.txt", owner="beta", target="renamed.txt", base={
            "kind": "reference_file", "path": "original-name.txt", "sha256": sha256(ORIGINAL).hexdigest(),
        }))
        entries.append(self.entry("old folder/[new].txt", owner="beta", target="[new].txt",
                                  base=self.git_base(beta_head, "[new].txt", None)))
        code, report = self.run_cli(entries)
        self.assertEqual(code, 0, report)
        self.assertTrue(report["comparison_complete"])
        self.assertEqual(report["applied_changes"], 0)
        self.assertEqual(report["manifest_sha256"], sha256(self.manifest.read_bytes()).hexdigest())
        rows = report["entries"]
        self.assertEqual([row["status"] for row in rows], [
            "all_match", "recovered_only", "current_only", "diverged", "same_as_worktree", "recovered_only",
            "recovered_only", "recovered_only", "recovered_only",
        ])
        self.assertEqual(rows[2]["base_file"]["sha256"], sha256(ORIGINAL).hexdigest())
        self.assertNotEqual(rows[2]["current"]["head_commit"], original_commit)
        self.assertIsNone(rows[5]["recovered"]["sha256"])
        self.assertTrue(rows[6]["recovered"]["executable"])
        self.assertFalse(rows[6]["base_file"]["executable"])
        self.assertFalse((beta / "[new].txt").exists())

    def test_reports_conflict_stages_and_distinct_staged_and_working_versions(self):
        repo, head = self.owner("alpha", ["split.txt", "merge.txt"])
        (repo / "split.txt").write_bytes(b"staged bytes")
        self.git(repo, "add", "split.txt")
        (repo / "split.txt").write_bytes(b"unstaged bytes")
        object_ids = [self.git(repo, "hash-object", "-w", "--stdin", data=text).strip() for text in
                      (ORIGINAL, b"conflict side one", b"conflict side two")]
        records = b"0 " + b"0" * len(object_ids[0]) + b"\tmerge.txt\n"
        for stage, oid in enumerate(object_ids, start=1):
            records += b"100644 " + oid + f" {stage}\tmerge.txt\n".encode("ascii")
        self.git(repo, "update-index", "--index-info", data=records)
        index = repo / ".git" / "index"
        index_before = (index.read_bytes(), index.stat().st_mtime_ns)
        entries = [self.entry(name, owner="alpha", target=name, base=self.git_base(head, name))
                   for name in ("split.txt", "merge.txt")]
        code, report = self.run_cli(entries)
        self.assertEqual(code, 1, report)
        self.assertFalse(report["comparison_complete"])
        self.assertEqual(report["summary"], {"staged_worktree_split": 1, "unmerged_index": 1})
        split, merge = report["entries"]
        self.assertEqual(split["current"]["index_stages"]["0"]["sha256"], sha256(b"staged bytes").hexdigest())
        self.assertEqual(split["current"]["working_file"]["sha256"], sha256(b"unstaged bytes").hexdigest())
        self.assertEqual(split["base_file"]["sha256"], sha256(ORIGINAL).hexdigest())
        self.assertEqual(set(merge["current"]["index_stages"]), {"1", "2", "3"})
        self.assertEqual((index.read_bytes(), index.stat().st_mtime_ns), index_before)
        self.assertEqual((repo / "split.txt").read_bytes(), b"unstaged bytes")

    def test_keeps_missing_provenance_and_hash_mismatches_unresolved(self):
        names = ["unknown.txt", "missing.txt", "hash.txt", "commit.txt"]
        _, head = self.owner("alpha", names)
        entries = [self.entry("unknown.txt", ORIGINAL, owner="alpha", target="unknown.txt"),
                   self.entry("unmapped.txt"),
                   self.entry("missing.txt", owner="alpha", target="missing.txt"),
                   self.entry("hash.txt", owner="alpha", target="hash.txt",
                              base=self.git_base(head, "hash.txt", RECOVERED)),
                   self.entry("commit.txt", owner="alpha", target="commit.txt",
                              base=self.git_base("a" * len(head), "commit.txt"))]
        (self.recovered / "missing.txt").unlink()
        code, report = self.run_cli(entries)
        self.assertEqual(code, 1, report)
        self.assertEqual(report["summary"], {"base_unknown": 1, "unmapped": 1, "unavailable": 3})
        rows = report["entries"]
        self.assertTrue(rows[0]["matches_worktree"])
        self.assertEqual([row["reason"] for row in rows[2:]], [
            "recovered_digest_or_presence_mismatch", "base_digest_or_presence_mismatch", "base_commit_not_local",
        ])

    def test_refuses_file_symlinks_directory_symlinks_fifos_and_nested_repositories(self):
        repo, head = self.owner("alpha", ["baseline.txt"])
        private = self.parent / "outside.txt"
        private.write_bytes(b"out-of-scope bytes")
        entries = [self.entry("linked.txt", None), self.entry("dir-link/outside.txt", None),
                   self.entry("fifo", None), self.entry("current.txt", owner="alpha", target="current.txt",
                                                     base=self.git_base(head, "current.txt", None)),
                   self.entry("nested.txt", owner="alpha", target="nested/file.txt")]
        (self.recovered / "linked.txt").symlink_to(private)
        (self.recovered / "dir-link").symlink_to(self.parent, target_is_directory=True)
        os.mkfifo(self.recovered / "fifo")
        (repo / "current.txt").symlink_to(private)
        (repo / "nested").mkdir()
        (repo / "nested/.git").mkdir()
        code, report = self.run_cli(entries)
        self.assertEqual(code, 1, report)
        self.assertEqual(report["summary"], {"unavailable": 5})
        self.assertEqual(report["entries"][2]["reason"], "only_regular_files_are_comparable")
        self.assertEqual(report["entries"][4]["reason"], "owner_path_enters_nested_repository")

    def test_refuses_ambiguous_manifest_and_overlapping_roots(self):
        self.owner("alpha", ["baseline.txt"])
        entry = self.entry("baseline.txt", owner="alpha", target="baseline.txt")
        for unsafe_path in ("../outside", ".GiT/config", "a//b"):
            with self.subTest(path=unsafe_path):
                code, report = self.run_cli([{**entry, "recovered_path": unsafe_path}])
                self.assertEqual(code, 2)
                self.assertFalse(report["valid"])
        duplicate = self.entry("upper.txt", owner="alpha", target="Baseline.txt")
        code, report = self.run_cli([entry, duplicate])
        self.assertEqual((code, report["error"]), (2, "duplicate_owner_destination"))
        code, report = self.run_cli([entry], recovery=self.workspace)
        self.assertEqual((code, report["error"]), (2, "workspace_recovery_and_reference_roots_must_be_disjoint"))
        self.manifest.write_text('{"schema_version": 1, "schema_version": 1}', encoding="utf-8")
        code, report = self.run_cli()
        self.assertEqual((code, report["error"]), (2, "duplicate_manifest_key"))
