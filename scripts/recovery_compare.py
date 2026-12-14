"""Read-only comparison of explicitly mapped recovery files across research owners."""

import argparse
from collections import Counter
from contextlib import ExitStack
from hashlib import file_digest, sha256
from itertools import combinations
import json
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import sys
from time import monotonic
from unicodedata import normalize

from workspace import InventoryError, confined, git, git_invocation, load_registry, validate_repository, workspace_root


class ComparisonError(ValueError):
    """A comparison input could not be resolved at its declared boundary."""


ABSENT = {"sha256": None, "executable": None}
UNRESOLVED = {"unmapped", "base_unknown", "unavailable", "unmerged_index", "staged_worktree_split"}
MAX_MANIFEST_BYTES = 1024 * 1024
HEX = re.compile(r"[0-9a-f]{64}")
GIT_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


def require(condition, message):
    if not condition:
        raise ComparisonError(message)


def safe_parts(value):
    require(isinstance(value, str) and value and not value.startswith("/")
            and not any(ord(ch) < 32 or ch == "\\" or 0xD800 <= ord(ch) <= 0xDFFF for ch in value),
            "invalid_relative_file_path")
    parts = value.split("/")
    require(all(p and p not in (".", "..") and p.casefold() != ".git" for p in parts),
            "relative_file_path_traversal_or_git_metadata")
    return parts


def distinct_keys(items):
    keys = dict(items)
    require(len(keys) == len(items), "duplicate_manifest_key")
    return keys


def exact_keys(value, keys, detail):
    require(isinstance(value, dict) and set(value) == set(keys), detail)


def digest_or_absent(value):
    return value is None or (isinstance(value, str) and HEX.fullmatch(value) is not None)


def validate_base(base):
    if base is None:
        return
    require(isinstance(base, dict), "invalid_base")
    kind = base.get("kind")
    if kind == "owner_git":
        exact_keys(base, ("kind", "commit", "path", "sha256"), "invalid_git_base")
        commit = base["commit"]
        require(isinstance(commit, str) and GIT_OID.fullmatch(commit), "base_requires_full_commit_object_id")
    else:
        require(kind == "reference_file", "unknown_base_kind")
        exact_keys(base, ("kind", "path", "sha256"), "invalid_reference_base")
        require(base["sha256"] is not None, "reference_file_requires_content_hash")
    safe_parts(base["path"])
    require(digest_or_absent(base["sha256"]), "invalid_base_digest")


