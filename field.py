"""Offline field coordinator. Only execute reviewed sibling checkouts."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def checked(root, path):
    if not path or "\\" in path or Path(path).is_absolute() or any(
        p in {"", ".", "..", ".git"} for p in path.split("/")
    ):
        raise ValueError(f"invalid relative path {path!r}")
    item = root / path
    if item.resolve() != item or not item.is_relative_to(root):
        raise ValueError(f"unconfined path {path!r}")
    return item


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect(project):
    slug = project["repository"]
    if "/" in slug:
        raise ValueError("expected sibling repository")
    folder = checked(HERE.parent, slug)
    if not folder.is_dir() or not (folder / ".git").exists():
        return folder, {"location": "missing", "errors": [slug]}
    if not project["artifacts"]:
        raise ValueError("empty artifact set")
    head = subprocess.run(["git", "--no-optional-locks", "-C", str(folder), "rev-parse", "HEAD"],
                          capture_output=True, text=True, timeout=15)
    changes = ["Git HEAD"] if head.returncode else []
    for path, expected in project["artifacts"].items():
        target = checked(folder, path)
        if not target.is_file() or digest(target) != expected:
            changes.append(path)
    return folder, {"head": head.stdout.strip() if not head.returncode else None,
                    "pinned_commit": project["commit"], "errors": changes,
                    "pinned_checkout": head.stdout.strip() == project["commit"]}


def replay(folder, check):
    path = checked(folder, check["script"])
    command = [sys.executable, "-E", "-S", "-B", path.name] + check["args"]
    if check["args"] not in ([], ["--verify"]) or path.suffix != ".py":
        raise ValueError("unsupported replay")
    result = subprocess.run(command, cwd=path.parent, text=True, capture_output=True, timeout=900)
    if result.returncode:
        raise RuntimeError(f"{path.name} failed\n{result.stderr[-1400:]}")


def verify_evaluation(check):
    if check["script"] not in check["artifacts"]:
        raise ValueError("unbound evaluation script")
    for path, expected in check["artifacts"].items():
        target = checked(HERE, path)
        if not target.is_file() or digest(target) != expected:
            raise ValueError(f"missing or changed evaluation artifact: {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["inventory", "verify", "replay", "run", "synthesis"])
    parser.add_argument("project", nargs="?", help="component repository name")
    parser.add_argument("--strict", action="store_true", help="also require each exact Git HEAD")
    args = parser.parse_args()
    manifest = json.loads((HERE / "research-workspace.json").read_bytes())
    if args.mode == "synthesis":
        print((HERE / "docs/findings.md").read_text())
        return 0
    selected = [p for p in manifest["projects"] if args.project in (p["repository"], None)]
    if not selected:
        parser.error("unregistered component")
    report, failures = {}, 0
    for component in selected:
        name = component["repository"]
        try:
            folder, status = inspect(component)
            report[name] = status
            status["replays"] = 0
            if status["errors"] or args.strict and not status["pinned_checkout"]:
                failures += 1
                continue
            if args.mode in ("run", "replay"):
                for check in component["checks"]:
                    if check["script"] not in component["artifacts"]:
                        raise ValueError("unbound script")
                    replay(folder, check)
                    status["replays"] += 1
                if inspect(component)[1]["errors"]:
                    raise ValueError("artifact changed during replay")
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            report[name] = {"failure": str(error)}
            failures += 1
    if not args.project and args.mode in ("verify", "run", "replay"):
        for check in manifest["evaluation"]:
            status = report[check["script"]] = {"replays": 0}
            try:
                verify_evaluation(check)
                if not failures and args.mode in ("run", "replay"):
                    replay(HERE, check)
                    verify_evaluation(check)
                    status["replays"] = 1
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                status["failure"] = str(error)
                failures += 1
    print(json.dumps(report, indent=2))
    return int(bool(failures) and args.mode != "inventory")


if __name__ == "__main__":
    sys.exit(main())
