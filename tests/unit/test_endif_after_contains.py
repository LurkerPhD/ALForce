"""An ``#endif`` after a CONTAINS child must stay in the host's body.

Source: `benchmarks/lapack/SRC/la_xisnan.F90` — a module whose functions put a
preprocessor conditional around the WHOLE body and use the `#else` branch to
introduce the internal helper::

    logical function SISNAN( x )
    #ifdef USE_IEEE_INTRINSIC
       sisnan = ieee_is_nan(x)
    #elif USE_ISNAN
       sisnan = isnan(x)
    #else
       sisnan = SLAISNAN(x,x)

       contains
       logical function SLAISNAN( x, y )   ! the CONTAINS child
       ...
       end function SLAISNAN
    #endif                                 ! <-- the host's LAST statement
       end function SISNAN

``_parse_contains_section``'s loop parses the contained subprograms and
discards anything that is not a keyword — and the closing ``#endif`` is
exactly that.  Losing it left the emitted chain unterminated, so the host's
trailing ``return`` and its closing ``}`` landed INSIDE the ``#else``::

    la_xisnan.cpp:57: error: unterminated #else
    la_xisnan.cpp:31: error: unterminated #else

— and the brace imbalance swallowed the next function too.

The fixture is the same shape but standalone (no module, no `use`): one
subroutine with a conditional around its body, the `#else` branch holding a
CONTAINS child, and the `#endif` after that child.  It asserts BOTH halves:
the file compiles (the loud symptom), and the printed value is gfortran's
(the `#ifdef` branch taken here, so a fix that merely moved the `#endif`
somewhere harmless would still have to produce the right number).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# `TAKE_THE_ELSE` is deliberately NOT defined, so gfortran compiles the
# `#else` branch — the one that carries the CONTAINS child — and the
# `#endif` after that child is the statement the defect dropped.
PROG = """\
      PROGRAM PPENDIF
      REAL R
      EXTERNAL WRAP
      R = WRAP( 3.0 )
      WRITE(*,'(F12.4)') R
      END

      REAL FUNCTION WRAP( X )
      REAL X
#ifdef USE_IEEE_INTRINSIC
      WRAP = X * 100.0
#elif USE_ISNAN
      WRAP = X * 10.0
#else
      WRAP = INNER( X )

      CONTAINS
      REAL FUNCTION INNER( Y )
      REAL Y
      INNER = Y + 0.5
      END FUNCTION INNER
#endif
      END FUNCTION WRAP
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(shutil.which("gfortran") is None or shutil.which("g++") is None,
                    reason="gfortran pins the reference and g++ compiles the output")
def test_endif_after_a_contains_child_reaches_the_host(tmp_path):
    """The host keeps its `#endif`, so the file compiles and prints the value."""
    f = tmp_path / "ppendif.f90"
    f.write_text(PROG)

    ref = tmp_path / "ref"
    r = _run(["gfortran", "-cpp", "-o", str(ref), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:1200]}"
    expected = _run([str(ref)]).stdout

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    text = cpp[0].read_text()

    # The structural assertion first: count the directives the host kept.
    # The source has 4 (#ifdef/#elif/#else/#endif) plus... exactly one
    # `#endif` — losing it is the defect, and it is nameable even if some
    # other emitter bug happened to keep the file compiling.
    n_endif = sum(1 for ln in text.splitlines() if ln.strip().startswith("#endif"))
    n_ifdef = sum(1 for ln in text.splitlines() if ln.strip().startswith("#ifdef"))
    assert n_endif >= n_ifdef, (
        f"the host kept {n_ifdef} `#ifdef` but only {n_endif} `#endif` — an "
        "`#endif` that follows a CONTAINS child was dropped, leaving the "
        "chain unterminated:\n"
        + "\n".join(ln for ln in text.splitlines() if ln.strip().startswith("#")))

    exe = tmp_path / "gen"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime"), "-o", str(exe)]
             + [str(p) for p in cpp])
    assert r.returncode == 0, (
        "the generated C++ did not compile (a missing #endif puts the host's "
        "closing brace inside the #else):\n" + r.stderr[:2500])

    got = _run([str(exe)]).stdout
    assert got.split() == expected.split(), (
        f"printed {got.split()!r} where gfortran printed {expected.split()!r}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
