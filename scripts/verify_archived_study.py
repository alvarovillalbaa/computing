"""Replay a registered legacy study verifier without updating its receipt."""

import argparse
from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import runpy
import sys
from unittest.mock import patch


EXPORT_HASHES = {"EN-04": "tracked_source_hashes", "EN-05": "source_file_sha256"}
LEGACY_ENTRY = "scripts/verify.py"
RECEIPT_DIRECTORY = "docs/results/2026/11-04"
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
MUTATIONS = {
    "os.chmod", "os.chown", "os.link", "os.mkdir", "os.remove", "os.rename",
    "os.rmdir", "os.symlink", "os.truncate", "os.utime", "os.setxattr",
    "os.removexattr", "os.fork", "os.forkpty", "os.posix_spawn", "os.exec",
    "os.system", "subprocess.Popen", "ctypes.dlopen", "ctypes.dlsym",
}


def refuse_side_effects(event, args):
    if event == "open" and args[2] & WRITE_FLAGS:
        raise PermissionError("archived verification refused writable open")
    if event in MUTATIONS or event.startswith("socket."):
        raise PermissionError(f"archived verification refused {event}")


def demand_receipt(check, archive):
    captured = []

    def collect(path, value):
        if path != archive or captured:
            raise ValueError("unexpected legacy receipt write")
        captured.append(value)

    # The archived EN-05 check computes its result before calling this writer.
    # Redirect the writer to memory and let the calculation run as saved.
    with patch.dict(check.__globals__, {"write_json": collect}), redirect_stdout(io.StringIO()):
        check()
    if len(captured) != 1:
        raise ValueError("legacy verifier emitted no receipt")
    return captured[0]


def verify(root, project):
    if not __debug__:
        raise ValueError("archived verification requires enabled assertions")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from workspace import confined, load_registry

    entries = load_registry(root, "research-workspace.json")
    owner_name = next((entry["path"] for entry in entries if entry["id"] == project), None)
    if owner_name is None:
        raise ValueError(f"{project} is missing from the workspace registry")
    owner = confined(root, owner_name)
    script = confined(owner, LEGACY_ENTRY)
    export = json.loads(confined(owner, f"{RECEIPT_DIRECTORY}/source-export.json").read_bytes())
    expected = export[EXPORT_HASHES[project]][LEGACY_ENTRY]
    script_hash = sha256(script.read_bytes()).hexdigest()
    if script_hash != expected:
        raise ValueError("legacy verifier differs from the archived source export")
    archive = confined(owner, f"{RECEIPT_DIRECTORY}/verification.json")
    archive_hash = sha256(archive.read_bytes()).hexdigest()
    sys.path[:0] = [str(confined(owner, name)) for name in ("src", "scripts")]
    sys.addaudithook(refuse_side_effects)
    namespace = runpy.run_path(str(script), run_name="archived_study_verifier")
    result = namespace["verify"]() if project == "EN-04" else demand_receipt(namespace["check"], archive)
    if sha256(archive.read_bytes()).hexdigest() != archive_hash:
        raise ValueError("archived receipt changed while verification was running")
    return {"project": project, "verifier_sha256": script_hash, "archive_sha256": archive_hash,
            "verification": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Research workspace root")
    parser.add_argument("project", choices=EXPORT_HASHES)
    args = parser.parse_args()
    try:
        result = verify(args.root.absolute(), args.project)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
