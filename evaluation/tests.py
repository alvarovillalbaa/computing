"""Run inventory, transfer, recovery and archived-verifier checks in temporary fixtures."""
from pathlib import Path
import subprocess
import sys

subprocess.run([sys.executable, "-E", "-S", "-B", "-m", "unittest", "discover", "-s", "tests/unit"],
               cwd=Path(__file__).resolve().parents[1], check=True, timeout=240)
