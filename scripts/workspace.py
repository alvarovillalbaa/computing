"""Read-only, standard-library inventory of explicitly registered local repositories."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from urllib.parse import urlsplit


class InventoryError(ValueError):
    """Invalid input or a path outside the selected workspace boundary."""


def workspace_root(value):
    candidate = Path(value).absolute()
    if not candidate.is_dir() or candidate.resolve() != candidate:
        raise InventoryError("root_must_be_an_existing_directory_without_symlinks")
    return candidate


def confined(root, value):
    if not isinstance(value, str) or not value or "\\" in value:
        raise InventoryError("invalid_relative_path")
    relative = PurePosixPath(value)
    if relative.is_absolute() or any(p in (".", "..", "") for p in value.split("/")):
        raise InventoryError("path_must_be_relative_without_traversal")
    candidate = root
    for part in relative.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise InventoryError("symlink_path_rejected")
    if not candidate.resolve().is_relative_to(root):
        raise InventoryError("path_escapes_root")
    return candidate


def load_registry(root, relative):
    path = confined(root, relative)
    if path.stat().st_size > 1024 * 1024:
        raise InventoryError("registry_exceeds_one_MiB")
    registry = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(registry, dict) or registry.get("schema_version") not in (1, 2):
        raise InventoryError("unsupported_registry_version")
    entries = registry.get("repositories")
    if not isinstance(entries, list) or not entries:
        raise InventoryError("registry_requires_repositories")
    paths, identifiers = set(), set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise InventoryError("invalid_repository_entry")
        name, identifier = entry.get("path"), entry.get("id")
        confined(root, name)
        if len(name.split("/")) != registry["schema_version"] or not isinstance(identifier, str) or not identifier:
            raise InventoryError("repository_requires_schema_path_depth_and_id")
        if name.casefold() in paths or identifier in identifiers:
            raise InventoryError("duplicate_repository_path_or_id")
        if entry.get("category") not in ("research", "legacy"):
            raise InventoryError("unknown_repository_category")
        evidence = entry.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise InventoryError("repository_requires_evidence_paths")
        for item in evidence:
            confined(root / name, item)
        paths.add(name.casefold())
        identifiers.add(identifier)
    return entries


def sanitized_remote(value):
    """Retain network host/path; remove credentials, query, fragment and local paths."""
    if re.match(r"^[^/@:]+@[^/:]+:[^/].*", value):
        value = "ssh://" + value.replace(":", "/", 1)
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("https", "http", "ssh", "git") or not parsed.hostname:
            return "local-or-unsupported-remote-redacted"
        host = parsed.hostname
        if ":" in host:
            host = "[" + host + "]"
        if parsed.port:
            host += ":" + str(parsed.port)
        return parsed.scheme + "://" + host + parsed.path
    except ValueError:
        return "invalid-remote-redacted"


def git_invocation(repo, *arguments):
    # Discard inherited repository/config overrides and disable fsmonitor execution.
    environment = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    environment.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1",
                       GIT_NO_REPLACE_OBJECTS="1",
                       GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    return ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(repo), *arguments], environment


def git(repo, *arguments, optional=False, binary=False):
    command, environment = git_invocation(repo, *arguments)
    result = subprocess.run(
        command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env=environment, timeout=20,
        check=False,
    )
    if result.returncode:
        if optional:
            return None
        raise InventoryError("git_command_failed")
    return result.stdout if binary else result.stdout.decode("utf-8", errors="replace").rstrip("\n")


def metadata_directory(root, candidate):
    normalized = Path(os.path.abspath(candidate))
    if candidate.resolve() != normalized or not normalized.is_relative_to(root):
        raise InventoryError("git_metadata_outside_root_or_symlink")
    if not normalized.is_dir():
        raise InventoryError("git_metadata_directory_missing")
    count = 0

    def unreadable(_error):
        raise InventoryError("git_metadata_unreadable")

    for directory, folders, files in os.walk(normalized, followlinks=False, onerror=unreadable):
        for name in folders + files:
            count += 1
            if count > 100000:
                raise InventoryError("git_metadata_scan_limit_exceeded")
            if (Path(directory) / name).is_symlink():
                raise InventoryError("symlink_git_metadata_rejected")
            if name.endswith(".promisor"):
                raise InventoryError("partial_clone_metadata_rejected")
    return normalized


def check_metadata_configuration(metadata):
    for name in ("config", "config.worktree"):
        path = metadata / name
        if path.exists():
            if path.stat().st_size > 1024 * 1024:
                raise InventoryError("git_config_exceeds_one_MiB")
            contents = path.read_text(encoding="utf-8").replace("\\\n", "")
            if re.search(r"^\s*\[\s*include", contents, flags=re.I | re.M):
                raise InventoryError("git_config_include_rejected")
            if re.search(r"^\s*(?:promisor|partialclone)\s*=", contents, flags=re.I | re.M):
                raise InventoryError("partial_clone_metadata_rejected")
    for name in ("alternates", "http-alternates"):
        path = metadata / "objects" / "info" / name
        if path.exists() and path.stat().st_size:
            raise InventoryError("alternate_object_store_rejected")


def validate_repository(root, repo):
    marker = repo / ".git"
    if marker.is_symlink():
        raise InventoryError("symlink_git_metadata_rejected")
    if not marker.exists():
        raise InventoryError("not_a_working_repository")
    # Resolve and check metadata before Git can follow a common store or config include.
    metadata = marker
    if marker.is_file():
        if marker.stat().st_size > 4096:
            raise InventoryError("invalid_git_metadata")
        contents = marker.read_text(encoding="utf-8").strip()
        if not contents.startswith("gitdir: "):
            raise InventoryError("invalid_git_metadata")
        metadata = repo / contents[8:]
    metadata = metadata_directory(root, metadata)
    check_metadata_configuration(metadata)
    common_pointer = metadata / "commondir"
    if common_pointer.exists():
        if common_pointer.stat().st_size > 4096:
            raise InventoryError("invalid_git_common_directory")
        common = metadata_directory(root, metadata / common_pointer.read_text(encoding="utf-8").strip())
        check_metadata_configuration(common)
    if Path(git(repo, "rev-parse", "--show-toplevel")).resolve() != repo:
        raise InventoryError("repository_root_mismatch")


def repository_state(root, repo):
    validate_repository(root, repo)
    remotes = []
    for name in git(repo, "remote").splitlines():
        configured = git(repo, "config", "--get-all", "remote." + name + ".url",
                         optional=True)
        remotes.append({"name": name, "urls": [sanitized_remote(url) for url in
                                               (configured or "").splitlines()]})
    status = git(repo, "status", "--porcelain=v1", "--untracked-files=all",
                 "--ignore-submodules=all", "--no-renames")
    return {
        "head": git(repo, "rev-parse", "--verify", "HEAD", optional=True),
        "tree": git(repo, "rev-parse", "--verify", "HEAD^{tree}", optional=True),
        "branch": git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", optional=True),
        "dirty": bool(status), "status": status.splitlines(), "remotes": remotes,
    }


def inventory(root_value, registry_relative):
    root = workspace_root(root_value)
    entries = load_registry(root, registry_relative)
    report = {"schema_version": 1, "observed_at": datetime.now(timezone.utc).isoformat(),
              "registry": registry_relative, "repositories": [],
              "missing_repositories": [], "extra_repositories": [], "rejected_paths": []}
    expected = {entry["path"] for entry in entries}
    parents = {Path(name).parent for name in expected}
    if parents != {Path(".")}:
        report["schema_version"] = 2
    for parent in sorted(parents):
        # AI is shared with the separately managed Lab ecosystem.
        if parent == Path("AI") or not (root / parent).is_dir():
            continue
        for child in sorted((root / parent).iterdir()):
            relative = child.relative_to(root).as_posix()
            if child.is_symlink():
                report["rejected_paths"].append(relative)
            elif child.is_dir() and (child / ".git").exists() and relative not in expected:
                report["extra_repositories"].append(relative)
    for entry in entries:
        name = entry["path"]
        item = {key: entry[key] for key in ("id", "path", "category")}
        repo = confined(root, name)
        if not repo.exists():
            item["error"] = "repository_missing"
            report["missing_repositories"].append(name)
        else:
            try:
                item["git"] = repository_state(root, repo)
                item["missing_evidence"] = [path for path in entry["evidence"]
                                            if not confined(repo, path).is_file()]
            except (InventoryError, OSError, subprocess.SubprocessError) as error:
                item["error"] = str(error) if isinstance(error, InventoryError) else "git_read_failed"
        report["repositories"].append(item)
    report["consistent"] = not (
        report["missing_repositories"] or report["extra_repositories"] or
        report["rejected_paths"] or any(item.get("error") or item.get("missing_evidence")
                                        for item in report["repositories"])
    )
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["inventory"])
    parser.add_argument("--root", required=True, help="Explicit existing workspace root")
    parser.add_argument("--registry", required=True, help="Registry path relative to root")
    arguments = parser.parse_args(argv)
    try:
        report = inventory(arguments.root, arguments.registry)
    except (InventoryError, OSError, ValueError) as error:
        message = str(error) if isinstance(error, InventoryError) else "registry_unreadable_or_invalid"
        print(json.dumps({"valid": False, "error": message}, sort_keys=True))
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["consistent"] else 1


if __name__ == "__main__":
    sys.exit(main())
