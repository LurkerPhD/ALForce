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
import pathlib
import sys

_here = pathlib.Path(__file__).resolve()
sys.path.insert(0, str(_here.parents[2] / 'ALCorpora'))
sys.path.insert(0, str(_here.parents[1] / 'util'))
from alcorpora.verify.compare import lockstep            # noqa: E402
from f2c_diff import read_expected_exit, run_exe         # noqa: E402

name, cpp = sys.argv[1], sys.argv[2]
ref, verdict, ref_status = (pathlib.Path(sys.argv[3]), pathlib.Path(sys.argv[4]),
                            pathlib.Path(sys.argv[5]))

# The record is REQUIRED as much as the golden is: reading it is what makes its
# absence a failed step (the exception stops the build edge) rather than a PASS.
if ref_status.read_text().strip() == "TIMEOUT":
    verdict.parent.mkdir(parents=True, exist_ok=True)
    verdict.write_text("TIMEOUT\n")
    print(f"  {name}: the reference timed out — no golden was captured",
          file=sys.stderr)
    raise SystemExit(0)

ok, out = run_exe(cpp, expect=read_expected_exit(name))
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
