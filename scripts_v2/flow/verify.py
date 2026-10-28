"""Run the C++ exe, compare stdout to the golden ref.txt, write verdict.txt.

Two things are reused, not re-implemented, because each is an authority:

  * ``alcorpora.verify.compare.lockstep`` — the line-by-line comparison with
    fuzzy numeric matching, with the same parameters ``f2c_diff.py`` uses.
  * ``f2c_diff.run_exe`` / ``read_expected_exit`` — the exit-status contract
    (a signal death is a failure whatever the marker says; a declared
    ``F2C_EXPECT_EXIT`` compares zero/non-zero) and the Intel runtime
    environment an ifort-linked binary needs to start at all.

The golden is the reference THIS build just ran (``gen/<t>/ref.txt``), not the
checked-in cache, so a stale cache can never mask a reference that changed.

The reference's own outcome (``<ref-status>``) is read FIRST, because there are
cases with no golden to compare against: a reference that timed out was never
captured (see ``emit_out.py``).  Judging the C++ side anyway would report the
capture's failure as the C++ side's DIFF against an absent — or worse, a stale
— golden.

usage: verify.py <test-name> <cpp-exe> <ref.txt> <verdict-out> <ref-status>
"""
import os
import pathlib
import shutil
import sys

_here = pathlib.Path(__file__).resolve()
sys.path.insert(0, str(_here.parents[2] / 'ALCorpora'))
sys.path.insert(0, str(_here.parents[1] / 'util'))
from alcorpora.verify.compare import lockstep            # noqa: E402
from f2c_diff import declared_exit, run_exe              # noqa: E402

name, cpp = sys.argv[1], sys.argv[2]
ref, verdict, ref_status = (pathlib.Path(sys.argv[3]), pathlib.Path(sys.argv[4]),
                            pathlib.Path(sys.argv[5]))

# The record is REQUIRED as much as the golden is: reading it is what makes its
# absence a failed step (the exception stops the build edge) rather than a PASS.
_record = ref_status.read_text().split()
if _record and _record[0] == "TIMEOUT":
    verdict.parent.mkdir(parents=True, exist_ok=True)
    verdict.write_text("TIMEOUT\n")
    print(f"  {name}: the reference timed out — no golden was captured",
          file=sys.stderr)
    raise SystemExit(0)

# WHAT THE C++ EXIT IS COMPARED AGAINST.  The test's own declaration wins;
# failing that, a clean exit is the expectation.  The reference compiler's
# outcome is a THRESHOLD only when it is 0: Fortran leaves the value to the
# processor (F2018 5.3.3, 11.4), so a reference that declares nothing and
# exits 0 keeps the old rule exactly.  A reference that FAILED its own
# assertion does not transfer that failure — it says which implementation is
# suspect, and the C++ side, which ran the same assertions, is the one that
# gets the benefit of the doubt (measured: gap_dg_minval_parameter_1 asserts
# the standard's CHARACTER identity for an all-false mask, gfortran and the
# C++ both answer it, ifort's reference exits 17).  A signal death is not
# adopted either: that is a crash, not a verdict.
_expect = declared_exit(name)
if _expect is None:
    _expect = 0
_ref_exit = int(_record[1]) if len(_record) > 1 else 0
_ref_failed = _ref_exit > 0 and _expect == 0

# Run the C++ side in a directory of its OWN, never in the build root and
# never in the reference's.  Both halves of a test used to share the build
# root as cwd, so a file one created was visible to the other -- and to every
# other test of the same configuration.  gfortran CREATES `fort.12` when a
# READ touches an unconnected unit (measured), so the reference's own run
# could flip the very case the test is about.  See emit_out.py's `ref/`.
#
# Anchored on the EXECUTABLE's own directory, not on `verdict.parent`: the
# paths here arrive from ninja as given on the command line, which for this
# edge is relative (`gen/<t>/verdict.txt`), so a relative anchor put cpp/
# under whatever directory ninja was started in -- and the emptied directory
# never matched the one the run used.  f2c_diff._isolated anchors the same
# way, so the two agree on one directory per harness.
#
# The name carries a `.cwd_` prefix because a test may place its executable in
# the same parent under a plain name: `test_verify_compares_exit_to_the_
# reference` builds one called `cpp`, and a directory of that name made the
# clean-up delete the program it was about to run.
_cpp_cwd = pathlib.Path(os.path.abspath(cpp)).parent / ".cwd_cpp"
shutil.rmtree(_cpp_cwd, ignore_errors=True)
_cpp_cwd.mkdir(parents=True, exist_ok=True)

ok, out = run_exe(cpp, expect=_expect, reference_failed=_ref_failed,
                  cwd=str(_cpp_cwd))
if not ok:
    # A crash or a wrong exit status: out is the failure detail.
    verdict.parent.mkdir(parents=True, exist_ok=True)
    verdict.write_text("DIFF\n")
    print(f"  {name}: {out}", file=sys.stderr)
    raise SystemExit(0)

base = ref.read_bytes().decode('utf-8', errors='replace')
diffs = lockstep(out, base, drop=(), rtol=0.05, max_diffs=20)
verdict.parent.mkdir(parents=True, exist_ok=True)
verdict.write_text("PASS\n" if not diffs else "DIFF\n")
for ln, g, b in diffs[:5]:
    print(f"  L{ln}: gen={g!r} ref={b!r}", file=sys.stderr)
