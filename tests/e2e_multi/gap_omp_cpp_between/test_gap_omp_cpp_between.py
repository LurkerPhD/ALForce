"""OpenMP directive with a CPP directive between the sentinel and its loop."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

# ── placement: a cpp directive between the directive and its statement ──

#: LAPACK's `dsytrd_sb2st.F` writes an OpenMP region as
#:
#:     #if defined(_OPENMP)
#:     !$OMP PARALLEL ...
#:     !$OMP MASTER
#:     #endif
#:           DO 120 ...
#:
#: so a cpp directive sits between the sentinelled directive and the
#: statement it applies to.  A pending pragma must pass THROUGH the cpp
#: directive: treating `#endif` as the statement a directive applies to
#: parked the pragmas before the loop's own hoisted terminal-bound
#: declaration, and `-fopenmp` then rejected them —
#: `error: '_do_end_10' was not declared in this scope` (the pragma had
#: attached to a declaration, not a loop).
_GUARDED_REGION_FIXED = """      SUBROUTINE SB(N)
      INTEGER N, I, S
      S = 0
#if defined(_OPENMP)
!$OMP PARALLEL
!$OMP MASTER
#endif
      DO 10 I = 1, N
      S = S + I
   10 CONTINUE
#if defined(_OPENMP)
!$OMP END MASTER
!$OMP END PARALLEL
#endif
      WRITE (6, *) S
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 900)
    return subprocess.run(cmd, **kw)


def test_a_cpp_directive_between_the_directive_and_its_loop(tmp_path):
    src = tmp_path / "src" / "SRC"
    src.mkdir(parents=True)
    (src / "sb.F").write_text(_GUARDED_REGION_FIXED)
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(tmp_path / "src"), "-o", str(out)])
    cpp = list(out.glob("**/sb.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-400:])
    text = cpp[0].read_text()

    lines = text.splitlines()
    pragma = [i for i, ln in enumerate(lines) if ln.startswith("#pragma omp")]
    assert pragma, f"no pragma emitted:\n{text}"

    # The pragmas form ONE run whose last line sits directly on the loop:
    # the statement a directive applies to may emit declarations of its own,
    # and a pragma attached to one of those is what -fopenmp rejects
    # (`error: '_do_end_10' was not declared in this scope`).
    run_end = pragma[0]
    while run_end + 1 in pragma:
        run_end += 1
    # Nothing but pragmas between the first and the last of the run.
    assert len(pragma) == run_end - pragma[0] + 1, (
        f"the pragma run is split: {pragma}\n{text}")
    assert lines[run_end + 1].lstrip().startswith("for ("), (
        f"the pragma run ends at line {run_end + 1}, not on the loop:\n"
        + "\n".join(lines[max(0, pragma[0] - 1):run_end + 4]))

    # ...and the whole thing must compile with the flag, which is the defect
    # as the compiler saw it.
    cc = _run(["g++", "-std=c++17", "-fopenmp", "-fsyntax-only",
               "-I", str(out), "-I", str(ROOT / "src" / "alforce"), str(cpp[0])])
    assert cc.returncode == 0, cc.stderr[-1500:]

    # And without it, which is what makes the pragma harmless when the corpus
    # needs no OpenMP at all.
    cc = _run(["g++", "-std=c++17", "-fsyntax-only",
               "-I", str(out), "-I", str(ROOT / "src" / "alforce"), str(cpp[0])])
    assert cc.returncode == 0, cc.stderr[-1500:]
