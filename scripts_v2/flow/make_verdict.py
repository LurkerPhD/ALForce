"""Run a command and record its verdict as an artifact.

Every test kind's outcome becomes a build output, so the flow never has to
re-judge a test whose inputs did not change: Ninja skips the edge and the
driver reads the verdict written last time.

Exits 0 whatever the command did — a failing assertion is a *verdict*, not a
build error, and making the edge fail would stop the build before the other
tests' verdicts were produced.

usage: make_verdict.py <verdict-out> <timeout-seconds> -- <cmd> [args...]
"""
import pathlib
import subprocess
import sys

out = pathlib.Path(sys.argv[1])
timeout = float(sys.argv[2])
cmd = sys.argv[sys.argv.index('--') + 1:]
try:
    r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    verdict = 'PASS' if r.returncode == 0 else 'FAIL'
except subprocess.TimeoutExpired:
    verdict = 'TIMEOUT'
out.write_text(verdict)
