"""Run an executable, capture stdout (bytes) to a file. (forward flow: golden)

The run is BOUNDED (``TIMEOUT`` seconds), and its outcome is recorded next to
the capture.  Without the bound a reference that hangs blocks this build step
FOREVER — and nothing else can stop it, because the golden is produced at BUILD
time, where no ctest ``TIMEOUT`` reaches.  Measured: two references that never
exit (`gap_dg_do_1` spinning, `gap_dg_whole_file_4` parked in ``pause``) left
``emit_out.py`` alive for hours and wedged a 1310-case run at 320 verdicts.

A reference that timed out is a BROKEN REFERENCE, not a golden of empty output:
NO capture is written at all.  An empty ``ref.txt`` would silently make every
C++ comparison a DIFF, and a truncated one (a partial capture) would be worse;
writing nothing keeps the file's absence unambiguous — it means exactly "the
reference was never captured".  ``<status>`` carries the outcome to the verdict
step, which reads it BEFORE the golden.  Every other outcome keeps the old
behaviour exactly: stdout is written whatever it is, whatever status the
program ended with, and this step exits 0 — a reference outcome is a verdict,
not a build error (the rule ``make_verdict.py`` states for the same reason).

The Intel oneAPI environment is applied, for the same reason ``f2c_diff``
applies it: an ifort-linked executable cannot start without its runtime on
``LD_LIBRARY_PATH``, and an empty golden would make every test DIFF.

usage: emit_out.py <exe> <capture-out> <status-out>
"""
import os
import pathlib
import signal
import subprocess
import sys

# The same bound ``run_exe`` gives the C++ side: both halves of one e2e test
# get the same amount of time to produce their record.
TIMEOUT = 60

exe = sys.argv[1]
out, status = pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
env = {**os.environ}
ivar = '/opt/intel/oneapi/setvars.sh'
if os.path.isfile(ivar):
    _r = subprocess.run(f"bash -c 'source {ivar} 2>/dev/null && env'",
                        shell=True, capture_output=True, text=True)
    for line in _r.stdout.splitlines():
        if '=' in line:
            k, v = line.split('=', 1)
            env[k] = v
out.parent.mkdir(parents=True, exist_ok=True)
# Its own session, so a timed-out program can be stopped TOGETHER WITH whatever
# it started: killing the direct child alone would leave a forked grandchild
# running (the wedge this replaces orphaned the programs themselves).
p = subprocess.Popen([exe], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     stdin=subprocess.DEVNULL, env=env, start_new_session=True)
try:
    stdout, _ = p.communicate(timeout=TIMEOUT)
except subprocess.TimeoutExpired:
    try:
        os.killpg(os.getpgid(p.pid), signal.SIGKILL)
    except ProcessLookupError:  # it exited between the timeout and the kill
        pass
    p.wait()
    status.write_text("TIMEOUT\n")
    print(f"emit_out: reference TIMEOUT after {TIMEOUT}s: {exe}", file=sys.stderr)
    sys.exit(0)
out.write_bytes(stdout)
status.write_text("ok\n")
