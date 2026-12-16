"""Shared helpers: run a bundled script the way a developer would, from any directory."""
import subprocess
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
CANARY = "CANARY-SECRET-DO-NOT-PRINT"


def run(script, *args, stdin=None):
    """Return (exit status, stdout, stderr) of skills/<script>."""
    done = subprocess.run([sys.executable, str(PLUGIN / "skills" / script), *map(str, args)],
                          input=stdin, capture_output=True, text=True, timeout=30)
    return done.returncode, done.stdout, done.stderr
