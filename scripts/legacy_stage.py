"""Rebuild a frozen, flat, two-owner input layout from a reviewed receipt."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from workspace import confined, load_registry, workspace_root


@contextmanager
def stage(root, receipt, owners):
    """Provide private copies. A child process cannot write back via hard links."""
    registry = load_registry(root, "research-workspace.json")
    paths = {Path(e["path"]).name: e["path"] for e in registry}
    if len(paths) != len(registry):
        raise ValueError("ambiguous owner")
    files = receipt["files_sha256"]
    if not files or len(files) > 10000:
        raise ValueError("invalid input count")
    seen = set()
    with TemporaryDirectory(prefix="flat-evidence-") as directory:
        dest = Path(directory).resolve()
        total = 0
        for key, expected in files.items():
            name, sep, subpath = key.partition("/")
            if not sep or name not in owners or name not in paths or ".git" in key.lower().split("/"):
                raise ValueError(f"unapproved source {key}")
            seen.add(name)
            source = confined(root, paths[name] + "/" + subpath)
            target = confined(dest, key)
            if not source.is_file():
                raise ValueError(f"missing input {key}")
            total += source.stat().st_size
            if total > 80 * 1024**2:
                raise ValueError("event mission exceeds its bound")
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open("rb") as stream, target.open("xb") as out:
                shutil.copyfileobj(stream, out)
            with target.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise ValueError(f"input changed {key}")
            target.chmod(0o400)
        if seen != owners:
            raise ValueError("incomplete owner set")
        yield dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--receipt-sha256", required=True)
    args = parser.parse_args()
    root = workspace_root(args.root)
    source = confined(root, "AEROSPACE/civilian-air-taxi/docs/results/2026/12-03/"
                      "cell-trace-event-mission-verification.json")
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != args.receipt_sha256:
        parser.error("unrecognized receipt")
    receipt = json.loads(data)
    with stage(root, receipt, {"civilian-air-taxi", "storage-density"}) as export:
        result = subprocess.run([
            "python3.12", "-E", "-S", "-B", "civilian-air-taxi/tools/verify_event_mission_export.py",
            "--freeze-sha256", receipt["freeze_sha256"], "--study-sha256", receipt["study_sha256"],
            "--replay-python", "python3.11", "--audit-python", "python3.12",
        ], check=True, cwd=export, capture_output=False, stdout=subprocess.PIPE, timeout=700)
        audit = json.loads(result.stdout)
        for key in ("status", "byte_identical_replay", "files_sha256", "study_sha256", "freeze_sha256"):
            if audit[key] != receipt[key]:
                raise ValueError(f"receipt mismatch {key}")
    print(json.dumps({"status": audit["status"], "study_sha256": audit["study_sha256"],
                      "files": len(audit["files_sha256"]), "removed": not export.exists()}))


if __name__ == "__main__":
    main()
