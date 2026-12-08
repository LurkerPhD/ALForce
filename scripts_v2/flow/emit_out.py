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

WHY THE EXIT STATUS IS RECORDED.  Fortran fixes the process exit status of a
program only by recommendation, and only in the aggregate: F2018 11.4 makes an
integer stop-code the recommended status, character/absent stop-codes and
end-program the recommended zero, and ERROR STOP (with every other error
termination, 5.3.3) a "processor-dependent nonzero value".  Two conforming
processors therefore disagree on the number, and the repository measures it --
an unterminated list-directed READ exits 2 under gfortran and 24 under ifort.
When a test's source declares no ``F2C_EXPECT_EXIT``, what the C++ side must
reproduce is therefore the reference compiler's answer *in this build*, and
this file is where that build's answer is captured.  ``ok <status>`` carries
it to ``verify.py``; a negative status (a signal death) is recorded as-is and
is not adopted as an expectation there, because a crash is never something to
compare against.

usage: emit_out.py <exe> <capture-out> <status-out>
"""
import os
import pathlib
import signal
import subprocess
import sys

# The run directory a test's two halves get: emptied and restocked the same
# way, so the reference and the C++ side see the same read-only inputs and
# neither sees the other's artifacts.  One helper, because getting it wrong in
# either place produced a different class of red (`f90_open_pad` lost the
# sample it reads; the unit-5 cases lost the build-root-relative `data/`).
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'util'))
from f2c_diff import isolated_run_dir                    # noqa: E402

# The same bound ``run_exe`` gives the C++ side: both halves of one e2e test
# get the same amount of time to produce their record.
TIMEOUT = 60

exe = sys.argv[1]
out, status = pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
env = {**os.environ}
ivar = '/opt/intel/oneapi/setvars.sh'
if env.get('SETVARS_COMPLETED') != '1' and os.path.isfile(ivar):
    _r = subprocess.run(f"bash -c 'source {ivar} 2>/dev/null && env'",
                        shell=True, capture_output=True, text=True)
    for line in _r.stdout.splitlines():
        if '=' in line:
            k, v = line.split('=', 1)
            env[k] = v
out.parent.mkdir(parents=True, exist_ok=True)
# Run the reference in a directory of its OWN, never in the build root.
#
# Every test used to inherit the build root as its cwd, so the files one
# program created were visible to every other program of the same
# configuration — including the C++ side of the same test.  That is not a
# hypothetical: gfortran CREATES `fort.12` when a READ touches an unconnected
# unit (measured: a program with `read(12,...)` leaves fort.12 behind), so the
# gfortran reference's own run turned a "unit not connected" case into a
# "unit connected to an empty file" case for whatever ran next.  The result
# depended on execution order, which is not reproducible.
#
# The reference gets `ref/` under its capture directory and the C++ side gets
# `cpp/` (see verify.py), so neither can see the other's artifacts and no
# earlier test can see either's.
_ref_cwd = pathlib.Path(isolated_run_dir(str(exe)))
# The helper anchors on the EXECUTABLE, which is where `gen/<test>/` is; the
# capture directory is that same directory, so nothing else changes.
# Its own session, so a timed-out program can be stopped TOGETHER WITH whatever
# it started: killing the direct child alone would leave a forked grandchild
# running (the wedge this replaces orphaned the programs themselves).
p = subprocess.Popen([exe], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     stdin=subprocess.DEVNULL, env=env, start_new_session=True,
                     cwd=str(_ref_cwd))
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
status.write_text(f"ok {p.returncode}\n")