def read_manifest(path):
    directory = workspace_root(path.absolute().parent)
    fd = os.open(directory / path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        initial = os.fstat(fd)
        require(stat.S_ISREG(initial.st_mode), "manifest_requires_regular_file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(MAX_MANIFEST_BYTES + 1)
        named = (directory / path.name).lstat()
        require(mode_signature(initial) == mode_signature(os.fstat(fd)) == mode_signature(named),
                "manifest_changed_during_read")
    finally:
        os.close(fd)
    require(len(data) <= MAX_MANIFEST_BYTES, "manifest_exceeds_one_MiB")
    manifest = json.loads(data, object_pairs_hook=distinct_keys)
    exact_keys(manifest, ("schema_version", "acquisition_id", "entries"), "invalid_manifest_fields")
    require(type(manifest["schema_version"]) is int and manifest["schema_version"] == 1,
            "unsupported_manifest_version")
    source = manifest["acquisition_id"]
    require(isinstance(source, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", source),
            "invalid_acquisition_identifier")
    selected = manifest["entries"]
    require(isinstance(selected, list) and selected, "manifest_requires_entries")
    source_paths, destinations = set(), set()
    for entry in selected:
        exact_keys(entry, ("recovered_path", "recovered_sha256", "owner_id", "owner_path", "base"),
                   "invalid_candidate_fields")
        recovered = entry["recovered_path"]
        safe_parts(recovered)
        require(recovered not in source_paths, "duplicate_recovered_path")
        source_paths.add(recovered)
        require(digest_or_absent(entry["recovered_sha256"]), "invalid_recovered_digest")
        owner, target = entry["owner_id"], entry["owner_path"]
        if owner is None:
            require(target is None and entry["base"] is None, "unmapped_file_requires_null_owner_fields")
            continue
        require(isinstance(owner, str) and bool(owner), "invalid_owner_id")
        safe_parts(target)
        # Mac volumes and transfers can compare names case-insensitively.
        key = owner, normalize("NFC", target.casefold())
        require(key not in destinations, "duplicate_owner_destination")
        destinations.add(key)
        validate_base(entry["base"])
    return source, selected, sha256(data).hexdigest()


def mode_signature(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def file_identity(root, name, *, owner=False):
    parts = safe_parts(name)
    dir_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    with ExitStack() as stack:
        def open_dir(raw, parent=None):
            fd = os.open(raw, dir_flags, dir_fd=parent)
            stack.callback(os.close, fd)
            return fd

        directory = open_dir(root)
        try:
            for part in parts[:-1]:
                directory = open_dir(part, directory)
                if owner:
                    try:
                        os.stat(".git", dir_fd=directory, follow_symlinks=False)
                    except FileNotFoundError:
                        pass
                    else:
                        raise ComparisonError("owner_path_enters_nested_repository")
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            return ABSENT.copy()
        stack.callback(os.close, fd)
        initial = os.fstat(fd)
        require(stat.S_ISREG(initial.st_mode), "only_regular_files_are_comparable")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            digest = file_digest(stream, "sha256").hexdigest()
            final = os.fstat(fd)
            named = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
            require(mode_signature(initial) == mode_signature(final) == mode_signature(named),
                    "file_changed_during_read")
            return {"sha256": digest, "executable": bool(initial.st_mode & stat.S_IXUSR)}


def git_blob(repo, mode, object_id):
    require(mode in (b"100644", b"100755") and GIT_OID.fullmatch(object_id.decode("ascii")),
            "only_regular_git_blobs_are_comparable")
    command, environment = git_invocation(repo, "cat-file", "blob", object_id.decode("ascii"))
    digest = sha256()
    deadline = monotonic() + 20
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=environment) as child:
        try:
            fd = child.stdout.fileno()
            while True:
                readable, _, _ = select.select([fd], [], [], max(0, deadline - monotonic()))
                require(bool(readable) and monotonic() < deadline, "git_blob_read_timed_out")
                block = os.read(fd, 1024 * 1024)
                if not block:
                    break
                digest.update(block)
            require(child.wait(timeout=max(0, deadline - monotonic())) == 0, "git_blob_read_failed")
        finally:
            if child.poll() is None:
                child.kill()
    return {"sha256": digest.hexdigest(), "executable": mode == b"100755"}


def tree_file(repo, commit, name):
    raw = git(repo, "--literal-pathspecs", "ls-tree", "-z", "--full-tree", commit, "--", name, binary=True)
    if not raw:
        return ABSENT.copy()
    require(raw.count(b"\0") == 1, "ambiguous_git_tree_path")
    header, actual = raw[:-1].split(b"\t", 1)
    mode, role, oid = header.split()
    require(role == b"blob" and actual == os.fsencode(name), "non_file_or_mismatched_git_tree_path")
    return git_blob(repo, mode, oid)


def index_file(repo, name):
    raw = git(repo, "--literal-pathspecs", "ls-files", "--stage", "-z", "--", name, binary=True)
    if not raw:
        return {}, ABSENT.copy()
    stages = {}
    for item in raw.rstrip(b"\0").split(b"\0"):
        header, actual = item.split(b"\t", 1)
        mode, oid, slot = header.split()
        require(actual == os.fsencode(name) and slot in (b"0", b"1", b"2", b"3"),
                "mismatched_index_path")
        stages[slot.decode("ascii")] = git_blob(repo, mode, oid)
    return stages, stages.get("0")


def read_base(base, repo, reference):
    if base is None:
        return None
    if base["kind"] == "owner_git":
        commit = base["commit"]
        resolved = git(repo, "rev-parse", "--verify", "--end-of-options", commit + "^{commit}", optional=True)
        require(resolved == commit, "base_commit_not_local")
        identity = tree_file(repo, commit, base["path"])
    else:
        require(reference is not None, "reference_root_required")
        identity = file_identity(reference, base["path"])
    require(identity["sha256"] == base["sha256"], "base_digest_or_presence_mismatch")
    return identity


def compare_candidate(entry, recovery, repo, head, reference, report):
    recovered = file_identity(recovery, entry["recovered_path"])
    if recovered["sha256"] != entry["recovered_sha256"]:
        raise ComparisonError("recovered_digest_or_presence_mismatch")
    report["recovered"] = recovered
    if repo is None:
        return "unmapped"
    target = entry["owner_path"]
    worktree = file_identity(repo, target, owner=True)
    committed = tree_file(repo, head, target) if head else ABSENT.copy()
    stages, staged = index_file(repo, target)
    report["current"] = {"head_commit": head, "head_file": committed, "working_file": worktree, "index_stages": stages}
    report["matches_worktree"] = recovered == worktree
    base = read_base(entry["base"], repo, reference)
    report["base_file"] = base
    if len(stages) > 1 or (stages and staged is None):
        return "unmerged_index"
    if staged != committed and staged != worktree:
        return "staged_worktree_split"
    if base is None:
        return "base_unknown"
    if recovered == worktree:
        return "all_match" if base == worktree == committed == staged else "same_as_worktree"
    if worktree == base == committed == staged:
        return "recovered_only"
    if recovered == base:
        return "current_only"
    return "diverged"


def compare(root_value, registry, recovered_root, manifest_path, base_root=None):
    root, recovery = map(workspace_root, (root_value, recovered_root))
    reference = workspace_root(base_root) if base_root else None
    boundaries = [root, recovery] + ([reference] if reference else [])
    require(not any(a.is_relative_to(b) or b.is_relative_to(a) for a, b in combinations(boundaries, 2)),
            "workspace_recovery_and_reference_roots_must_be_disjoint")
    source, selection, manifest_pin = read_manifest(Path(manifest_path))
    owners = {record["id"]: record["path"] for record in load_registry(root, registry)}
    states, errors, rows = {}, {}, []
    for entry in selection:
        name = entry["owner_id"]
        row = {key: entry[key] for key in ("recovered_path", "owner_id", "owner_path", "base")}
        try:
            require(name is None or name in owners, "owner_not_registered")
            repo = None
            if name is not None:
                repo = confined(root, owners[name])
                if name not in states and name not in errors:
                    try:
                        validate_repository(root, repo)
                        states[name] = git(repo, "rev-parse", "--verify", "HEAD", optional=True)
                    except (InventoryError, OSError, subprocess.SubprocessError):
                        errors[name] = "owner_git_unavailable"
                require(name not in errors, "owner_git_unavailable")
            row["status"] = compare_candidate(entry, recovery, repo, states.get(name), reference, row)
        except ComparisonError as error:
            row.update(status="unavailable", reason=str(error))
        except (InventoryError, OSError, subprocess.SubprocessError):
            row.update(status="unavailable", reason="file_or_git_read_refused")
        rows.append(row)
    for owner, original in states.items():
        try:
            current = git(confined(root, owners[owner]), "rev-parse", "--verify", "HEAD", optional=True)
        except (InventoryError, OSError, subprocess.SubprocessError):
            current = "unavailable"
        if original != current:
            for row in rows:
                if row["owner_id"] == owner:
                    row.update(status="unavailable", reason="owner_head_changed_during_comparison")
    summary = dict(sorted(Counter(row["status"] for row in rows).items()))
    return {"schema_version": 1, "acquisition_id": source, "manifest_sha256": manifest_pin,
            "comparison_complete": not any(name in UNRESOLVED for name in summary),
            "summary": summary, "entries": rows, "applied_changes": 0}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="Current RESEARCH workspace")
    parser.add_argument("--registry", default="research-workspace.json", help="Registry relative to current root")
    parser.add_argument("--recovered-root", required=True, help="Separate recovered-file directory")
    parser.add_argument("--manifest", type=Path, required=True, help="Explicit recovery file map")
    parser.add_argument("--base-root", help="Separate preserved reference export for reference-file bases")
    args = parser.parse_args(argv)
    try:
        report = compare(args.root, args.registry, args.recovered_root, args.manifest, args.base_root)
    except (OSError, ValueError) as error:
        detail = str(error) if isinstance(error, (ComparisonError, InventoryError)) else "unreadable_or_invalid_input"
        print(json.dumps({"valid": False, "error": detail}, sort_keys=True))
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["comparison_complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
