"""A name must resolve in its OWN unit, even when another file has a same-named one.

Source: `benchmarks/lapack/BLAS/TESTING/`.  The four Level-1 BLAS test drivers
each define a unit called ``CHECK1``, and in two of them a local named ``SA`` is
an ARRAY while in the other two it is a SCALAR::

    sblat1.f   SUBROUTINE CHECK1(SFAC)   REAL SA(10)          <- array
    dblat1.f   SUBROUTINE CHECK1(SFAC)   REAL SA(10)          <- array
    cblat1.f   SUBROUTINE CHECK1(SFAC)   REAL SA              <- scalar
    zblat1.f   SUBROUTINE CHECK1(SFAC)   DOUBLE PRECISION SA  <- scalar

The ABI classifier resolves an actual argument's class with
``gs.get(name)`` and scopes it with ``gs.set_current_unit(hu.name.lower())``.
That scope key is the unit NAME alone, so all four ``check1`` units share one
scope dict — and the array declaration from ``sblat1``/``dblat1`` answers for
``cblat1``'s scalar::

    cblat1.cpp:356: error: request for member 'data' in 'sa', which is of
      non-class type 'f2c_r4' {aka 'float'}
        F2C_ABI_PROC(csscal)(&n, sa.data(), cx.data(), &incx);

``src/symbol_table.py: enter_scope`` merges same-named units deliberately, so
that a second registration cannot REPLACE the first unit's scope (MYSTRAN has
three same-named CONTAINS ``GET_MAX_MIN_ABS`` — in three DIFFERENT files — whose
host locals would otherwise vanish and be reported unresolved).  Its docstring
justifies the merge with "the same-named units never reference each other's
locals ... so accumulation is safe" — which this defect falsifies: the merge
shares one dict, so a lookup DOES reach across.

THE FIXTURE MUST HAVE TWO FILES.  This is the whole point: with one file there
is only one same-named unit, nothing merges, and every probe passes — the
single-file probe is what made this defect invisible while I looked straight at
it.  Two files, one unit name, and the scalar one must come out scalar.

Compilation is the assertion: the defect IS a compile error, and the two units
are independent procedures (no link relationship), so each generated unit is
checked with ``-fsyntax-only`` on its own.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# Same unit name in both files.  Only the declaration that matters differs:
# `sa` is an array here (mirroring sblat1/dblat1) ...
ARRAY_FILE = """\
      SUBROUTINE CHECK1(SFAC)
      REAL SFAC
      REAL SA(10), SX(8)
      INTEGER N, INCX
      N = 5
      INCX = 1
      SA(1) = 0.3E0
      CALL SSCAL(N,SA((INCX-1)*5+1),SX,INCX)
      END
"""

# ... and a SCALAR here (mirroring cblat1/zblat1).  `sa` must therefore be
# passed by address, not by data pointer.
SCALAR_FILE = """\
      SUBROUTINE CHECK1(SFAC)
      REAL SFAC
      REAL SA
      REAL SX(8)
      INTEGER N, INCX
      N = 5
      INCX = 1
      SA = 0.3E0
      CALL SSCAL(N,SA,SX,INCX)
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


@pytest.mark.xfail(
    strict=True,
    reason="unfixed: the fix (a file-qualified scope overlay) is REVERTED.  It "
           "did resolve this defect, but it also hid the names a unit USEs: "
           "module_use_pass declares imports through a path that carries no "
           "file_id, so they land in the merged scope only, and a read that "
           "consults the own scope alone lost them.  A USE-imported module "
           "array then resolved to a global procedure of the same name and was "
           "ABI-classified from it, so the caller passed &grid (the descriptor "
           "address) where an explicit-shape dummy wanted grid.base() — "
           "corrupting the descriptor (gap_proc_name_shadows_module_array, an "
           "e2e_multi fixture that PASSED before the fix).  The overlay needs "
           "the DECLARATION paths to be file-qualified too, not just the read "
           "sites.")
def test_a_scalar_local_survives_a_same_named_unit_in_another_file(tmp_path):
    """``CHECK1``'s scalar ``SA`` must not be read as another ``CHECK1``'s array."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "ablat.f").write_text(ARRAY_FILE)
    (src / "clat.f").write_text(SCALAR_FILE)

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    cpp = sorted(out.glob("*.cpp"))
    assert cpp, ("no .cpp emitted for the same-named-unit fixture:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])

    if shutil.which("g++") is None:
        pytest.skip("g++ is required to compile the generated units")

    for c in cpp:
        r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
                  "-I", str(out / "runtime"), "-fsyntax-only", str(c)])
        assert r.returncode == 0, (
            f"the generated C++ did not compile ({c.name}) — a unit's own "
            "declaration must decide its arguments' ABI; a same-named unit in "
            "another file must not answer for it:\n" + r.stderr[:2500])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
