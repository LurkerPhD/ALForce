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
log_path = out.with_name('verdict.log')
try:
    r = subprocess.run(cmd, capture_output=True, text=True,
                       errors='replace', timeout=timeout)
    if r.returncode == 0:
        verdict = 'PASS'
        if log_path.exists():
            log_path.unlink(missing_ok=True)
    else:
        verdict = 'FAIL'
        combined = (r.stdout or '') + (r.stderr or '')
        log_path.write_text(combined[-8192:], encoding='utf-8')
except subprocess.TimeoutExpired as exc:
    verdict = 'TIMEOUT'
    out_b = exc.stdout or b''
    err_b = exc.stderr or b''
    out_s = out_b.decode('utf-8', 'replace') if isinstance(out_b, bytes) else out_b
    err_s = err_b.decode('utf-8', 'replace') if isinstance(err_b, bytes) else err_b
    log_path.write_text((out_s + err_s)[-8192:], encoding='utf-8')
out.write_text(verdict)
