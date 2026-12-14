"""T2 temporary repositories exercise inventory boundaries without network access."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "workspace.py"
SPEC = importlib.util.spec_from_file_location("workspace_inventory", SCRIPT)
workspace = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workspace)


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="research-workspace-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()

    def git(self, repo, *arguments):
        environment = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        return subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=T2 fixture", "-c",
             "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", *arguments],
            check=True, capture_output=True, text=True, env=environment,
        ).stdout.rstrip("\n")

    def repository(self, name="study"):
        repo = self.root / name
        repo.mkdir()
        self.git(repo, "init", "--initial-branch=main")
        (repo / "README.md").write_text("Invented fixture\n", encoding="utf-8")
        self.git(repo, "add", "README.md")
        self.git(repo, "commit", "-m", "T2 baseline")
        return repo

    def registry(self, names=("study",)):
        data = {"schema_version": 1, "repositories": [
            {"id": name, "path": name, "category": "research", "evidence": ["README.md"]}
            for name in names]}
        (self.root / "registry.json").write_text(json.dumps(data), encoding="utf-8")
        return data

    def report(self):
        return workspace.inventory(self.root, "registry.json")

    def test_field_inventory_and_shared_lab_scope(self):
        for field in ("AI", "ENERGY", "QUANTUM"):
            (self.root / field).mkdir()
        names = ["AI/curation", "ENERGY/dispatch"]
        for name in names + ["AI/lab", "ENERGY/new", "QUANTUM/other"]:
            self.repository(name)
        data = self.registry(names)
        with self.assertRaises(workspace.InventoryError):
            self.report()
        data["schema_version"] = 2
        registry = self.root / "registry.json"
        registry.write_text(json.dumps(data))
        self.assertEqual(self.report()["extra_repositories"], ["ENERGY/new"])
        for bad in ["AI/../other", "deep/extra/repo", "ENERGY/DISPATCH", "flat"]:
            data["repositories"][0]["path"] = bad
            registry.write_text(json.dumps(data))
            with self.assertRaises(workspace.InventoryError):
                self.report()

    def test_clean_repository_without_remote(self):
        repo = self.repository()
        self.registry()
        report = self.report()
        state = report["repositories"][0]["git"]
        self.assertTrue(report["consistent"])
        self.assertEqual(state["head"], self.git(repo, "rev-parse", "HEAD"))
        self.assertEqual(state["tree"], self.git(repo, "rev-parse", "HEAD^{tree}"))
        self.assertEqual(state["branch"], "main")
        self.assertEqual(state["remotes"], [])
        self.assertNotIn(str(self.root), json.dumps(report))

    def test_dirty_files_index_and_head_are_preserved(self):
        repo = self.repository()
        self.registry()
        (repo / "README.md").write_text("Staged change\n", encoding="utf-8")
        self.git(repo, "add", "README.md")
        (repo / "README.md").write_text("Unstaged change\n", encoding="utf-8")
        (repo / "new.txt").write_text("Untracked\n", encoding="utf-8")
        index = repo / ".git" / "index"
        before = (index.read_bytes(), index.stat().st_mtime_ns,
                  (repo / "README.md").read_bytes(), self.git(repo, "rev-parse", "HEAD"))
        state = self.report()["repositories"][0]["git"]
        after = (index.read_bytes(), index.stat().st_mtime_ns,
                 (repo / "README.md").read_bytes(), self.git(repo, "rev-parse", "HEAD"))
        self.assertEqual(before, after)
        self.assertTrue(state["dirty"])
        self.assertIn("MM README.md", state["status"])
        self.assertIn("?? new.txt", state["status"])

    def test_configured_remote_credentials_are_removed(self):
        repo = self.repository()
        self.registry()
        self.git(repo, "config", "remote.origin.url",
                 "https://user:secret@example.invalid/org/repo.git?token=private#fragment")
        self.git(repo, "config", "remote.ssh.url", "git@example.invalid:org/repo.git")
        self.git(repo, "config", "remote.disk.url", str(self.root / "private-store"))
        remotes = {r["name"]: r["urls"] for r in self.report()["repositories"][0]["git"]["remotes"]}
        self.assertEqual(remotes["origin"], ["https://example.invalid/org/repo.git"])
        self.assertEqual(remotes["ssh"], ["ssh://example.invalid/org/repo.git"])
        self.assertEqual(remotes["disk"], ["local-or-unsupported-remote-redacted"])

    def test_missing_and_extra_repositories_are_visible(self):
        self.repository("extra")
        self.registry(("missing",))
        report = self.report()
        self.assertFalse(report["consistent"])
        self.assertEqual(report["missing_repositories"], ["missing"])
        self.assertEqual(report["extra_repositories"], ["extra"])

    def test_traversal_and_absolute_registry_paths_are_rejected(self):
        for relative in ("../registry.json", str(self.root / "registry.json")):
            with self.subTest(relative=relative), self.assertRaises(workspace.InventoryError):
                workspace.inventory(self.root, relative)

    def test_registry_repository_and_evidence_escape_are_rejected(self):
        self.repository()
        for key, value in (("path", "../outside"), ("evidence", ["../outside.md"])):
            data = self.registry()
            data["repositories"][0][key] = value
            (self.root / "registry.json").write_text(json.dumps(data), encoding="utf-8")
            with self.subTest(key=key), self.assertRaises(workspace.InventoryError):
                self.report()

    def test_symlink_workspace_repository_registry_and_evidence_are_rejected(self):
        repo = self.repository()
        self.registry()
        root_alias = self.root / "alias"
        root_alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(workspace.InventoryError):
            workspace.inventory(root_alias, "registry.json")
        alias = self.root / "registry-alias.json"
        alias.symlink_to(self.root / "registry.json")
        with self.assertRaises(workspace.InventoryError):
            workspace.inventory(self.root, "registry-alias.json")
        (repo / "README.md").unlink()
        (repo / "README.md").symlink_to(self.root / "registry.json")
        with self.assertRaises(workspace.InventoryError):
            self.report()
        self.registry(("alias",))
        with self.assertRaises(workspace.InventoryError):
            self.report()

    def test_symlink_git_metadata_is_not_followed(self):
        repo = self.repository()
        self.registry()
        (repo / ".git").rename(repo / "metadata")
        (repo / ".git").symlink_to(repo / "metadata", target_is_directory=True)
        self.assertEqual(self.report()["repositories"][0]["error"],
                         "symlink_git_metadata_rejected")

    def test_external_worktree_metadata_is_not_followed(self):
        repo = self.root / "study"
        repo.mkdir()
        (repo / ".git").write_text("gitdir: ../../outside\n", encoding="utf-8")
        (repo / "README.md").write_text("fixture\n", encoding="utf-8")
        self.registry()
        self.assertEqual(self.report()["repositories"][0]["error"],
                         "git_metadata_outside_root_or_symlink")

    def test_symlink_inside_git_metadata_is_not_followed(self):
        repo = self.repository()
        self.registry()
        (repo / ".git" / "refs" / "external").symlink_to(self.root.parent)
        self.assertEqual(self.report()["repositories"][0]["error"],
                         "symlink_git_metadata_rejected")

    def test_common_directory_cannot_escape_workspace(self):
        repo = self.repository()
        self.registry()
        (repo / ".git" / "commondir").write_text("../../../outside\n", encoding="utf-8")
        self.assertEqual(self.report()["repositories"][0]["error"],
                         "git_metadata_outside_root_or_symlink")

    def test_config_include_is_rejected_before_git_runs(self):
        repo = self.repository()
        self.registry()
        with (repo / ".git" / "config").open("a", encoding="utf-8") as config:
            config.write("\n[include]\npath = /outside/config\n")
        with patch.object(workspace, "git", side_effect=AssertionError("Git must not run")):
            self.assertEqual(self.report()["repositories"][0]["error"],
                             "git_config_include_rejected")

    def test_alternate_object_store_is_rejected_before_git_runs(self):
        repo = self.repository()
        self.registry()
        (repo / ".git" / "objects" / "info" / "alternates").write_text(
            "/outside/objects\n", encoding="utf-8")
        with patch.object(workspace, "git", side_effect=AssertionError("Git must not run")):
            self.assertEqual(self.report()["repositories"][0]["error"],
                             "alternate_object_store_rejected")

    def test_partial_clone_is_rejected_before_git_can_fetch(self):
        repo = self.repository()
        self.registry()
        (repo / ".git" / "objects" / "pack" / "fixture.promisor").write_text(
            "", encoding="utf-8")
        with patch.object(workspace, "git", side_effect=AssertionError("Git must not run")):
            self.assertEqual(self.report()["repositories"][0]["error"],
                             "partial_clone_metadata_rejected")

    def test_inherited_git_directory_cannot_redirect_inventory(self):
        repo = self.repository()
        other = self.repository("other")
        self.registry()
        with patch.dict(os.environ, {"GIT_DIR": str(other / ".git")}):
            state = self.report()["repositories"][0]["git"]
        self.assertEqual(state["head"], self.git(repo, "rev-parse", "HEAD"))

    def test_fsmonitor_hook_is_not_executed(self):
        repo = self.repository()
        self.registry()
        sentinel = repo / "hook-executed"
        hook = repo / ".git" / "hooks" / "fixture-monitor"
        hook.write_text("#!/bin/sh\ntouch '" + str(sentinel) + "'\n", encoding="utf-8")
        hook.chmod(0o755)
        self.git(repo, "config", "core.fsmonitor", str(hook))
        self.assertTrue(self.report()["consistent"])
        self.assertFalse(sentinel.exists())

    def test_missing_evidence_and_detached_head_are_reported(self):
        repo = self.repository()
        self.registry()
        self.git(repo, "checkout", "--detach")
        (repo / "README.md").unlink()
        report = self.report()
        self.assertFalse(report["consistent"])
        self.assertEqual(report["repositories"][0]["missing_evidence"], ["README.md"])
        self.assertIsNone(report["repositories"][0]["git"]["branch"])

    def test_cli_emits_json_with_portable_error_and_exit_code(self):
        self.registry(("missing",))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = workspace.main(["inventory", "--root", str(self.root),
                                   "--registry", "registry.json"])
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(output.getvalue())["consistent"])
        self.assertNotIn(str(self.root), output.getvalue())


if __name__ == "__main__":
    unittest.main()
